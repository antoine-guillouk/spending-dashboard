from dataclasses import replace
from datetime import date

from spending_dashboard import kpis
from spending_dashboard.store import Categories, Op

CATEGORIES = Categories(fixed=["Logement", "Abonnements"], variable=["Restos & bars", "Transport"])


def op(day, amount, category, kind="card", key="K", account="Compte de Dépôt", internal=False):
    savings = account != "Compte de Dépôt"
    day = date.fromisoformat(day)
    return Op(0, account, day, "x", amount, kind, key, category, internal, savings=savings)


MARCH = [
    op("2026-03-02", -5000, "Restos & bars"),
    op("2026-03-03", 1200, "Restos & bars", "transfer", None),
    op("2026-03-04", -8000, "Transport", "direct_debit"),
    op("2026-03-05", -80000, "Logement", "direct_debit"),
    op("2026-03-06", -700, "À classer"),
    op("2026-03-07", 2000, "À classer", "transfer", None),
    op("2026-03-08", -50000, "À classer", "transfer", account="LDD", internal=True),
    op("2026-03-08", 50000, "À classer", "transfer", internal=True),
]


def test_spending_nets_refunds_and_skips_internal_transfers():
    assert kpis.by_category(MARCH) == {
        "Restos & bars": 3800, "Transport": 8000, "Logement": 80000, "À classer": 700,
    }  # fmt: skip
    assert kpis.spending(MARCH) == 92500
    assert kpis.fixed_spending(MARCH, CATEGORIES) == 88000
    assert len(kpis.unfiled(MARCH)) == 2


def test_savings_rate_needs_income():
    assert kpis.savings(MARCH) == -50000
    assert kpis.savings_rate(MARCH) is None
    paid = [*MARCH, op("2026-03-28", 200000, "Revenus", "transfer")]
    assert kpis.savings_rate(paid) == -0.25


def test_left_over_ignores_savings_and_may_be_negative():
    assert kpis.left_over(MARCH) == -92500
    saved = op("2026-03-29", -10000, "Épargne", "transfer")
    paid = [*MARCH, op("2026-03-28", 200000, "Revenus", "transfer"), saved]
    assert kpis.left_over(paid) == 107500


def test_monthly_flows_fill_the_empty_ones():
    flows = {"Transport": "Out", "Logement": "Home", "Restos & bars": "Out", "À classer": "Other"}
    rows = kpis.monthly_flows(MARCH, ["2026-02", "2026-03"], ["Home", "Out", "Other"], flows.get)
    assert [cents for _, _, cents in rows] == [0, 0, 0, 80000, 11800, 700]


def test_changes_cover_categories_of_both_stretches():
    before = [op("2026-02-02", -5000, "Transport"), op("2026-02-03", -900, "Restos & bars")]
    after = [op("2026-03-02", -900, "Restos & bars"), op("2026-03-03", -700, "Logement")]
    assert kpis.changes(after, before) == [("Transport", -5000), ("Logement", 700)]


def test_running_spending_fills_the_days_without_operations():
    assert kpis.running_spending(MARCH, 5) == [0, 5000, 3800, 11800, 91800]


def test_search_ignores_case_accents_and_word_order():
    cafe = replace(op("2026-03-02", -500, "Transport"), label="Paiement CAFÉ BLEU LYON\nREF1")
    train = replace(op("2026-03-03", -900, "Transport", key="Train"), label="x")
    assert kpis.search([cafe, train], "lyon cafe") == [cafe]
    assert kpis.search([cafe, train], "TRAIN") == [train]
    assert kpis.search([cafe, train], " ") == [cafe, train]
    assert kpis.search([cafe, train], "cafe train") == []


def test_projection_follows_the_export_and_not_today():
    periods = [
        ("Compte de Dépôt", date(2026, 3, 1), date(2026, 3, 8)),
        ("Compte de Dépôt", date(2026, 3, 5), date(2026, 3, 10)),
    ]
    covered = kpis.covered_days(periods, "2026-03")
    assert covered == set(range(1, 11))
    other = ("Autre banque", date(2026, 3, 4), date(2026, 3, 31))
    # A bank added on the 4th does not hide the days before, and both are needed from then on.
    assert kpis.covered_days([*periods, other], "2026-03") == set(range(1, 11))
    assert kpis.covered_days([*periods, other], "2026-04") == set()
    assert kpis.covered_days([], "2026-03") == set()
    assert kpis.projection(10000, covered, "2026-03") == 31000
    assert kpis.projection(10000, {1, 2, 3}, "2026-03") is None


def test_recurring_card_payments_must_be_steady():
    ops = [op(f"2026-0{m}-05", -1000 - m, "Transport", key="Pass") for m in (1, 2, 3)]
    ops += [op(f"2026-0{m}-06", -amount, "Transport", key="Train")
            for m, amount in ((1, 1000), (2, 5000), (3, 900))]  # fmt: skip
    ops += [op(f"2026-0{m}-07", -500, "Restos & bars", key="Two months") for m in (2, 3)]
    found = kpis.recurring(ops, CATEGORIES)
    assert [(item.key, item.yearly) for item in found] == [("Pass", 12024)]


def test_recurring_direct_debits_may_vary():
    def debit(day, amount, key):
        return op(day, -amount, "À classer", "direct_debit", key)

    ops = [debit(f"2026-0{m}-{day}", paid, "Two contracts")
           for m in (1, 2, 3, 4) for day, paid in (("05", 2000), ("25", 1000))][:-1]  # fmt: skip
    ops += [debit("2026-01-08", 2100, "New price"), debit("2026-03-08", 3900, "New price")]
    ops += [debit("2026-04-08", 3900, "New price")]
    ops += [debit("2026-01-09", 5000, "Stopped"), debit("2026-02-09", 5000, "Stopped")]
    ops += [debit("2026-04-10", 700, "Only once")]
    # A first payment that is out of line does not hide a subscription paid by card.
    ops += [op(f"2026-0{m}-15", -paid, "Abonnements", key="Card")
            for m, paid in ((1, 288), (2, 2279), (3, 2294), (4, 2225))]  # fmt: skip
    found = {item.key: item.monthly for item in kpis.recurring(ops, CATEGORIES)}
    assert found == {"Two contracts": 3000, "New price": 3900, "Card": 2279}


def test_new_subscriptions_need_older_history():
    recent = op("2026-03-05", -999, "Abonnements", key="Filmo")
    assert kpis.new_subscriptions([recent]) == []
    old = op("2025-12-01", -500, "Restos & bars", key="Old")
    assert kpis.new_subscriptions([old, recent]) == [recent]


def test_savings_held_elsewhere_are_not_spending():
    ops = [op(f"2026-0{m}-05", -40000, "Épargne", "direct_debit") for m in (1, 2, 3)]
    assert kpis.savings(ops) == 120000
    assert kpis.spending(ops) == kpis.fixed_spending(ops, CATEGORIES) == 0
    assert kpis.recurring(ops, CATEGORIES) == []
    assert kpis.savings_since_january(ops, "2026-02") == 80000
    withdrawal = op("2026-03-06", 10000, "Épargne", "transfer")
    assert kpis.savings([withdrawal]) == -10000
    moved = op("2026-03-07", -5000, "Épargne", "transfer", account="Livret A")
    assert kpis.savings([moved]) == 0


def test_figures_agree_with_each_other():
    assert sum(kpis.by_category(MARCH).values()) == kpis.spending(MARCH)
    variable = kpis.variable_ops(MARCH, CATEGORIES)
    assert kpis.spending(variable) == 4500
    assert kpis.fixed_spending(MARCH, CATEGORIES) + kpis.spending(variable) == kpis.spending(MARCH)


def test_a_partial_month_is_compared_to_the_same_days():
    early, late = op("2026-02-10", -100, "Transport"), op("2026-02-11", -900, "Transport")
    february = ("Compte de Dépôt", date(2026, 2, 1), date(2026, 2, 28))
    partial = ("Compte de Dépôt", date(2026, 3, 1), date(2026, 3, 10))
    whole = ("Compte de Dépôt", date(2026, 3, 1), date(2026, 3, 31))
    ops = [early, late]
    assert kpis.previous_ops(ops, [february, partial], "2026-03") == ([early], "2026-02", 10)
    assert kpis.previous_ops(ops, [february, whole], "2026-03") == (ops, "2026-02", 28)
    assert kpis.previous_ops(ops, [partial], "2026-03") is None
    gap = ("Compte de Dépôt", date(2026, 3, 5), date(2026, 3, 10))
    assert kpis.previous_ops(ops, [february, gap], "2026-03") is None


def test_budget_states():
    saved = {"Restos & bars": 3000, "Transport": 9000}

    def states(covered):
        return [row.state for row in kpis.budget_rows(MARCH, "2026-03", covered, saved, CATEGORIES)]

    assert states(set(range(1, 32))) == [kpis.OVER, kpis.WITHIN]
    assert states(set(range(1, 11))) == [kpis.OVER, kpis.SOON]
    assert states({1, 2, 3}) == [kpis.OVER, kpis.WITHIN]
    assert kpis.budget_rows([], "2026-03", set(), {}, CATEGORIES)[0].state == kpis.UNLIMITED


def test_pace_needs_the_whole_month_before():
    march = ("Compte de Dépôt", date(2026, 3, 1), date(2026, 3, 10))
    february = ("Compte de Dépôt", date(2026, 2, 1), date(2026, 2, 28))
    late_february = ("Compte de Dépôt", date(2026, 2, 5), date(2026, 2, 28))
    both = kpis.pace(MARCH, [march, february], "2026-03")
    assert {name: len(totals) for name, totals in both.items()} == {"2026-03": 10, "2026-02": 28}
    assert list(kpis.pace(MARCH, [march, late_february], "2026-03")) == ["2026-03"]


def test_debits_by_key_leave_out_savings():
    paid = op("2026-03-05", -1000, "Abonnements")
    saved = op("2026-03-06", -50000, "Épargne")
    assert kpis.debits_by_key([paid, saved]) == {"K": [paid]}
