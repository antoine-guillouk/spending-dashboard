from datetime import date

import pytest
from conftest import CHECKING, COFFEE

from spending_dashboard.parse import ParseError, parse_export


def test_reads_every_section(march):
    checking, livret, ldd = parse_export(march)
    assert [checking.name, livret.name, ldd.name] == [
        "Compte de Dépôt",
        "Livret A",
        "LDD Solidaire",
    ]
    assert [checking.balance, livret.balance, ldd.balance] == [65862, 1, 600000]
    assert len(checking.operations) == 7 and livret.operations == [] and len(ldd.operations) == 1
    assert [account.savings for account in (checking, livret, ldd)] == [False, True, True]
    assert livret.start == date(2026, 3, 1) and livret.end == date(2026, 3, 20)
    assert [op.amount for op in checking.operations] == [
        -350,
        -350,
        -999,
        -80000,
        1200,
        2000,
        50000,
    ]


@pytest.mark.parametrize(
    "bad",
    [
        ("pas une date", "x", 1, None),
        ("05/03/2026", "x", None, None),
        ("05/03/2026", "x", 1, 1),
        ("05/03/2026", "x", "1,00", None),
        ("05/03/2026", None, 1, None),
    ],
)
def test_unreadable_row_stops_the_import(export, bad):
    with pytest.raises(ParseError, match="ligne"):
        parse_export(export({CHECKING: ("1,00 €", [COFFEE, bad])}))


def test_two_accounts_with_one_name(export):
    accounts = {CHECKING: ("1,00 €", [COFFEE]), CHECKING + "9": ("1,00 €", [COFFEE])}
    with pytest.raises(ParseError, match="deux comptes"):
        parse_export(export(accounts))
