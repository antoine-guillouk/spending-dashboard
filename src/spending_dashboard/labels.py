"""Read a bank label: what kind of operation it is, and what its category is remembered for.

The same bank words its file exports and its API differently: "Virement émis - X" and "VIREMENT EMIS
X". Both give the same kind and the same key. A label nobody knows is OTHER: it is never sent to the
model and is filed by hand. For a new bank, add its wordings to the patterns below.
"""

import re

CARD, DEBIT, TRANSFER, OTHER = "card", "direct_debit", "transfer", "other"

CARD_LABELS = [
    re.compile(
        r"^Paiement par carte(?: -)? X\d+ (?P<raw>.+?) \d\d/\d\d(?: - (?P<clean>.+))?$",
        re.IGNORECASE,
    ),
]
# What follows the prefix, up to the next " - ", is the other party.
PREFIXES = [
    # Crédit Agricole, file export
    (re.compile(r"^Prélèvement(?: - |$)"), DEBIT),
    (re.compile(r"^Virement\b.*?(?: - |$)"), TRANSFER),
    # Crédit Agricole, API
    (re.compile(r"^PRELEVEMENT(?: |$)"), DEBIT),
    (re.compile(r"^VIREMENT(?: EMIS| EN VOTRE FAVEUR)?(?: |$)"), TRANSFER),
]
WERO = re.compile(r"\bWERO\b", re.IGNORECASE)


def card_merchant(label: str) -> tuple[str, str | None] | None:
    """The merchant as the bank wrote it, and its clean name when the bank gives one."""
    text = _first_line(label)
    match = next((m for pattern in CARD_LABELS if (m := pattern.match(text))), None)
    return (match["raw"], match["clean"]) if match else None


def classify_label(label: str) -> tuple[str, str | None]:
    """The kind of an operation, and the key its category is remembered for."""
    if merchant := card_merchant(label):
        return CARD, merchant[1] or merchant[0]
    text = _first_line(label)
    for prefix, kind in PREFIXES:
        if match := prefix.match(text):
            return kind, _party_key(text[match.end() :].split(" - ")[0])
    return OTHER, None


def _party_key(party: str) -> str | None:
    # A Wero from the same friend can be for anything, so it is filed one by one.
    if WERO.search(party):
        return None
    # Long numbers are references that may change with each payment.
    return squash(re.sub(r"\d{5,}", "", party)) or None


def _first_line(label: str) -> str:
    return squash(label.split("\n")[0])


def squash(text: str) -> str:
    return " ".join(text.split())
