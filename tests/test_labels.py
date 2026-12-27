import pytest

from spending_dashboard.labels import classify_label


@pytest.mark.parametrize(
    ("exported", "synced", "expected"),
    [
        (
            "Paiement par carte - X0000 CAFE BLEU LYON   04/03",
            "PAIEMENT PAR CARTE X0000 CAFE BLEU LYON   04/03",
            ("card", "CAFE BLEU LYON"),
        ),
        (
            "Prélèvement - Agence - Loyer\nREF1\nREF2",
            "PRELEVEMENT Agence\nLoyer\nREF1",
            ("direct_debit", "Agence"),
        ),
        (
            "Virement en votre faveur - WERO de ALEX MARTIN - pizza",
            "VIREMENT EN VOTRE FAVEUR WERO de ALEX MARTIN\npizza",
            ("transfer", None),
        ),
        (
            "Virement émis - VIR INST WERO vers ALEX MARTIN - pizza",
            "VIREMENT EMIS VIR INST WERO vers ALEX MARTIN\npizza",
            ("transfer", None),
        ),
        (
            "Virement émis - WERONIKA NOWAK",
            "VIREMENT EMIS WERONIKA NOWAK",
            ("transfer", "WERONIKA NOWAK"),
        ),
        (
            "Virement en votre faveur - MUTUA 123456789 - X",
            "VIREMENT EN VOTRE FAVEUR MUTUA 123456789\nX",
            ("transfer", "MUTUA"),
        ),
        (
            "Retrait au distributeur - X0000 LYON 04/03",
            "RETRAIT AU DISTRIBUTEUR X0000 LYON 04/03",
            ("other", None),
        ),
    ],
)
def test_the_export_and_the_api_read_the_same(exported, synced, expected):
    assert classify_label(exported) == classify_label(synced) == expected


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Paiement par carte - X0000 FILMS COM PARIS  05/03 - Filmo", ("card", "Filmo")),
        ("Virement permanent - LOYER MARTIN - mars", ("transfer", "LOYER MARTIN")),
        ("Virement émis instantané - ALEX - mars", ("transfer", "ALEX")),
        ("Virement", ("transfer", None)),
        ("VIREMENT PERMANENT SCI MARTIN", ("transfer", "PERMANENT SCI MARTIN")),
        ("Prélèvement SEPA - Agence", ("other", None)),
        ("Prélèvement", ("direct_debit", None)),
        ("REMISE CARTE CADEAU ALEX MARTIN", ("other", None)),
    ],
)
def test_reads_the_other_wordings(label, expected):
    assert classify_label(label) == expected
