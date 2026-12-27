from conftest import CHECKING, COFFEE, FILM

from spending_dashboard import store
from spending_dashboard.store import Categories

CATEGORIES = Categories(fixed=["Logement"], variable=["Restos & bars", "Santé"])


def test_overlapping_exports_keep_real_twins(march, export):
    conn = store.connect(":memory:")
    assert store.import_file(conn, march) == 8
    assert store.import_file(conn, march) == 0
    longer = export({CHECKING: ("1,00 €", [COFFEE, COFFEE, COFFEE, FILM])}, "b.xlsx")
    assert store.import_file(conn, longer) == 1


def test_only_own_transfers_are_internal(march):
    conn = store.connect(":memory:")
    store.import_file(conn, march)
    internal = [op for op in store.load_operations(conn, CATEGORIES) if op.internal]
    assert sorted(op.amount for op in internal) == [-50000, 50000]


def test_choice_on_an_operation_wins_over_its_key(march):
    conn = store.connect(":memory:")
    store.import_file(conn, march)

    def coffees():
        ops = store.load_operations(conn, CATEGORIES)
        return [op for op in ops if op.key == "CAFE BLEU LYON"]

    store.file_operation(conn, coffees()[0], "Restos & bars", whole_key=True)
    store.file_operation(conn, coffees()[0], "Santé", whole_key=False)
    assert [op.category for op in coffees()] == ["Santé", "Restos & bars"]
    store.remember_keys(conn, {"CAFE BLEU LYON": "Logement"})
    assert coffees()[1].category == "Restos & bars"
    renamed = Categories(fixed=[], variable=["Santé"])
    ops = [op for op in store.load_operations(conn, renamed) if op.key == "CAFE BLEU LYON"]
    assert ops[1].category == store.UNFILED


def test_inbox_archives_good_files_and_keeps_bad_ones(tmp_path, march):
    inbox, archive = tmp_path / "inbox", tmp_path / "archive"
    inbox.mkdir()
    archive.mkdir()
    (archive / "ok.xlsx").write_bytes(b"older export")
    march.rename(inbox / "ok.xlsx")
    (inbox / "bad.xlsx").write_bytes(b"not a workbook")
    report = store.import_inbox(store.connect(":memory:"), inbox, archive)
    assert report["ok.xlsx"] == 8 and isinstance(report["bad.xlsx"], str)
    assert [path.name for path in inbox.iterdir()] == ["bad.xlsx"]
    assert (archive / "ok.xlsx").read_bytes() == b"older export"
    assert (archive / "ok-1.xlsx").exists()


def test_old_wero_keys_are_removed_but_their_category_stays(tmp_path):
    path = tmp_path / "banking.sqlite"
    conn = store.connect(path)
    rows = [
        ("Virement émis - VIR INST WERO vers ALEX", "VIR INST WERO vers ALEX", None),
        ("Virement émis - VIR INST WERO vers ALEX", "VIR INST WERO vers ALEX", "Logement"),
        ("Virement émis - VIR INST WERO vers SAM", "VIR INST WERO vers SAM", None),
        ("Virement émis - WERONIKA", "WERONIKA", None),
    ]
    with conn:
        conn.executemany(
            "INSERT INTO operations (account, date, label, amount, kind, key, category)"
            " VALUES ('Compte', '2026-03-01', ?, -100, 'transfer', ?, ?)",
            rows,
        )
        conn.execute("INSERT INTO key_categories VALUES ('VIR INST WERO vers ALEX', 'Santé')")
    conn.close()
    ops = store.load_operations(store.connect(path), CATEGORIES)
    assert [(op.key, op.category) for op in ops] == [
        (None, "Santé"),
        (None, "Logement"),
        (None, store.UNFILED),
        ("WERONIKA", store.UNFILED),
    ]


def test_only_unconfirmed_card_keys_are_filed_by_the_model(march):
    conn = store.connect(":memory:")
    store.import_file(conn, march)
    store.remember_keys(conn, {"CAFE BLEU LYON": "Restos & bars", "Filmo": "Santé"})

    def ops(key):
        return [op for op in store.load_operations(conn, CATEGORIES) if op.key == key]

    assert [op.by_model for op in ops("CAFE BLEU LYON")] == [True, True]
    store.file_operation(conn, ops("CAFE BLEU LYON")[0], "Santé", whole_key=False)
    assert [op.by_model for op in ops("CAFE BLEU LYON")] == [False, True]
    store.file_operation(conn, ops("Filmo")[0], "Santé", whole_key=True)
    assert not ops("Filmo")[0].by_model
    conn.execute("DELETE FROM corrected_keys")  # card filed before tracking
    assert ops("Filmo")[0].by_model
    rent = ops("1 Rue Exemple")[0]
    store.file_operation(conn, rent, "Logement", whole_key=True)
    conn.execute("DELETE FROM corrected_keys")  # the model never files a direct debit
    assert not ops("1 Rue Exemple")[0].by_model


def test_accounts_of_an_older_database_are_registered(tmp_path, march):
    path = tmp_path / "banking.sqlite"
    conn = store.connect(path)
    store.import_file(conn, march)
    conn.execute("DROP TABLE accounts")
    conn.close()
    conn = store.connect(path)
    ops = store.load_operations(conn, CATEGORIES)
    assert {op.account for op in ops if op.savings} == {"LDD Solidaire"} and len(ops) == 8
    assert {account for account, _, _ in store.load_periods(conn)} == {"Compte de Dépôt"}
