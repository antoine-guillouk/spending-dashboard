from datetime import date

from banking import kpis
from banking.store import Categories, Op

CATEGORIES = Categories(fixed=["Logement", "Abonnements"], variable=["Restos & bars", "Transport"])


def op(day, amount, category, kind="card", key="K", account="Compte de Dépôt", internal=False):
    return Op(0, account, date.fromisoformat(day), "x", amount, kind, key, category, internal)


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


def test_projection_follows_the_export_and_not_today():
    periods = [
        ("Compte de Dépôt", date(2026, 3, 1), date(2026, 3, 8)),
        ("Compte de Dépôt", date(2026, 3, 5), date(2026, 3, 10)),
        ("LDD", date(2026, 3, 1), date(2026, 3, 31)),
    ]
    covered = kpis.covered_days(periods, "2026-03")
    assert covered == set(range(1, 11))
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
    variable = [
        op for op in MARCH if op.category not in CATEGORIES.fixed and op.kind != "direct_debit"
    ]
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
