"""Pure computations on operations. Amounts are cents; spending is positive."""

from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import accumulate
from statistics import median
from typing import NamedTuple
from unicodedata import combining, normalize

from spending_dashboard.labels import CARD, DEBIT, TRANSFER
from spending_dashboard.store import INCOME, SAVINGS, UNFILED, Categories, Op

NEW_DAYS = 60
PROJECTION_FROM_DAY = 7
# Shown beside the numbers, so the state of a budget never depends on a color.
OVER, SOON, WITHIN, UNLIMITED = "⚠ Dépassé", "Dépassement prévu", "Dans le budget", "Sans plafond"


def month_of(day: date) -> str:
    return f"{day:%Y-%m}"


def _plain(text: str) -> str:
    return "".join(c for c in normalize("NFKD", text.casefold()) if not combining(c))


def search(ops: list[Op], text: str) -> list[Op]:
    """Operations whose label has every word of the text, whatever the case and the accents."""
    words = _plain(text).split()
    return [op for op in ops if all(word in _plain(f"{op.label} {op.key or ''}") for word in words)]


def in_month(ops: list[Op], month: str) -> list[Op]:
    return [op for op in ops if month_of(op.date) == month]


def month_before(month: str) -> str:
    return month_of(date.fromisoformat(f"{month}-01") - timedelta(days=1))


def spending_ops(ops: list[Op]) -> list[Op]:
    """Refunds count against their category. An unfiled credit may be income, so it waits."""
    return [
        op
        for op in ops
        if not op.internal
        and op.category not in (INCOME, SAVINGS)
        and not (op.category == UNFILED and op.amount > 0)
    ]


def spending(ops: list[Op]) -> int:
    return -sum(op.amount for op in spending_ops(ops))


def by_category(ops: list[Op]) -> dict[str, int]:
    totals = defaultdict(int)
    for op in spending_ops(ops):
        totals[op.category] -= op.amount
    return dict(totals)


def monthly_flows(ops: list[Op], months, flows: list[str], flow_of) -> list[tuple[str, str, int]]:
    """(month, flow, spending) for each month and flow. `flow_of` gives the flow of a category."""
    rows = []
    for month in months:
        totals = dict.fromkeys(flows, 0)
        for category, cents in by_category(in_month(ops, month)).items():
            totals[flow_of(category)] += cents
        rows += [(month, flow, cents) for flow, cents in totals.items()]
    return rows


def changes(ops: list[Op], before: list[Op]) -> list[tuple[str, int]]:
    """Change of spending per category between two stretches, the largest first."""
    now, then = by_category(ops), by_category(before)
    moved = [(name, now.get(name, 0) - then.get(name, 0)) for name in {*now, *then}]
    return sorted((item for item in moved if item[1]), key=lambda item: (-abs(item[1]), item[0]))


def running_spending(ops: list[Op], last: int) -> list[int]:
    """Spending since the first day of the month, for each day up to `last`."""
    by_day = defaultdict(int)
    for op in spending_ops(ops):
        by_day[op.date.day] -= op.amount
    return list(accumulate(by_day[day] for day in range(1, last + 1)))


def top_merchants(ops: list[Op], limit: int = 10) -> list[tuple[str, int]]:
    totals = defaultdict(int)
    for op in spending_ops(ops):
        if op.kind == CARD:
            totals[op.key] -= op.amount
    return sorted(totals.items(), key=lambda item: -item[1])[:limit]


def income(ops: list[Op]) -> int:
    return sum(op.amount for op in ops if op.category == INCOME and not op.internal)


def left_over(ops: list[Op]) -> int:
    """What is left of the income after spending. Savings are not deducted."""
    return income(ops) - spending(ops)


def savings(ops: list[Op]) -> int:
    """Transfers into the savings accounts and to savings held elsewhere, minus withdrawals."""
    own = sum(op.amount for op in ops if op.savings and op.kind == TRANSFER)
    # From a savings account to savings elsewhere, the two terms cancel out: nothing new is saved.
    return own - sum(op.amount for op in ops if op.category == SAVINGS and not op.internal)


def savings_since_january(ops: list[Op], month: str) -> int:
    return savings([op for op in ops if f"{month[:4]}-01" <= month_of(op.date) <= month])


def savings_rate(ops: list[Op]) -> float | None:
    earned = income(ops)
    return savings(ops) / earned if earned > 0 else None


def is_fixed(op: Op, categories: Categories) -> bool:
    return op.category in categories.fixed or op.kind == DEBIT


def variable_ops(ops: list[Op], categories: Categories) -> list[Op]:
    return [op for op in ops if not is_fixed(op, categories)]


def fixed_spending(ops: list[Op], categories: Categories) -> int:
    return spending([op for op in ops if is_fixed(op, categories)])


def unfiled(ops: list[Op]) -> list[Op]:
    return [op for op in ops if op.category == UNFILED and not op.internal]


def covered_days(periods: list[tuple[str, date, date]], month: str) -> set[int]:
    """Days known for every current account followed by then: half-known days would look cheap."""
    # shortcut: a closed account leaves all the later days unknown; add an end date when it happens.
    spans = defaultdict(list)
    for account, start, end in periods:
        spans[account].append((start, end))

    def known(day: date) -> bool:
        followed = [found for found in spans.values() if min(found)[0] <= day]
        return bool(followed) and all(
            any(start <= day <= end for start, end in found) for found in followed
        )

    year, number = map(int, month.split("-"))
    return {day for day in range(1, days_in(month) + 1) if known(date(year, number, day))}


def days_in(month: str) -> int:
    return monthrange(*map(int, month.split("-")))[1]


def previous_ops(
    ops: list[Op], periods: list[tuple[str, date, date]], month: str
) -> tuple[list[Op], str, int] | None:
    """Same stretch of the month before, with that month and its last day compared.

    A partial month is only comparable to the same days, and both must be fully covered.
    """
    covered = covered_days(periods, month)
    previous = month_before(month)
    if not covered or covered != set(range(1, max(covered) + 1)):
        return None
    last = days_in(previous)
    if len(covered) < days_in(month):
        last = min(last, max(covered))
    if not set(range(1, last + 1)) <= covered_days(periods, previous):
        return None
    return [op for op in in_month(ops, previous) if op.date.day <= last], previous, last


def projection(spent: int, covered: set[int], month: str) -> int | None:
    """Spending at the end of the month at the current pace, None when it is too early."""
    if not covered or max(covered) < PROJECTION_FROM_DAY:
        return None
    return round(spent / len(covered) * days_in(month))


class Budget(NamedTuple):
    category: str
    limit: int | None
    spent: int
    ahead: int | None
    state: str


def budget_rows(
    month_ops: list[Op],
    month: str,
    covered: set[int],
    saved: dict[str, int],
    categories: Categories,
) -> list[Budget]:
    """Limit, spending and projection of each variable category."""
    totals = by_category(month_ops)
    complete = len(covered) == days_in(month)
    rows = []
    for category in categories.variable:
        limit, spent = saved.get(category), totals.get(category, 0)
        ahead = spent if complete else projection(spent, covered, month)
        if limit is None:
            state = UNLIMITED
        elif spent > limit:
            state = OVER
        elif ahead is not None and ahead > limit:
            state = SOON
        else:
            state = WITHIN
        rows.append(Budget(category, limit, spent, ahead, state))
    return rows


def pace(ops: list[Op], periods: list[tuple[str, date, date]], month: str) -> dict[str, list[int]]:
    """Running spending of the month up to its last known day, and of the month before if whole."""
    before = month_before(month)
    last = max(covered_days(periods, month), default=days_in(month))
    series = {month: running_spending(in_month(ops, month), last)}
    if len(covered_days(periods, before)) == days_in(before):
        series[before] = running_spending(in_month(ops, before), days_in(before))
    return series


@dataclass(frozen=True)
class Recurring:
    key: str
    category: str
    monthly: int
    yearly: int
    since: date


def debits_by_key(ops: list[Op]) -> dict[str, list[Op]]:
    groups = defaultdict(list)
    for op in ops:
        if op.key and op.amount < 0 and not op.internal and op.category != SAVINGS:
            groups[op.key].append(op)
    return groups


def recurring(ops: list[Op], categories: Categories) -> list[Recurring]:
    """Regular payments that are still active.

    Direct debits, and card payments in a fixed category, are regular by nature: their amount may
    change and one creditor may hold several contracts. Anything else must be paid once a month for
    3 months in a row, within 20% of the median.
    """
    if not ops:
        return []
    last = _index(max(op.date for op in ops))
    found = []
    for key, group in debits_by_key(ops).items():
        months = defaultdict(list)
        for op in group:
            months[_index(op.date)].append(op)
        if max(months) < last - 1:
            continue
        if group[0].kind == DEBIT:
            regular = len(months) >= 2
        elif group[0].category in categories.fixed:
            regular = len(months) >= 3
        else:
            regular = _steady(months)
        if regular:
            # The median of the last 3 months follows a new price without trusting a partial month.
            totals = [-sum(op.amount for op in months[index]) for index in sorted(months)]
            monthly = round(median(totals[-3:]))
            since = min(op.date for op in group)
            found.append(Recurring(key, group[0].category, monthly, monthly * 12, since))
    return sorted(found, key=lambda item: -item.yearly)


def _steady(months: dict[int, list[Op]]) -> bool:
    latest, run = max(months), []
    while len(months.get(latest - len(run), [])) == 1:
        run.append(-months[latest - len(run)][0].amount)
    return len(run) >= 3 and all(abs(paid - median(run)) <= 0.2 * median(run) for paid in run)


def new_subscriptions(ops: list[Op]) -> list[Op]:
    """First payment of each direct debit or subscription that appeared in the last 60 days."""
    if not ops:
        return []
    limit = max(op.date for op in ops) - timedelta(days=NEW_DAYS)
    if min(op.date for op in ops) >= limit:
        return []  # not enough history to call anything new
    firsts = [min(group, key=lambda op: op.date) for group in debits_by_key(ops).values()]
    return [
        op
        for op in firsts
        if op.date >= limit and (op.kind == DEBIT or op.category == "Abonnements")
    ]


def _index(day: date) -> int:
    return day.year * 12 + day.month
