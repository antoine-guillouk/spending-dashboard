import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from banking import store
from banking.categorize import CategorizeError, categorize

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
    found = categorize(store.unknown_card_labels(conn), CATEGORIES, client)
    assert found == {"CAFE BLEU LYON": "Restos & bars"}
    assert client.sent["messages"] == [
        {"role": "user", "content": "0. CAFE BLEU LYON\n1. FILMS COM PARIS (Filmo)"}
    ]
    sent = json.dumps(client.sent, ensure_ascii=False)
    for private in ("X0000", "Rue Exemple", "MARTIN", "MUTUA", "DURAND", "04/03", "3.5"):
        assert private not in sent


def test_other_labels_are_refused():
    with pytest.raises(ValueError):
        categorize({"Agence": "Prélèvement - Agence - Loyer"}, CATEGORIES, FakeClient())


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
        categorize({"CAFE BLEU LYON": label}, CATEGORIES, client)
