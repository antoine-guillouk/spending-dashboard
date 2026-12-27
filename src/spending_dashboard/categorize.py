"""Ask Claude for the category of unknown card merchants.

Only merchant names leave the Mac. Transfers hold names of people and direct debits can hold an
address, so neither is ever sent.
"""

import json
import subprocess

import anthropic

from spending_dashboard.labels import card_merchant

MODEL = "claude-haiku-5-5"
KEYCHAIN = ["-s", "spending-dashboard", "-a", "anthropic-api-key"]
GATEWAY_ENTRY = [
    "-s",
    "spending-dashboard",
    "-a",
    "gateway-url",
]  # optional, for a key tied to a gateway
SYSTEM = (
    "Classe chaque libellé de paiement par carte dans la catégorie de dépense la plus probable. "
    "Un libellé est souvent tronqué et peut finir par une ville ; le nom entre parenthèses, "
    "s'il existe, est le nom du commerce. Réponds pour chaque numéro. "
    "Si le commerce n'est pas identifiable, choisis « Autre ». "
    "Parmi les commerces déjà classés, ceux marqués « choix de l'utilisateur » font autorité : "
    "suis-les pour un commerce de la même enseigne ou du même type, même si tu aurais choisi "
    "autrement. Les autres sont indicatifs et peuvent contenir des erreurs."
)


class CategorizeError(Exception):
    pass


def _keychain(entry: list[str]) -> str | None:
    try:
        found = subprocess.run(
            ["security", "find-generic-password", *entry, "-w"],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:  # no Keychain outside macOS
        return None
    return (found.stdout.strip() or None) if found.returncode == 0 else None


def api_key() -> str:
    key = _keychain(KEYCHAIN)
    if key is None:
        raise CategorizeError(
            "Pas de clé API dans le Trousseau. Dans un terminal : "
            f"`security add-generic-password {' '.join(KEYCHAIN)} -w`"
        )
    return key


def merchant_text(label: str) -> str:
    """What is sent for a label: the merchant, without card number, date or amount."""
    merchant = card_merchant(label)
    if merchant is None:
        raise ValueError("only card payments can be sent")
    raw, clean = merchant
    return f"{raw} ({clean})" if clean else raw


def example_lines(filed: list[tuple[str, str, bool]], categories: list[str]) -> list[str]:
    """What is sent for the merchants already filed: (card label, category, filed by hand)."""
    return [
        f"{merchant_text(label)} → {category}" + (" (choix de l'utilisateur)" if by_hand else "")
        for label, category, by_hand in filed
        if category in categories
    ]


def categorize(
    labels: dict[str, str],
    categories: list[str],
    *,
    client=None,
    examples: tuple[str, ...] | list[str] = (),
) -> dict[str, str]:
    """Map each key of `labels` (key -> card label) to a category.

    `examples` come from `example_lines`: they carry the corrections made by hand over to similar
    merchants.
    """
    if not labels:
        return {}
    keys = list(labels)
    lines = [f"{number}. {merchant_text(labels[key])}" for number, key in enumerate(keys)]
    if examples:
        lines = ["Déjà classés :", *examples, "", "À classer :", *lines]
    item = {
        "type": "object",
        "properties": {
            "number": {"type": "integer"},
            "category": {"type": "string", "enum": categories},
        },
        "required": ["number", "category"],
        "additionalProperties": False,
    }
    schema = {
        "type": "object",
        "properties": {"results": {"type": "array", "items": item}},
        "required": ["results"],
        "additionalProperties": False,
    }
    client = client or anthropic.Anthropic(
        api_key=api_key(), base_url=_keychain(GATEWAY_ENTRY), timeout=60
    )
    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": "\n".join(lines)}],
            output_config={
                "effort": "low",
                "format": {"type": "json_schema", "schema": schema},
            },
        )
    except anthropic.APIError as error:
        raise CategorizeError(f"Appel à Claude impossible : {error}") from error
    if response.stop_reason != "end_turn":
        raise CategorizeError(f"Réponse de Claude incomplète ({response.stop_reason})")
    try:
        text = next(block.text for block in response.content if block.type == "text")
        results = json.loads(text)["results"]
        return {
            keys[r["number"]]: r["category"]
            for r in results
            if 0 <= r["number"] < len(keys) and r["category"] in categories
        }
    except (StopIteration, ValueError, KeyError, TypeError) as error:
        raise CategorizeError("Réponse de Claude illisible") from error
