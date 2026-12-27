"""SQLite storage. Amounts are signed cents, dates are ISO text."""

import sqlite3
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from zipfile import BadZipFile

from spending_dashboard.labels import CARD, TRANSFER, classify_label
from spending_dashboard.parse import Account, is_savings, parse_export

UNFILED = "À classer"
INCOME = "Revenus"
SAVINGS = "Épargne"  # money moved to savings held outside the exported accounts
INTERNAL_MAX_DAYS = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS operations (
    id INTEGER PRIMARY KEY,
    account TEXT NOT NULL,
    date TEXT NOT NULL,
    label TEXT NOT NULL,
    amount INTEGER NOT NULL,
    kind TEXT NOT NULL,
    key TEXT,
    category TEXT,
    internal INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS accounts (
    name TEXT PRIMARY KEY,
    savings INTEGER NOT NULL,
    bank TEXT,  -- the last three only for an account read through the API
    identity TEXT UNIQUE,  -- the same after each login
    uid TEXT  -- changes with each login
);
CREATE TABLE IF NOT EXISTS connections (bank TEXT PRIMARY KEY, valid_until TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS aliases (key TEXT PRIMARY KEY, known_as TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS key_categories (key TEXT PRIMARY KEY, category TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS corrected_keys (key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS budgets (category TEXT PRIMARY KEY, amount INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS imports (
    account TEXT NOT NULL,
    start TEXT,
    end TEXT,
    balance INTEGER,
    balance_date TEXT,
    UNIQUE (account, start, end, balance_date)
);
"""


@dataclass(frozen=True)
class Op:
    id: int
    account: str
    date: date
    label: str
    amount: int
    kind: str
    key: str | None
    category: str
    internal: bool
    by_model: bool = False
    savings: bool = False  # held on a savings account


@dataclass(frozen=True)
class Categories:
    fixed: list[str]
    variable: list[str]
    families: dict[str, list[str]] = field(default_factory=dict)

    @property
    def spending(self) -> list[str]:
        return self.fixed + self.variable

    def family(self, category: str) -> str:
        return next((name for name, group in self.families.items() if category in group), "Autre")


def load_categories(path: Path) -> Categories:
    return Categories(**tomllib.loads(path.read_text()))


def connect(path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _register_accounts(conn)
    _release_wero_keys(conn)
    return conn


def _register_accounts(conn) -> None:
    """Databases older than the accounts table only hold Crédit Agricole exports."""
    names = conn.execute(
        "SELECT account FROM operations UNION SELECT account FROM imports"
        " EXCEPT SELECT name FROM accounts"
    ).fetchall()
    with conn:
        conn.executemany(
            "INSERT INTO accounts (name, savings) VALUES (?, ?)",
            [(name, is_savings(name)) for (name,) in names],
        )


def _release_wero_keys(conn) -> None:
    """Older imports gave some Weros a key. Remove it, but keep the category it gave them."""
    rows = conn.execute("SELECT id, label FROM operations WHERE key LIKE '%WERO%'").fetchall()
    # shortcut: a category since removed from categories.toml still wins over the one of the key,
    # so that Wero goes back to "À classer"; check the valid categories if it ever happens.
    with conn:
        conn.executemany(
            "UPDATE operations SET key = NULL, category = coalesce(category,"
            " (SELECT k.category FROM key_categories k WHERE k.key = operations.key))"
            " WHERE id = ?",
            [(row["id"],) for row in rows if classify_label(row["label"])[1] is None],
        )


def import_file(conn: sqlite3.Connection, path: Path) -> int:
    """Import a Crédit Agricole export, and return how many operations are new."""
    # An account read through the API words its labels differently: a file would count them twice.
    synced = {name for (name,) in conn.execute("SELECT name FROM accounts WHERE uid IS NOT NULL")}
    return add_accounts(conn, [found for found in parse_export(path) if found.name not in synced])


def add_accounts(conn: sqlite3.Connection, accounts: list[Account]) -> int:
    """Add the operations the database does not have yet, and return how many."""
    added = 0
    aliases = dict(conn.execute("SELECT key, known_as FROM aliases").fetchall())
    with conn:
        for account in accounts:
            conn.execute(
                "INSERT OR IGNORE INTO accounts (name, savings) VALUES (?, ?)",
                (account.name, account.savings),
            )
            conn.execute(
                "INSERT OR REPLACE INTO imports VALUES (?, ?, ?, ?, ?)",
                (
                    account.name,
                    account.start and account.start.isoformat(),
                    account.end and account.end.isoformat(),
                    account.balance,
                    account.balance_date and account.balance_date.isoformat(),
                ),
            )
            # Two identical purchases on one day are both real, so compare counts, not presence.
            seen = Counter()
            for op in account.operations:
                identity = (account.name, op.date.isoformat(), op.label, op.amount)
                seen[identity] += 1
                stored = conn.execute(
                    "SELECT count(*) FROM operations"
                    " WHERE account = ? AND date = ? AND label = ? AND amount = ?",
                    identity,
                ).fetchone()[0]
                if stored < seen[identity]:
                    conn.execute(
                        "INSERT INTO operations (account, date, label, amount, kind, key)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (*identity, op.kind, aliases.get(op.key, op.key)),
                    )
                    added += 1
        _pair_internal_transfers(conn)
    return added


def import_inbox(conn: sqlite3.Connection, inbox: Path, archive: Path) -> dict[str, int | str]:
    """Import every export of the inbox. A failed file stays there, with its error."""
    report = {}
    for path in sorted(inbox.glob("*.xlsx")):
        if path.name.startswith("~$"):  # Excel lock file
            continue
        try:
            report[path.name] = import_file(conn, path)
        except (ValueError, KeyError, OSError, BadZipFile) as error:
            report[path.name] = str(error)
            continue
        target, copy = archive / path.name, 1
        while target.exists():
            target = archive / f"{path.stem}-{copy}{path.suffix}"
            copy += 1
        path.rename(target)
    return report


def _pair_internal_transfers(conn) -> None:
    # The holder's name proves nothing: it is also in transfers from the health insurer.
    rows = conn.execute(
        "SELECT id, account, date, amount FROM operations WHERE kind = ? AND internal = 0",
        (TRANSFER,),
    ).fetchall()
    pairs = []
    for out in rows:
        for back in rows:
            if out["amount"] < 0 and back["amount"] == -out["amount"]:
                gap = abs((date.fromisoformat(out["date"]) - date.fromisoformat(back["date"])).days)
                if out["account"] != back["account"] and gap <= INTERNAL_MAX_DAYS:
                    pairs.append((gap, out["id"], back["id"]))
    paired = set()
    for _, out, back in sorted(pairs):
        if out not in paired and back not in paired:
            paired |= {out, back}
    conn.executemany("UPDATE operations SET internal = 1 WHERE id = ?", [(i,) for i in paired])


def load_operations(conn, categories: Categories) -> list[Op]:
    rows = conn.execute(
        "SELECT o.*, k.category AS key_category, c.key IS NOT NULL AS corrected, a.savings"
        " FROM operations o JOIN accounts a ON a.name = o.account"
        " LEFT JOIN key_categories k ON k.key = o.key"
        " LEFT JOIN corrected_keys c ON c.key = o.key ORDER BY o.date DESC, o.id"
    )
    valid = {*categories.spending, INCOME, SAVINGS}
    return [
        Op(
            id=row["id"],
            account=row["account"],
            date=date.fromisoformat(row["date"]),
            label=row["label"],
            amount=row["amount"],
            kind=row["kind"],
            key=row["key"],
            category=next(
                (c for c in (row["category"], row["key_category"]) if c in valid), UNFILED
            ),
            internal=bool(row["internal"]),
            # The model only files card merchants, and never a single operation.
            by_model=row["kind"] == CARD
            and row["category"] not in valid
            and row["key_category"] in valid
            and not row["corrected"],
            savings=bool(row["savings"]),
        )
        for row in rows
    ]


def unknown_card_labels(conn) -> dict[str, str]:
    """One label for each card merchant that has never been filed."""
    rows = conn.execute(
        "SELECT o.key, min(o.label) AS label FROM operations o"
        " LEFT JOIN key_categories k ON k.key = o.key"
        " WHERE o.kind = ? AND k.key IS NULL AND o.category IS NULL"
        " GROUP BY o.key ORDER BY o.key",
        (CARD,),
    )
    return {row["key"]: row["label"] for row in rows}


def filed_card_labels(conn) -> list[tuple[str, str, bool]]:
    """(label, category, filed by hand) for each card merchant that has a category."""
    rows = conn.execute(
        "SELECT min(o.label) AS label, k.category, c.key IS NOT NULL AS by_hand FROM operations o"
        " JOIN key_categories k ON k.key = o.key"
        " LEFT JOIN corrected_keys c ON c.key = o.key WHERE o.kind = ? GROUP BY k.key ORDER BY k.key",
        (CARD,),
    )
    return [(row["label"], row["category"], bool(row["by_hand"])) for row in rows]


def remember_keys(conn, found: dict[str, str]) -> None:
    """Keep categories found by the model, never over a choice already made."""
    with conn:
        conn.executemany("INSERT OR IGNORE INTO key_categories VALUES (?, ?)", found.items())


def file_operation(conn, op: Op, category: str, whole_key: bool) -> None:
    with conn:
        if whole_key and op.key:
            conn.execute("INSERT OR REPLACE INTO key_categories VALUES (?, ?)", (op.key, category))
            conn.execute("INSERT OR IGNORE INTO corrected_keys VALUES (?)", (op.key,))
            conn.execute("UPDATE operations SET category = NULL WHERE id = ?", (op.id,))
        else:
            conn.execute("UPDATE operations SET category = ? WHERE id = ?", (category, op.id))


def load_budgets(conn) -> dict[str, int]:
    return {row["category"]: row["amount"] for row in conn.execute("SELECT * FROM budgets")}


def save_budgets(conn, budgets: dict[str, int]) -> None:
    with conn:
        conn.execute("DELETE FROM budgets")
        conn.executemany("INSERT INTO budgets VALUES (?, ?)", budgets.items())


def load_periods(conn) -> list[tuple[str, date, date]]:
    """What is known of the current accounts."""
    rows = conn.execute(
        "SELECT i.account, i.start, i.end FROM imports i JOIN accounts a ON a.name = i.account"
        " WHERE i.start IS NOT NULL AND NOT a.savings"
    )
    return [
        (r["account"], date.fromisoformat(r["start"]), date.fromisoformat(r["end"])) for r in rows
    ]


def latest_balances(conn) -> dict[str, tuple[int, date]]:
    rows = conn.execute(
        "SELECT account, balance, balance_date FROM imports"
        " WHERE balance IS NOT NULL ORDER BY balance_date"
    )
    return {r["account"]: (r["balance"], date.fromisoformat(r["balance_date"])) for r in rows}
