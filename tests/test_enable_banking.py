from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import CHECKING, COFFEE, FILM, RENT, WERO

from spending_dashboard import enable_banking, kpis, linking, store
from spending_dashboard.enable_banking import BankError, Login
from spending_dashboard.store import Categories

CATEGORIES = Categories(fixed=["Logement", "Abonnements"], variable=["Restos & bars"])
TODAY = date(2026, 3, 20)
ACCOUNT = {"uid": "u1", "identification_hash": "h1", "cash_account_type": "CACC", "name": "Dépôt"}


def booked(day, amount, *lines, status="BOOK"):
    return {
        "booking_date": day,
        "status": status,
        "credit_debit_indicator": "DBIT" if amount < 0 else "CRDT",
        "transaction_amount": {"amount": str(abs(amount)), "currency": "EUR"},
        "remittance_information": list(lines),
    }


COFFEE_API = booked("2026-03-05", -3.5, "PAIEMENT PAR CARTE X0000 CAFE BLEU LYON   04/03")
FILM_API = booked("2026-03-06", -9.99, "PAIEMENT PAR CARTE X0000 FILMS COM PARIS  05/03")
RENT_API = booked("2026-03-10", -800, "PRELEVEMENT 1 Rue Exemple", "Agence", "REF1")
WERO_API = booked("2026-03-11", 12, "VIREMENT EN VOTRE FAVEUR WERO de ALEX MARTIN", "pizza")
OLDER = booked("2026-02-05", -9.99, "PAIEMENT PAR CARTE X0000 FILMS COM PARIS  04/02")
FEED = [OLDER, COFFEE_API, COFFEE_API, FILM_API, RENT_API, WERO_API]


class FakeBank:
    """Answers like the API, one operation per page, with an empty page first."""

    def __init__(self, operations, accounts=(ACCOUNT,)):
        self.operations, self.accounts, self.queries = operations, accounts, []

    def call(self, method, path, params=None, json=None):
        if path == "/aspsps":
            return {"aspsps": [{"name": "Banque", "maximum_consent_validity": 365 * 86400}]}
        if path == "/auth":
            return {"url": "https://bank.example/login"}
        if path == "/sessions":
            return {"accounts": list(self.accounts)}
        if path.endswith("/balances"):
            amount = {"amount": "-10.50", "currency": "EUR"}
            return {
                "balances": [
                    {"balance_type": "CLAV", "balance_amount": {"amount": "99"}},
                    {"balance_type": "CLBD", "balance_amount": amount, "reference_date": None},
                ]
            }
        self.queries.append(params)
        since = params.get("date_from", "")
        found = [op for op in self.operations if op["booking_date"] >= since]
        page = int(params.get("continuation_key", 0))
        more = {"continuation_key": str(page + 1)} if page < len(found) else {}
        return {"transactions": found[page - 1 : page] if page else [], **more}


LOGIN = Login("Banque", "https://bank.example", "s1", datetime(2026, 9, 1, tzinfo=UTC))
BACK = f"{enable_banking.REDIRECT}?code=c&state=s1"


def connect(conn, bank, today=TODAY):
    return enable_banking.finish_login(conn, bank, LOGIN, BACK, today)


def labels(conn):
    return sorted(op.label for op in store.load_operations(conn, CATEGORIES))


def test_a_new_user_gets_the_whole_history_then_only_what_is_new():
    conn, bank = (
        store.connect(":memory:"),
        FakeBank([*FEED, booked("2026-03-19", -1, "x", status="PDNG")]),
    )
    assert connect(conn, bank) == [("success", "Banque : 6 nouvelle(s) opération(s)")]
    assert bank.queries[0] == {"strategy": "longest"}
    assert store.latest_balances(conn) == {"Banque · Dépôt": (-1050, TODAY)}
    assert store.load_periods(conn) == [("Banque · Dépôt", date(2026, 2, 5), TODAY)]

    bank.operations.append(booked("2026-03-21", -5, "PAIEMENT PAR CARTE X0000 CHEZ LEA 20/03"))
    bank.queries.clear()
    tomorrow = TODAY + timedelta(days=2)
    assert enable_banking.sync(conn, bank, tomorrow) == [("Banque · Dépôt", 1)]
    assert bank.queries[0] == {"date_from": "2026-03-06"}
    assert enable_banking.sync(conn, bank, tomorrow) == [("Banque · Dépôt", 0)]
    enable_banking.sync(conn, bank, TODAY + timedelta(days=90))
    assert bank.queries[-1]["strategy"] == "longest"


def test_a_new_login_keeps_the_same_account():
    conn = store.connect(":memory:")
    connect(conn, FakeBank(FEED))
    renewed = FakeBank(FEED, [{**ACCOUNT, "uid": "u2"}])
    assert connect(conn, renewed) == [("success", "Banque : 0 nouvelle(s) opération(s)")]
    assert [account.uid for account in linking.linked_accounts(conn)] == ["u2"]


def test_two_accounts_of_the_same_name_stay_apart_and_cards_are_left_out():
    second = {**ACCOUNT, "uid": "u2", "identification_hash": "h2", "cash_account_type": "SVGS"}
    card = {**ACCOUNT, "uid": "u3", "identification_hash": "h3", "cash_account_type": "CARD"}
    conn = store.connect(":memory:")
    unstable = {**ACCOUNT, "uid": "u4", "identification_hash": None}
    messages = connect(conn, FakeBank([COFFEE_API], [ACCOUNT, second, card, unstable]))
    assert messages[-1][1].startswith("2 compte(s) ignoré(s)")
    linked = linking.linked_accounts(conn)
    assert [(a.name, a.savings) for a in linked] == [
        ("Banque · Dépôt", False),
        ("Banque · Dépôt 2", True),
    ]


@pytest.fixture
def filed(export):
    """A database fed by files, where categories were chosen."""
    conn = store.connect(":memory:")
    rows = [COFFEE, COFFEE, FILM, RENT, WERO]
    store.import_file(conn, export({CHECKING: ("1,00 €", rows)}))
    store.remember_keys(conn, {"CAFE BLEU LYON": "Restos & bars"})
    by_key = {op.key: op for op in store.load_operations(conn, CATEGORIES)}
    store.file_operation(conn, by_key["Filmo"], "Abonnements", whole_key=True)
    store.file_operation(conn, by_key["1 Rue Exemple"], "Logement", whole_key=True)
    store.file_operation(conn, by_key[None], "Restos & bars", whole_key=False)
    return conn


def march(conn):
    ops = kpis.in_month(store.load_operations(conn, CATEGORIES), "2026-03")
    return sorted(
        (op.date, op.amount, op.kind, op.key or "", op.category, op.by_model) for op in ops
    )


def test_the_history_of_the_files_is_taken_over(filed, export):
    before = march(filed)
    messages = connect(filed, FakeBank(FEED))
    assert messages[0] == ("success", "Banque : 1 nouvelle(s) opération(s)")
    assert "Compte de Dépôt" in messages[1][1]
    assert march(filed) == before
    assert labels(filed) == sorted("\n".join(op["remittance_information"]) for op in FEED)
    # The API never gives the clean name of the shop, yet its older payment is filed under it.
    [older] = kpis.in_month(store.load_operations(filed, CATEGORIES), "2026-02")
    assert (older.key, older.category) == ("Filmo", "Abonnements")
    # From then on a file adds nothing to this account.
    assert store.import_file(filed, export({CHECKING: ("1,00 €", [COFFEE, FILM])}, "b.xlsx")) == 0


def test_nothing_changes_when_the_histories_disagree(filed):
    before = labels(filed)
    second = {**ACCOUNT, "uid": "u0", "identification_hash": "h0", "cash_account_type": "SVGS"}
    with pytest.raises(linking.AdoptionError, match="1 opération"):
        connect(filed, FakeBank([op for op in FEED if op is not RENT_API], [second, ACCOUNT]))
    assert labels(filed) == before
    assert linking.linked_accounts(filed) == [] and linking.load_connections(filed) == {}


def test_another_bank_is_not_mistaken_for_the_file_account(filed):
    other = [COFFEE_API, booked("2026-03-07", -44, "PAIEMENT PAR CARTE X0000 CHEZ LEA 06/03")]
    messages = connect(filed, FakeBank(other))
    assert messages[0] == ("success", "Banque : 2 nouvelle(s) opération(s)")
    assert messages[1][0] == "warning" and "Compte de Dépôt" in messages[1][1]


def test_a_history_the_bank_only_starts_to_give_is_not_added_apart(filed):
    before = labels(filed)
    with pytest.raises(linking.AdoptionError, match="3 opération"):
        connect(filed, FakeBank([COFFEE_API, COFFEE_API]))
    [(level, text)] = connect(filed, FakeBank([]))
    assert level == "warning" and "Compte de Dépôt" in text
    assert labels(filed) == before and linking.linked_accounts(filed) == []
    assert linking.load_connections(filed) == {}


def test_an_empty_answer_after_a_long_pause_leaves_no_hole():
    conn, bank = store.connect(":memory:"), FakeBank([COFFEE_API])
    connect(conn, bank)
    bank.operations = []
    enable_banking.sync(conn, bank, TODAY + timedelta(days=100))
    bank.operations = [COFFEE_API, booked("2026-04-20", -5, "PAIEMENT PAR CARTE X0000 LEA 19/04")]
    report = enable_banking.sync(conn, bank, TODAY + timedelta(days=101))
    assert report == [("Banque · Dépôt", 1)]


def test_an_empty_file_account_does_not_keep_a_bank_out(export):
    conn = store.connect(":memory:")
    store.import_file(conn, export({CHECKING: ("1,00 €", [])}))
    connect(conn, FakeBank([]))
    assert [account.name for account in linking.linked_accounts(conn)] == ["Banque · Dépôt"]


def test_operations_older_than_the_last_reading_are_not_added_again(filed):
    # The bank first gives March 10 on, so that the older labels stay those of the file.
    connect(filed, FakeBank([RENT_API, WERO_API]), TODAY + timedelta(days=5))
    before = labels(filed)
    later, bank = TODAY + timedelta(days=100), FakeBank(FEED)
    assert enable_banking.sync(filed, bank, later) == [("Compte de Dépôt", 0)]
    assert bank.queries[0] == {"strategy": "longest"}
    connect(filed, FakeBank(FEED), later)
    assert labels(filed) == before


def test_an_account_empty_at_first_gets_its_whole_history_later():
    conn, bank = store.connect(":memory:"), FakeBank([])
    connect(conn, bank)
    bank.operations = FEED
    assert enable_banking.sync(conn, bank, TODAY) == [("Banque · Dépôt", 6)]


def test_an_account_that_fails_at_login_does_not_stop_the_others():
    conn = store.connect(":memory:")
    second = {**ACCOUNT, "uid": "u2", "identification_hash": "h2", "name": "Joint"}
    bank = FakeBank([COFFEE_API], [ACCOUNT, second])
    answer = bank.call

    def call(method, path, **options):
        if "/u1/" in path:
            raise BankError("panne")
        return answer(method, path, **options)

    bank.call = call
    messages = connect(conn, bank)
    assert messages[-1][0] == "error" and "panne" in messages[-1][1]
    assert [account.name for account in linking.linked_accounts(conn)] == ["Banque · Joint"]
    bank.accounts = [ACCOUNT]
    with pytest.raises(BankError, match="panne"):
        connect(conn, bank)


def test_two_shops_paid_the_same_do_not_exchange_their_names(export):
    conn = store.connect(":memory:")
    twin = ("05/03/2026", "Paiement par carte - X0000 KIOSQUE LYON   04/03 - Kiosque", 3.5, None)
    store.import_file(conn, export({CHECKING: ("1,00 €", [COFFEE, twin])}))
    kiosk = booked("2026-03-05", -3.5, "PAIEMENT PAR CARTE X0000 KIOSQUE LYON   04/03")
    renamed = booked("2026-03-05", -3.5, "PAIEMENT PAR CARTE X0000 CAFE BLEU SAS 04/03")
    connect(conn, FakeBank([kiosk, renamed]))
    assert [tuple(row) for row in conn.execute("SELECT * FROM aliases")] == [
        ("KIOSQUE LYON", "Kiosque")
    ]


def test_an_unreadable_answer_is_an_error_of_that_account_only():
    conn, bank = store.connect(":memory:"), FakeBank([COFFEE_API])
    connect(conn, bank)
    bank.operations = [{"booking_date": "2026-03-20", "status": "BOOK"}]
    [(name, error)] = enable_banking.sync(conn, bank, TODAY)
    assert name == "Banque · Dépôt" and "illisible" in error


def test_a_failing_bank_does_not_stop_the_others():
    conn = store.connect(":memory:")
    second = {**ACCOUNT, "uid": "u2", "identification_hash": "h2", "name": "Joint"}
    bank = FakeBank([COFFEE_API], [ACCOUNT, second])
    connect(conn, bank)
    answer = bank.call

    def call(method, path, **options):
        if "/u1/" in path:
            raise BankError("panne")
        return answer(method, path, **options)

    bank.call = call
    report = enable_banking.sync(conn, bank, TODAY)
    assert report == [("Banque · Dépôt", "panne"), ("Banque · Joint", 0)]
    late = enable_banking.sync(conn, bank, date(2026, 9, 1))
    assert all("expiré" in result for _, result in late)


@pytest.mark.parametrize(
    "query", ["code=c&state=other", "state=s1", "error=access_denied&state=s1"]
)
def test_an_address_from_elsewhere_is_refused(query):
    conn = store.connect(":memory:")
    with pytest.raises(BankError):
        enable_banking.finish_login(
            conn, FakeBank([]), LOGIN, f"{enable_banking.REDIRECT}?{query}", TODAY
        )
    assert linking.load_connections(conn) == {}


def test_the_key_is_private_and_named_after_the_application(tmp_path):
    client = enable_banking.Client(tmp_path / "eb")
    name = "12345678-1234-1234-1234-123456789abc"
    with pytest.raises(BankError):
        client.save_key("autre.pem", b"PRIVATE KEY")
    client.save_key(f"{name} (1).pem", b"-----BEGIN PRIVATE KEY-----")
    assert client.key_file().stem == name and client.key_file().stat().st_mode & 0o777 == 0o600


def test_the_dialog_connects_a_bank(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    (tmp_path / "enable-banking").mkdir()
    (tmp_path / "enable-banking" / "app.pem").write_text("key")
    monkeypatch.setenv("SPENDING_DATA", str(tmp_path))
    bank = FakeBank(FEED)
    monkeypatch.setattr(enable_banking.Client, "call", lambda self, *a, **k: bank.call(*a, **k))
    monkeypatch.setattr(enable_banking.secrets, "token_urlsafe", lambda _: "s1")

    def button(label):
        return next(b for b in app.button if b.label == label)

    app = AppTest.from_file("../src/spending_dashboard/app.py", default_timeout=30).run()
    button("Banques").click().run()
    choice = next(box for box in app.selectbox if box.label.startswith("Banque à connecter"))
    choice.select("Banque").run()
    button("Se connecter").click().run()
    app.text_input[0].input("https://localhost:8443/callb")
    button("Terminer").click().run()
    assert "en entier" in app.error[0].value  # and the login goes on
    app.text_input[0].input(BACK)
    button("Terminer").click().run()
    assert not app.exception
    assert [m.value for m in app.success] == ["Banque : 6 nouvelle(s) opération(s)"]
