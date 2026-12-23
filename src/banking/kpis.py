"""Pure computations on operations. Amounts are cents; spending is positive."""

from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

from banking.parse import CARD, DEBIT, TRANSFER, is_savings
from banking.store import INCOME, SAVINGS, UNFILED, Categories, Op

NEW_DAYS = 60
PROJECTION_FROM_DAY = 7


def month_of(day: date) -> str:
    return f"{day:%Y-%m}"


def in_month(ops: list[Op], month: str) -> list[Op]:
    return [op for op in ops if month_of(op.date) == month]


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


def top_merchants(ops: list[Op], limit: int = 10) -> list[tuple[str, int]]:
    totals = defaultdict(int)
    for op in spending_ops(ops):
        if op.kind == CARD:
            totals[op.key] -= op.amount
    return sorted(totals.items(), key=lambda item: -item[1])[:limit]


def income(ops: list[Op]) -> int:
    return sum(op.amount for op in ops if op.category == INCOME and not op.internal)


def savings(ops: list[Op]) -> int:
    """Transfers into the savings accounts and to savings held elsewhere, minus withdrawals."""
    own = sum(op.amount for op in ops if is_savings(op.account) and op.kind == TRANSFER)
    # From a savings account to savings elsewhere, the two terms cancel out: nothing new is saved.
    return own - sum(op.amount for op in ops if op.category == SAVINGS and not op.internal)


def savings_rate(ops: list[Op]) -> float | None:
    earned = income(ops)
    return savings(ops) / earned if earned > 0 else None


def fixed_spending(ops: list[Op], categories: Categories) -> int:
    return spending([op for op in ops if op.category in categories.fixed or op.kind == DEBIT])


def unfiled(ops: list[Op]) -> list[Op]:
    return [op for op in ops if op.category == UNFILED and not op.internal]


def covered_days(periods: list[tuple[str, date, date]], month: str) -> set[int]:
    """Days of the month found in an export of the current account."""
    year, number = map(int, month.split("-"))
    return {
        day
        for day in range(1, monthrange(year, number)[1] + 1)
        for account, start, end in periods
        if not is_savings(account) and start <= date(year, number, day) <= end
    }


def days_in(month: str) -> int:
    return monthrange(*map(int, month.split("-")))[1]


def previous_ops(
    ops: list[Op], periods: list[tuple[str, date, date]], month: str
) -> tuple[list[Op], str, int] | None:
    """Same stretch of the month before, with that month and its last day compared.

    A partial month is only comparable to the same days, and both must be fully covered.
    """
    covered = covered_days(periods, month)
    previous = month_of(date.fromisoformat(f"{month}-01") - timedelta(days=1))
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


@dataclass(frozen=True)
class Recurring:
    key: str
    category: str
    monthly: int
    yearly: int
    since: date


def _debits_by_key(ops: list[Op]) -> dict[str, list[Op]]:
    groups = defaultdict(list)
    for op in ops:
        if op.key and op.amount < 0 and not op.internal and op.category != SAVINGS:
            groups[op.key].append(op)
    return groups


def recurring(ops: list[Op]) -> list[Recurring]:
    """Paid once a month for 3 months in a row or more, within 20% of the median, still active."""
    if not ops:
        return []
    last = _index(max(op.date for op in ops))
    found = []
    for key, group in _debits_by_key(ops).items():
        months = defaultdict(list)
        for op in group:
            months[_index(op.date)].append(op)
        latest = max(months)
        run = []
        while len(months.get(latest - len(run), [])) == 1:
            run.append(months[latest - len(run)][0])
        if len(run) < 3 or latest < last - 1:
            continue
        monthly = median(-op.amount for op in run)
        if all(abs(-op.amount - monthly) <= 0.2 * monthly for op in run):
            found.append(
                Recurring(key, run[0].category, round(monthly), round(monthly * 12), run[-1].date)
            )
    return sorted(found, key=lambda item: -item.yearly)


def new_subscriptions(ops: list[Op]) -> list[Op]:
    """First payment of each direct debit or subscription that appeared in the last 60 days."""
    if not ops:
        return []
    limit = max(op.date for op in ops) - timedelta(days=NEW_DAYS)
    if min(op.date for op in ops) >= limit:
        return []  # not enough history to call anything new
    firsts = [min(group, key=lambda op: op.date) for group in _debits_by_key(ops).values()]
    return [
        op
        for op in firsts
        if op.date >= limit and (op.kind == DEBIT or op.category == "Abonnements")
    ]


def _index(day: date) -> int:
    return day.year * 12 + day.month
