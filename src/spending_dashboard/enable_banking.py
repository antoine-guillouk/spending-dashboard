"""Read bank accounts through Enable Banking (PSD2, read only) into the same shape as a file export.

Each user has their own free application there, with its private key in a file named after the
application. The user logs in on the page of the bank: no bank password ever comes here.
"""

import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import jwt
import requests

from spending_dashboard import linking, store
from spending_dashboard.labels import classify_label
from spending_dashboard.parse import Account, Operation

API = "https://api.enablebanking.com"
REDIRECT = "https://localhost:8443/callback"  # nothing listens there: the user copies the address
COUNTRY = "FR"
APPLICATION = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
CONSENT_MAX = timedelta(days=180)
OVERLAP = timedelta(days=14)  # a bank may book an operation late
HISTORY = timedelta(days=80)  # many banks only give 90 days once the consent is no longer fresh
SAVINGS_TYPE = "SVGS"
READ_TYPES = ("CACC", SAVINGS_TYPE)  # a card account would count its monthly debit twice
BALANCES = ("CLBD", "ITBD", "XPCD", "CLAV", "ITAV")  # booked before available


class BankError(Exception):
    pass


class AddressError(BankError):
    """The address the user gave is not the one the bank sent back: they can try again."""


class Client:
    def __init__(self, folder: Path):
        self.folder = folder

    def key_file(self) -> Path | None:
        return next(iter(sorted(self.folder.glob("*.pem"))), None)

    def save_key(self, name: str, content: bytes) -> None:
        application = APPLICATION.search(name.lower())
        if not application or b"PRIVATE KEY" not in content:
            raise BankError("Ce n'est pas la clé d'Enable Banking : garde son nom d'origine.")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.folder / f"{application[0]}.pem"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
            file.write(content)

    def call(self, method: str, path: str, **options) -> dict:
        key = self.key_file()
        if key is None:
            raise BankError("Pas de clé Enable Banking.")
        now = int(time.time())
        claims = {"iss": "enablebanking.com", "aud": "api.enablebanking.com"}
        try:
            token = jwt.encode(
                {**claims, "iat": now, "exp": now + 3600},
                key.read_bytes(),
                algorithm="RS256",
                headers={"kid": key.stem},
            )
            headers = {"Authorization": f"Bearer {token}"}
            response = requests.request(method, API + path, headers=headers, timeout=60, **options)
            body = response.json()
        except (jwt.PyJWTError, ValueError, requests.RequestException) as error:
            # The address of a request holds the id of an account: keep it out of the message.
            raise BankError(f"Appel impossible ({type(error).__name__}).") from error
        if response.status_code == 429:
            raise BankError("Limite quotidienne de la banque atteinte, réessaie demain.")
        if response.status_code >= 400:
            raise BankError(f"Refus {response.status_code} : {body.get('message', 'sans détail')}")
        return body


@dataclass(frozen=True)
class Login:
    """A login waiting for the address where the bank sends the user back."""

    bank: str
    url: str
    state: str
    valid_until: datetime


def bank_consents(client) -> dict[str, timedelta]:
    """How long each bank lets an application read the accounts."""
    params = {"country": COUNTRY, "psu_type": "personal"}
    return {
        bank["name"]: min(timedelta(seconds=bank["maximum_consent_validity"]), CONSENT_MAX)
        for bank in client.call("GET", "/aspsps", params=params)["aspsps"]
    }


def start_login(client, bank: str) -> Login:
    consents = bank_consents(client)
    if bank not in consents:
        raise BankError(f"{bank} n'est plus proposée par Enable Banking.")
    state = secrets.token_urlsafe(24)
    until = datetime.now(UTC).replace(microsecond=0) + consents[bank] - timedelta(hours=1)
    request = {
        "access": {"valid_until": until.isoformat()},
        "aspsp": {"name": bank, "country": COUNTRY},
        "state": state,
        "redirect_url": REDIRECT,
        "psu_type": "personal",
    }
    return Login(bank, client.call("POST", "/auth", json=request)["url"], state, until)


def finish_login(conn, client, login: Login, address: str, today: date) -> list[tuple[str, str]]:
    """Store the accounts of the bank with their whole history. Returns what to tell the user."""
    session = client.call("POST", "/sessions", json={"code": _login_code(login, address)})
    accounts = session.get("accounts") or []
    readable = [raw for raw in accounts if _is_readable(raw)]
    last_days = {linked.identity: linked.last_day for linked in linking.linked_accounts(conn)}
    found, failed = [], []
    for raw in readable:
        name = f"{login.bank} · {raw.get('name') or raw.get('product') or 'Compte'}"
        identity, savings = raw["identification_hash"], raw["cash_account_type"] == SAVINGS_TYPE
        try:
            account = read_account(
                client, raw["uid"], name, savings, last_days.get(identity), today
            )
            found.append(linking.Found(account, identity, raw["uid"]))
        except BankError as error:
            failed.append(("error", f"{name} non connecté, recommence plus tard : {error}"))
    if failed and not found:
        raise BankError(failed[0][1])
    until = (session.get("access") or {}).get("valid_until")
    until = datetime.fromisoformat(until) if until else login.valid_until
    messages = linking.connect_bank(conn, login.bank, until.date(), found) + failed
    if ignored := len(accounts) - len(readable):
        text = f"{ignored} compte(s) ignoré(s) : carte, devise ou accès non pris en charge."
        messages.append(("warning", text))
    return messages


def _login_code(login: Login, address: str) -> str:
    answer = parse_qs(urlparse(address.strip()).query)
    if answer.get("state") != [login.state]:
        raise AddressError("Cette adresse ne vient pas de cette connexion : copie-la en entier.")
    if "code" not in answer:
        reason = answer.get("error_description") or answer.get("error") or ["sans détail"]
        raise BankError(f"La banque a refusé : {reason[0]}")
    return answer["code"][0]


def _is_readable(raw: dict) -> bool:
    return bool(
        raw.get("uid")
        and raw.get("identification_hash")  # without it, each login would add the account again
        and raw.get("cash_account_type") in READ_TYPES
        and raw.get("currency") in (None, "EUR")
    )


def sync(conn, client, today: date) -> list[tuple[str, int | str]]:
    """Read what is new in every connected account: (account, new operations or error)."""
    report = []
    for linked in linking.linked_accounts(conn):
        try:
            if linked.valid_until <= today:
                raise BankError("accès expiré, renouvelle-le dans « Banques ».")
            account = read_account(
                client, linked.uid, linked.name, linked.savings, linked.last_day, today
            )
            report.append((linked.name, store.add_accounts(conn, [account])))
        except BankError as error:
            report.append((linked.name, str(error)))
    return report


def read_account(
    client, uid: str, name: str, savings: bool, last_day: date | None, today: date
) -> Account:
    """What is new since the last day read, or all the history the bank gives."""
    try:
        return _read_account(client, f"/accounts/{uid}", name, savings, last_day, today)
    except (KeyError, TypeError, ValueError, ArithmeticError) as error:
        raise BankError(f"Réponse de la banque illisible ({type(error).__name__}).") from error


def _read_account(
    client, path: str, name: str, savings: bool, last_day: date | None, today: date
) -> Account:
    since = last_day and last_day - OVERLAP
    recent = since and today - since <= HISTORY
    params = {"date_from": since.isoformat()} if recent else {"strategy": "longest"}
    found = all_pages(
        lambda query: client.call("GET", f"{path}/transactions", params=query), params
    )
    # A pending operation may still change or vanish: it comes back once booked.
    operations = [_operation(raw) for raw in found if raw.get("status") in (None, "BOOK")]
    if since:
        # Older ones are known, maybe under the label of a file: they would count twice.
        # shortcut: if the bank's first history starts less than OVERLAP before the last reading,
        # older operations of a file come back twice; store the first day it gave if that happens.
        operations = [op for op in operations if op.date >= since]
    account = Account(name, savings, operations=operations)
    account.start = (
        since if recent else min((op.date for op in operations), default=last_day or today)
    )
    # An empty answer after a long pause proves nothing: the next reading starts from the same day.
    account.end = today if recent or operations or not last_day else last_day
    balances = {b["balance_type"]: b for b in client.call("GET", f"{path}/balances")["balances"]}
    if kind := next((kind for kind in BALANCES if kind in balances), None):
        account.balance = _cents(balances[kind]["balance_amount"])
        day = balances[kind].get("reference_date")
        account.balance_date = date.fromisoformat(day) if day else today
    return account


def all_pages(get: Callable[[dict], dict], params: dict) -> list[dict]:
    """Every page: an empty one can still announce another."""
    found = []
    while True:
        page = get(params)
        found += page.get("transactions") or []
        if not page.get("continuation_key"):
            return found
        params = {**params, "continuation_key": page["continuation_key"]}


def _operation(raw: dict) -> Operation:
    day = raw.get("booking_date") or raw.get("value_date") or raw.get("transaction_date")
    if not day:
        raise BankError("Une opération n'a pas de date.")
    out = raw["credit_debit_indicator"] == "DBIT"
    party = (raw.get("creditor" if out else "debtor") or {}).get("name")
    label = "\n".join(raw.get("remittance_information") or []).strip() or party or "Sans libellé"
    amount = abs(_cents(raw["transaction_amount"]))
    kind, key = classify_label(label)
    return Operation(date.fromisoformat(day), label, -amount if out else amount, kind, key)


def _cents(amount: dict) -> int:
    return round(Decimal(amount["amount"]) * 100)
