"""Read a Crédit Agricole xlsx export: one sheet, one section per account."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

import openpyxl

from spending_dashboard.labels import classify_label, squash

ACCOUNT = re.compile(r"^(?P<name>.+?)(?: carte)? n°\s*\d*$")
PERIOD = re.compile(r"entre le (\d\d/\d\d/\d{4}) et le (\d\d/\d\d/\d{4})")
BALANCE = re.compile(r"^Solde au (\d\d/\d\d/\d{4})$")
DATE = re.compile(r"^\d\d/\d\d/\d{4}$")
CHECKING = ("compte de dépôt", "compte chèque", "compte courant")


class ParseError(ValueError):
    pass


@dataclass
class Operation:
    date: date
    label: str
    amount: int  # cents, negative for money going out
    kind: str
    key: str | None  # what a category can be remembered for


@dataclass
class Account:
    name: str
    savings: bool
    balance: int | None = None
    balance_date: date | None = None
    start: date | None = None
    end: date | None = None
    operations: list[Operation] = field(default_factory=list)


def is_savings(account: str) -> bool:
    """The export has no account type, only the names Crédit Agricole gives."""
    return not account.lower().startswith(CHECKING)


def parse_export(path) -> list[Account]:
    sheet = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    accounts: list[Account] = []
    in_operations = False
    for number, row in enumerate(sheet.iter_rows(max_col=4, values_only=True), start=1):
        first, second, debit, credit = (*row, None, None, None, None)[:4]
        text = squash(first) if isinstance(first, str) else first
        if all(cell in (None, "") for cell in (first, second, debit, credit)):
            in_operations = False
        elif in_operations:
            accounts[-1].operations.append(_operation(number, text, second, debit, credit))
        elif text == "Date d'opération":
            if not accounts:
                raise ParseError(f"ligne {number} : opérations sans compte")
            in_operations = True
        elif isinstance(second, str) and (match := BALANCE.match(squash(second))):
            if not accounts:
                raise ParseError(f"ligne {number} : solde sans compte")
            accounts[-1].balance = _balance(number, debit)
            accounts[-1].balance_date = _date(match[1])
        elif second is not None or debit is not None or credit is not None:
            raise ParseError(f"ligne {number} : contenu inattendu hors d'une liste d'opérations")
        elif isinstance(text, str) and (match := ACCOUNT.match(text)):
            if any(account.name == match["name"] for account in accounts):
                raise ParseError(f"ligne {number} : deux comptes nommés « {match['name']} »")
            accounts.append(Account(match["name"], is_savings(match["name"])))
        elif isinstance(text, str) and accounts and (match := PERIOD.search(text)):
            accounts[-1].start, accounts[-1].end = _date(match[1]), _date(match[2])
    if not accounts:
        raise ParseError("aucun compte trouvé : est-ce bien un export Crédit Agricole ?")
    # An account without operations does not repeat the period, which is the same for the file.
    known = next((account for account in accounts if account.start), None)
    for account in accounts:
        if known and not account.start:
            account.start, account.end = known.start, known.end
    return accounts


def _operation(number, day, label, debit, credit) -> Operation:
    if isinstance(day, datetime):
        day = day.date()
    elif isinstance(day, str) and DATE.match(day):
        day = _date(day)
    else:
        raise ParseError(f"ligne {number} : date d'opération illisible")
    if not isinstance(label, str) or not label.strip():
        raise ParseError(f"ligne {number} : libellé manquant")
    amounts = [value for value in (debit, credit) if value is not None]
    if len(amounts) != 1 or not isinstance(amounts[0], int | float) or amounts[0] < 0:
        raise ParseError(f"ligne {number} : il faut un montant positif, en débit ou en crédit")
    cents = round(Decimal(str(amounts[0])) * 100)
    kind, key = classify_label(label)
    return Operation(day, label.strip(), cents if debit is None else -cents, kind, key)


def _balance(number, text) -> int:
    try:
        return round(Decimal(re.sub(r"[\s€]", "", str(text)).replace(",", ".")) * 100)
    except ArithmeticError:
        raise ParseError(f"ligne {number} : solde illisible") from None


def _date(text: str) -> date:
    return datetime.strptime(text, "%d/%m/%Y").date()
