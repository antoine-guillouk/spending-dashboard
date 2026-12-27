"""Accounts read through the API: their bank, and the history they take over from file exports."""

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from typing import NamedTuple

from spending_dashboard.labels import card_merchant, classify_label
from spending_dashboard.parse import Account, Operation
from spending_dashboard.store import add_accounts


@dataclass(frozen=True)
class LinkedAccount:
    name: str
    savings: bool
    identity: str
    uid: str
    valid_until: date
    last_day: date | None  # None as long as it has no operation


def linked_accounts(conn) -> list[LinkedAccount]:
    """The accounts read through the API."""
    rows = conn.execute(
        "SELECT a.name, a.savings, a.identity, a.uid, c.valid_until, CASE WHEN EXISTS"
        " (SELECT 1 FROM operations o WHERE o.account = a.name) THEN max(i.end) END AS last_day"
        " FROM accounts a"
        " JOIN connections c ON c.bank = a.bank LEFT JOIN imports i ON i.account = a.name"
        " GROUP BY a.name ORDER BY a.name"
    )
    return [
        LinkedAccount(
            row["name"],
            bool(row["savings"]),
            row["identity"],
            row["uid"],
            date.fromisoformat(row["valid_until"]),
            date.fromisoformat(row["last_day"]) if row["last_day"] else None,
        )
        for row in rows
    ]


def load_connections(conn) -> dict[str, date]:
    """The day each bank stops answering without a new login."""
    rows = conn.execute("SELECT bank, valid_until FROM connections ORDER BY bank")
    return {row["bank"]: date.fromisoformat(row["valid_until"]) for row in rows}


class AdoptionError(Exception):
    pass


@dataclass(frozen=True)
class Found:
    """An account as read at login."""

    account: Account
    identity: str  # the same after each login
    uid: str  # changes with each login


def connect_bank(conn, bank: str, valid_until: date, found: list[Found]) -> list[tuple[str, str]]:
    """Link the accounts of a bank and add their operations, all or nothing.

    An account may already be there, from an older login or from file exports. Returns what to tell
    the user, as (level, text).
    """
    messages, histories, kept = [], [], []
    for item in found:
        known = conn.execute("SELECT name FROM accounts WHERE identity = ?", (item.identity,))
        if row := known.fetchone():
            item.account.name = row["name"]
            kept.append(item)
            continue
        taken = [name for name, _ in histories]
        others = [name for name in _file_accounts(conn, item.account) if name not in taken]
        if others and not item.account.operations:
            # Linked now, it would later bring as new the operations the files already gave.
            text = (
                f"« {item.account.name} » n'a aucune opération, impossible de dire si c'est"
                f" {' ou '.join(others)} : pas connecté."
            )
            messages.append(("warning", text))
            continue
        kept.append(item)
        if history := _find_history(conn, item.account, others):
            histories.append(history)
            item.account.name = history[0]
            messages.append(("success", f"{history[0]} : historique des fichiers repris"))
        elif others:
            text = (
                f"« {item.account.name} » ne ressemble pas à {', '.join(others)} : ajouté à part."
            )
            messages.append(("warning", text))
    if not kept:
        return messages
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO connections VALUES (?, ?)", (bank, valid_until.isoformat())
        )
        for _, pairs in histories:
            _take_over(conn, pairs)
        for item in kept:
            _link(conn, bank, item, item.account.name in [name for name, _ in histories])
        # Last on purpose: it commits, or rolls back all of the above with itself.
        added = add_accounts(conn, [item.account for item in kept])
    return [("success", f"{bank} : {added} nouvelle(s) opération(s)"), *messages]


def _link(conn, bank: str, item: Found, adopted: bool) -> None:
    account = item.account
    known = conn.execute("SELECT 1 FROM accounts WHERE identity = ?", (item.identity,)).fetchone()
    if not known and not adopted:
        account.name = _free_name(conn, account.name)
    conn.execute(
        "INSERT INTO accounts (name, savings, bank, identity, uid) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (name) DO UPDATE"
        " SET bank = excluded.bank, identity = excluded.identity, uid = excluded.uid",
        (account.name, account.savings, bank, item.identity, item.uid),
    )


def _free_name(conn, name: str) -> str:
    taken = {row["name"] for row in conn.execute("SELECT name FROM accounts")}
    return next(n for n in (name, *(f"{name} {i}" for i in range(2, 99))) if n not in taken)


def _file_accounts(conn, account: Account) -> list[str]:
    """The accounts imported from files that this one may be. Without operations, nothing is lost."""
    rows = conn.execute(
        "SELECT name FROM accounts WHERE uid IS NULL AND savings = ?"
        " AND name IN (SELECT account FROM operations) ORDER BY name",
        (account.savings,),
    )
    return [row["name"] for row in rows]


class Pair(NamedTuple):
    row: sqlite3.Row
    op: Operation
    same_party: bool


def _find_history(conn, account: Account, names: list[str]) -> tuple[str, list[Pair]] | None:
    """The account imported from files that is this one, with its operations paired to the API's."""
    days = [op.date.isoformat() for op in account.operations]
    for name in names:
        rows = conn.execute(
            "SELECT id, date, amount, label, key FROM operations WHERE account = ? AND date >= ?",
            (name, min(days)),
        ).fetchall()
        if not rows:
            continue
        pairs = _pair_with_api(rows, account.operations)
        last = max(row["date"] for row in rows)
        if len(pairs) * 2 <= min(len(rows), sum(day <= last for day in days)):
            continue  # another account: a few equal amounts mean nothing
        if missing := len(rows) - len(pairs):
            # The two sources word a label differently, so what is not paired would count twice.
            raise AdoptionError(
                f"« {name} » a {missing} opération(s) que la banque ne donne pas encore : rien n'a"
                " été modifié, réessaie dans quelques jours."
            )
        return name, pairs
    return None


def _pair_with_api(rows, operations: list[Operation]) -> list[Pair]:
    """Pair on day, amount and kind. Equal payments of one day go to the same merchant first."""
    free = defaultdict(list)
    for op in operations:
        free[op.date.isoformat(), op.amount, op.kind].append(op)
    pairs, left = [], list(rows)
    for same_party in (True, False):
        waiting, left = left, []
        for row in waiting:
            group = free[row["date"], row["amount"], classify_label(row["label"])[0]]
            party = _party(row["label"])
            found = next((op for op in group if not same_party or _party(op.label) == party), None)
            if found:
                group.remove(found)
                pairs.append(Pair(row, found, same_party))
            else:
                left.append(row)
    return pairs


def _party(label: str) -> str | None:
    merchant = card_merchant(label)
    return merchant[0] if merchant else classify_label(label)[1]


def _take_over(conn, pairs: list[Pair]) -> None:
    """Give the operations their API label. Their keys, hence their categories, do not move."""
    names = defaultdict(Counter)
    for row, op, same_party in pairs:
        conn.execute("UPDATE operations SET label = ? WHERE id = ?", (op.label, row["id"]))
        if same_party and op.key and row["key"]:
            names[op.key][row["key"]] += 1
    best = {key: found.most_common(1)[0][0] for key, found in names.items()}
    conn.executemany(
        "INSERT OR REPLACE INTO aliases VALUES (?, ?)",
        [(key, known_as) for key, known_as in best.items() if known_as != key],
    )
