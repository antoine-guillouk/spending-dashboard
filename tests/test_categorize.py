import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from banking import store
from banking.categorize import CategorizeError, categorize
from banking.store import Categories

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


def test_corrections_are_sent_as_examples(march):
    conn = store.connect(":memory:")
    store.import_file(conn, march)
    # A direct debit filed by hand, and a category that no longer exists, stay on the Mac.
    store.remember_keys(conn, {"CAFE BLEU LYON": "Abonnements", "1 Rue Exemple": "Abonnements"})
    ops = store.load_operations(conn, Categories(fixed=["Abonnements"], variable=["Restos & bars"]))
    coffee = next(op for op in ops if op.key == "CAFE BLEU LYON")
    store.file_operation(conn, coffee, "Restos & bars", whole_key=True)
    client = FakeClient()
    examples = [*store.filed_card_labels(conn), (coffee.label, "Ancienne")]
    categorize(store.unknown_card_labels(conn), CATEGORIES, examples, client)
    assert client.sent["messages"][0]["content"] == (
        "Déjà classés :\nCAFE BLEU LYON → Restos & bars\n\nÀ classer :\n0. FILMS COM PARIS (Filmo)"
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
