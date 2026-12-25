import json
import subprocess
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from spending_dashboard import categorize as module
from spending_dashboard import store
from spending_dashboard.categorize import CategorizeError, categorize, example_lines
from spending_dashboard.store import Categories

CATEGORIES = ["Restos & bars", "Abonnements"]


class FakeClient:
    def __init__(self, results=(), stop_reason="end_turn", error=None):
        self.messages = self
        self.sent, self.error = None, error
        text = SimpleNamespace(type="text", text=json.dumps({"results": list(results)}))
        self.response = SimpleNamespace(stop_reason=stop_reason, content=[text])

    def create(self, **request):
        self.sent = request
        if self.error:
            raise self.error
        return self.response


def test_only_card_merchants_are_sent(march):
    conn = store.connect(":memory:")
    store.import_file(conn, march)
    client = FakeClient(
        [{"number": 0, "category": "Restos & bars"}, {"number": 7, "category": "x"}]
    )
    found = categorize(store.unknown_card_labels(conn), CATEGORIES, client=client)
    assert found == {"CAFE BLEU LYON": "Restos & bars"}
    assert client.sent["messages"] == [
        {"role": "user", "content": "0. CAFE BLEU LYON\n1. FILMS COM PARIS (Filmo)"}
    ]
    sent = json.dumps(client.sent, ensure_ascii=False)
    for private in ("X0000", "Rue Exemple", "MARTIN", "MUTUA", "DURAND", "04/03", "3.5"):
        assert private not in sent


def test_only_corrections_are_marked_as_choices_of_the_user(march):
    conn = store.connect(":memory:")
    store.import_file(conn, march)
    # The model files both merchants. A direct debit has a category too, but stays on the Mac.
    guesses = dict.fromkeys(("CAFE BLEU LYON", "Filmo", "1 Rue Exemple"), "Abonnements")
    store.remember_keys(conn, guesses)
    ops = store.load_operations(conn, Categories(fixed=["Abonnements"], variable=["Restos & bars"]))
    coffee = next(op for op in ops if op.key == "CAFE BLEU LYON")
    store.file_operation(conn, coffee, "Restos & bars", whole_key=True)
    examples = example_lines(store.filed_card_labels(conn), CATEGORIES)
    assert examples == [
        "CAFE BLEU LYON → Restos & bars (choix de l'utilisateur)",
        "FILMS COM PARIS (Filmo) → Abonnements",
    ]
    assert example_lines([(coffee.label, "Ancienne", True)], CATEGORIES) == []
    client = FakeClient()
    new = {"NEW": "Paiement par carte - X0000 BAR ROUGE   05/03"}
    categorize(new, CATEGORIES, client=client, examples=examples)
    assert client.sent["messages"][0]["content"] == (
        "Déjà classés :\nCAFE BLEU LYON → Restos & bars (choix de l'utilisateur)\n"
        "FILMS COM PARIS (Filmo) → Abonnements\n\nÀ classer :\n0. BAR ROUGE"
    )


def test_other_labels_are_refused():
    with pytest.raises(ValueError):
        categorize({"Agence": "Prélèvement - Agence - Loyer"}, CATEGORIES, client=FakeClient())


@pytest.mark.parametrize(
    "client",
    [
        FakeClient(stop_reason="refusal"),
        FakeClient(error=anthropic.APIConnectionError(request=httpx2.Request("POST", "http://x"))),
    ],
)
def test_failures_are_reported(client):
    label = "Paiement par carte - X0000 CAFE BLEU LYON   04/03"
    with pytest.raises(CategorizeError):
        categorize({"CAFE BLEU LYON": label}, CATEGORIES, client=client)


def test_gateway_is_optional(monkeypatch):
    def security(args, **_):
        found = "gateway-url" not in args
        return subprocess.CompletedProcess(args, 0 if found else 44, "secret\n" if found else "")

    monkeypatch.setattr(subprocess, "run", security)
    assert module._keychain(module.GATEWAY_ENTRY) is None
    assert module.api_key() == "secret"


def test_no_keychain_outside_macos(monkeypatch):
    def missing(*_, **__):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(CategorizeError):
        module.api_key()
