"""Streamlit dashboard. Run with `uv run streamlit run src/banking/app.py`."""

from contextlib import closing
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from banking import kpis, store
from banking.categorize import CategorizeError, categorize, merchant_text
from banking.store import INCOME, SAVINGS, UNFILED

ROOT = Path(__file__).parents[2]
DATA = ROOT / "data"
INBOX, ARCHIVE = DATA / "inbox", DATA / "archive"

DARK = st.context.theme.type == "dark"
# One hue for money out, one for money in or kept. Red is only for a budget that is exceeded.
SPENT, KEPT, OVER, INK, TRACK = (
    ("#6c8af5", "#0fa86d", "#ff6b70", "#f3f3f5", "#3a3a41")
    if DARK
    else ("#3e63dd", "#0f7f57", "#d23f45", "#17171a", "#dcdcd8")
)
EUROS = st.column_config.NumberColumn(format="euro")
DAY = st.column_config.DateColumn(format="DD/MM/YYYY")
AXIS = alt.Axis(
    labelExpr="replace(format(datum.value, ',.0f'), /,/g, '\u202f') + ' €'", tickCount=5
)
MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin"]
MONTHS += ["juil.", "août", "sept.", "oct.", "nov.", "déc."]
TABS = ["Vue d'ensemble", "Dépenses", "Budgets", "À classer & récurrents"]


def euros(cents: int) -> str:
    return f"{cents / 100:,.2f} €".replace(",", "\u202f").replace(".", ",")


def month_name(month: str) -> str:
    year, number = month.split("-")
    return f"{MONTHS[int(number) - 1]} {year}"


def ranked_bars(totals: list[tuple[str, int]], name: str, share: bool = False) -> alt.LayerChart:
    """Ranked horizontal bars, with the amount beside each bar instead of an axis."""
    whole = sum(cents for _, cents in totals)
    rows = [
        (label, cents / 100, euros(cents) + (f" · {cents / whole:.0%}" if share and whole else ""))
        for label, cents in totals
    ]
    frame = pd.DataFrame(rows, columns=[name, "Valeur", "Montant"])
    room = [min(frame["Valeur"].min(), 0), max(frame["Valeur"].max(), 1) * 1.45]
    base = alt.Chart(frame).encode(
        x=alt.X("Valeur", axis=None, scale=alt.Scale(domain=room, nice=False)),
        y=alt.Y(name, sort=None, title=None, axis=alt.Axis(labelLimit=200, domain=False)),
        tooltip=[name, "Montant"],
    )
    return alt.layer(
        base.mark_bar(color=SPENT, cornerRadiusEnd=4, size=14),
        base.mark_text(align="left", dx=6, color=INK).encode(text="Montant"),
    ).properties(height=alt.Step(28))


def monthly_bars(history: pd.DataFrame, colors: dict[str, str], month: str) -> alt.Chart:
    """The selected month stands out, and a partial month is outlined with dashes."""
    flows = history.melt(["Mois", "Partiel"], list(colors), "Flux", "Cents")
    flows["Valeur"] = flows["Cents"] / 100
    flows["Montant"] = flows["Cents"].map(euros)
    flows["Couverture"] = flows["Partiel"].map({True: "mois partiel", False: "mois complet"})
    flows["Opacité"] = [
        (1 if name == month else 0.4) * (0.7 if partial else 1)
        for name, partial in zip(flows["Mois"], flows["Partiel"], strict=True)
    ]
    flows["Nom"] = flows["Mois"].map(month_name)
    order = [month_name(name) for name in history["Mois"]]
    scale = alt.Scale(domain=list(colors), range=list(colors.values()))
    color = alt.Color(
        "Flux",
        title=None,
        scale=scale,
        legend=alt.Legend(orient="top") if len(colors) > 1 else None,
    )
    chart = (
        alt.Chart(flows)
        .mark_bar(cornerRadiusEnd=4, strokeWidth=1.5)
        .encode(
            x=alt.X(
                "Nom",
                sort=order,
                title=None,
                axis=alt.Axis(labelAngle=0, labelExpr="split(datum.label, ' ')"),
                scale=alt.Scale(paddingInner=0.35 if len(colors) > 1 else 0.65),
            ),
            y=alt.Y("Valeur", title=None, axis=AXIS),
            color=color,
            stroke=alt.Stroke("Flux", scale=scale, legend=None),
            strokeOpacity=alt.condition("datum.Partiel", alt.value(1), alt.value(0)),
            strokeDash=alt.condition("datum.Partiel", alt.value([4, 3]), alt.value([1, 0])),
            fillOpacity=alt.FillOpacity("Opacité", scale=None),
            tooltip=[alt.Tooltip("Nom", title="Mois"), "Flux", "Montant", "Couverture"],
        )
        .properties(height=260)
    )
    return (
        chart.encode(xOffset=alt.XOffset("Flux", sort=list(colors))) if len(colors) > 1 else chart
    )


def run_import(conn, categories) -> None:
    messages = []
    for name, result in store.import_inbox(conn, INBOX, ARCHIVE).items():
        if isinstance(result, int):
            messages.append(("success", f"{name} : {result} nouvelle(s) opération(s)"))
        else:
            messages.append(("error", f"{name} non importé : {result}"))
    if not messages:
        messages.append(("info", "Aucun export dans data/inbox/."))
    try:
        found = categorize(store.unknown_card_labels(conn), categories.spending)
        store.remember_keys(conn, found)
        if found:
            messages.append(("success", f"{len(found)} marchand(s) classé(s) par Claude"))
    except CategorizeError as error:
        messages.append(("warning", f"Marchands non classés. {error}"))
    st.session_state["messages"] = messages
    st.rerun()


def overview(month_ops, previous, history, month, categories, balances) -> None:
    def figures(ops):
        spent, fixed = kpis.spending(ops), kpis.fixed_spending(ops, categories)
        return [kpis.income(ops), spent, kpis.savings(ops), fixed, spent - fixed]

    rate = kpis.savings_rate(month_ops)
    names = [
        "Revenus",
        "Dépenses",
        "Épargne nette · " + ("taux —" if rate is None else f"{rate:.0%} des revenus"),
        "Fixe",
        "Variable",
    ]
    helps = [
        None,
        None,
        (
            "Versements vers les livrets et opérations classées « Épargne », moins retraits. "
            "Taux = épargne / revenus."
        ),
        "Catégories fixes et tous les prélèvements.",
        None,
    ]
    # Spending more is bad news, but the fixed and variable parts are only descriptive.
    colors = ["normal", "inverse", "normal", "off", "off"]
    before, against = [None] * 5, None
    if previous:
        ops, name, last = previous
        before = figures(ops)
        against = f"vs {month_name(name).split()[0]}"
        if last < kpis.days_in(name):
            against += f" (1-{last})"
    for column, name, amount, old, color, info in zip(
        st.columns(5), names, figures(month_ops), before, colors, helps, strict=True
    ):
        # Streamlit reads the direction of the change from an ASCII minus sign.
        column.metric(
            name,
            euros(amount),
            None if old is None else euros(amount - old),
            delta_color="off" if amount == old else color,
            delta_arrow="off" if amount == old else "auto",
            delta_description=against,
            help=info,
            border=True,
            height="stretch",
        )

    if len(history) < 2:
        st.caption("Les tendances apparaîtront à partir de deux mois importés.")
    else:
        left, right = st.columns(2, border=True)
        left.markdown("**Revenus et dépenses**")
        flows = {"Revenus": KEPT, "Dépenses": SPENT}
        left.altair_chart(
            monthly_bars(history, flows, month), alt="Revenus et dépenses de chaque mois"
        )
        right.markdown("**Épargne nette**")
        right.altair_chart(
            monthly_bars(history, {"Épargne": KEPT}, month), alt="Épargne nette de chaque mois"
        )
        with st.expander("Voir les chiffres"):
            table = history.drop(columns="Partiel")
            table["Mois"] = table["Mois"].map(month_name)
            columns = ["Revenus", "Dépenses", "Épargne"]
            table[columns] /= 100
            st.dataframe(table, hide_index=True, column_config=dict.fromkeys(columns, EUROS))

    st.markdown("**Derniers soldes**")
    for column, (account, (amount, day)) in zip(
        st.columns(max(len(balances), 1)), balances.items(), strict=False
    ):
        column.metric(f"{account} · {day:%d/%m/%Y}", euros(amount), border=True)


def spending(ops, month_ops, history, month, categories) -> None:
    left, right = st.columns(2, border=True)
    left.markdown("**Par catégorie**")
    if totals := sorted(kpis.by_category(month_ops).items(), key=lambda item: -item[1]):
        left.altair_chart(
            ranked_bars(totals, "Catégorie", share=True), alt="Dépenses du mois par catégorie"
        )
    else:
        left.caption("Aucune dépense ce mois-ci.")
    right.markdown("**Top marchands (carte)**")
    if merchants := kpis.top_merchants(month_ops):
        right.altair_chart(ranked_bars(merchants, "Marchand"), alt="Dépenses du mois par marchand")
    else:
        right.caption("Aucun paiement par carte ce mois-ci.")

    if len(history) > 1:
        with st.container(border=True):
            chosen = st.selectbox("Évolution d'une catégorie", categories.spending)
            trend = history[["Mois", "Partiel"]].copy()
            trend[chosen] = [
                kpis.by_category(kpis.in_month(ops, name)).get(chosen, 0) for name in trend["Mois"]
            ]
            st.altair_chart(
                monthly_bars(trend, {chosen: SPENT}, month), alt=f"{chosen} : dépenses par mois"
            )

    st.markdown("**Opérations**")
    table = pd.DataFrame(
        [
            (op.date, op.label.split("\n")[0], op.amount / 100, op.account,
             "Virement interne" if op.internal else op.category)
            for op in month_ops
        ],
        columns=["Date", "Libellé", "Montant", "Compte", "Catégorie"],
    )  # fmt: skip
    st.dataframe(table, hide_index=True, column_config={"Date": DAY, "Montant": EUROS})


def budget_bars(rows: list[tuple]) -> alt.LayerChart:
    """Bullet graph: pale bar for the limit, thin bar for the spending, tick for the projection."""
    frame = pd.DataFrame(rows, columns=["Catégorie", "Plafond", "Réel", "Projection", "État"])
    for column in ("Plafond", "Réel", "Projection"):
        frame[f"{column} €"] = [
            "—" if pd.isna(value) else euros(round(value * 100)) for value in frame[column]
        ]
    base = alt.Chart(frame).encode(
        y=alt.Y("Catégorie", sort=None, title=None, axis=alt.Axis(labelLimit=200)),
        tooltip=["Catégorie", "Plafond €", "Réel €", "Projection €", "État"],
    )
    over = alt.condition("datum['Réel'] > datum['Plafond']", alt.value(OVER), alt.value(SPENT))
    return alt.layer(
        base.mark_bar(color=TRACK, size=20, cornerRadiusEnd=4).encode(
            x=alt.X("Plafond", title=None, axis=AXIS)
        ),
        base.mark_bar(size=8, cornerRadiusEnd=4).encode(x="Réel", color=over),
        base.mark_tick(color=INK, size=20, thickness=2).encode(x="Projection"),
    ).properties(height=alt.Step(34))


def budgets(conn, month_ops, month, covered, categories) -> None:
    saved, spent = store.load_budgets(conn), kpis.by_category(month_ops)
    complete = len(covered) == kpis.days_in(month)
    rows = []
    for category in categories.variable:
        limit, real = saved.get(category), spent.get(category, 0)
        ahead = real if complete else kpis.projection(real, covered, month)
        # Text beside the numbers, so the state never depends on a color.
        state = "Sans plafond"
        if limit is not None:
            state = "Dans le budget"
            if real > limit:
                state = "⚠ Dépassé"
            elif ahead is not None and ahead > limit:
                state = "Dépassement prévu"
        rows.append((category, limit and limit / 100, real / 100, ahead and ahead / 100, state))
    frame = pd.DataFrame(rows, columns=["Catégorie", "Plafond", "Réel", "Projection", "État"])
    frame["Plafond"] = frame["Plafond"].astype(float)
    frame["Projection"] = frame["Projection"].astype(float)
    if limited := [row for row in rows if row[1] is not None]:
        with st.container(border=True):
            st.markdown("**Réel et plafond**")
            st.altair_chart(budget_bars(limited), alt="Dépenses du mois par rapport aux plafonds")
            st.caption("Fond clair : plafond · barre : réel · trait : projection")
    st.caption(
        "Plafonds mensuels des catégories variables. La projection prolonge le rythme des jours "
        "couverts par l'export ; elle apparaît à partir du 7."
    )
    with st.form("budgets"):
        edited = st.data_editor(
            frame,
            hide_index=True,
            disabled=["Catégorie", "Réel", "Projection", "État"],
            column_config={
                "Plafond": st.column_config.NumberColumn(format="euro", min_value=0),
                "Réel": EUROS,
                "Projection": EUROS,
            },
        )
        if st.form_submit_button("Enregistrer les plafonds"):
            limits = edited.dropna(subset=["Plafond"])
            pairs = zip(limits["Catégorie"], limits["Plafond"], strict=True)
            store.save_budgets(conn, {name: round(limit * 100) for name, limit in pairs})
            st.rerun()


def filing(conn, ops, categories) -> None:
    everything = st.toggle("Afficher aussi les opérations déjà classées")
    shown = [op for op in ops if not op.internal] if everything else kpis.unfiled(ops)
    if not shown:
        st.success("Tout est classé.")
        return
    st.caption(
        "« Toutes » applique la catégorie à toutes les opérations du même marchand ou créancier, "
        "passées et futures. Un Wero se classe toujours seul. Pour un remboursement, choisis la "
        "catégorie à réduire. « Épargne » sert aux versements vers une autre banque ou une "
        "assurance vie : ils ne comptent pas en dépenses."
    )
    frame = pd.DataFrame(
        [
            (op.date, op.label.split("\n")[0], op.amount / 100,
             None if op.category == UNFILED else op.category, op.key is not None)
            for op in shown
        ],
        columns=["Date", "Libellé", "Montant", "Catégorie", "Toutes"],
    )  # fmt: skip
    with st.form("filing"):
        edited = st.data_editor(
            frame,
            hide_index=True,
            disabled=["Date", "Libellé", "Montant"],
            column_config={
                "Date": DAY,
                "Montant": EUROS,
                "Catégorie": st.column_config.SelectboxColumn(
                    options=[*categories.spending, INCOME, SAVINGS]
                ),
            },
        )
        if st.form_submit_button("Enregistrer"):
            for op, category, whole_key in zip(
                shown, edited["Catégorie"], edited["Toutes"], strict=True
            ):
                if pd.notna(category) and category != op.category:
                    store.file_operation(conn, op, category, bool(whole_key))
            st.rerun()


def subscriptions(ops, months) -> None:
    st.subheader("Paiements récurrents")
    found = kpis.recurring(ops)
    if found:
        table = pd.DataFrame(
            [(r.key, r.category, r.monthly / 100, r.yearly / 100, r.since) for r in found],
            columns=["Marchand", "Catégorie", "Par mois", "Par an", "Depuis"],
        )
        st.metric("Coût annuel", euros(sum(r.yearly for r in found)))
        columns = {"Par mois": EUROS, "Par an": EUROS, "Depuis": DAY}
        st.dataframe(table, hide_index=True, column_config=columns)
    elif len(months) < 3:
        st.caption("La détection demande au moins trois mois importés.")
    else:
        st.caption("Aucun paiement récurrent détecté.")
    if new := kpis.new_subscriptions(ops):
        st.subheader("Nouveaux depuis 60 jours")
        rows = [(op.key, op.date, -op.amount / 100) for op in new]
        table = pd.DataFrame(rows, columns=["Marchand", "Premier paiement", "Montant"])
        st.dataframe(
            table, hide_index=True, column_config={"Montant": EUROS, "Premier paiement": DAY}
        )


def main() -> None:
    st.set_page_config(page_title="Mes dépenses", layout="wide")
    for folder in (INBOX, ARCHIVE):
        folder.mkdir(parents=True, exist_ok=True)
    DATA.chmod(0o700)
    categories = store.load_categories(ROOT / "categories.toml")
    with closing(store.connect(DATA / "banking.sqlite")) as conn:
        page(conn, categories)


def page(conn, categories) -> None:
    ops = store.load_operations(conn, categories)
    months = sorted({kpis.month_of(op.date) for op in ops})

    st.title("Mes dépenses")
    left, right = st.columns([3, 1], vertical_alignment="bottom")
    month = left.selectbox("Mois", months[::-1], format_func=month_name) if months else None
    if right.button("Importer", type="primary", width="stretch"):
        run_import(conn, categories)
    for level, text in st.session_state.pop("messages", []):
        getattr(st, level)(text)
    if waiting := store.unknown_card_labels(conn):
        with st.expander(f"{len(waiting)} marchand(s) à envoyer à Claude au prochain import"):
            st.caption("Seuls ces noms sont envoyés, avec la liste des catégories.")
            st.code("\n".join(merchant_text(label) for label in waiting.values()), language=None)
    if month is None:
        st.info("Dépose un export Crédit Agricole (.xlsx) dans data/inbox/ puis clique Importer.")
        return

    month_ops = kpis.in_month(ops, month)
    periods = store.load_periods(conn)
    covered = kpis.covered_days(periods, month)
    status(month_ops, covered, month)

    history = pd.DataFrame(
        [
            (
                name,
                len(kpis.covered_days(periods, name)) < kpis.days_in(name),
                kpis.income(found),
                kpis.spending(found),
                kpis.savings(found),
            )
            for name in months[-12:]
            for found in [kpis.in_month(ops, name)]
        ],
        columns=["Mois", "Partiel", "Revenus", "Dépenses", "Épargne"],
    )
    tabs = st.tabs(TABS, key="tab", on_change="rerun")
    with tabs[0]:
        previous = kpis.previous_ops(ops, periods, month)
        overview(month_ops, previous, history, month, categories, store.latest_balances(conn))
    with tabs[1]:
        spending(ops, month_ops, history, month, categories)
    with tabs[2]:
        budgets(conn, month_ops, month, covered, categories)
    with tabs[3]:
        filing(conn, ops, categories)
        subscriptions(ops, months)


def show_filing() -> None:
    st.session_state["tab"] = TABS[3]


def status(month_ops, covered, month) -> None:
    """One quiet line for what makes the figures incomplete, with its action beside it."""
    partial, pending = len(covered) < kpis.days_in(month), kpis.unfiled(month_ops)
    if not partial and not pending:
        return
    with st.container(horizontal=True, vertical_alignment="center"):
        if pending:
            debits = -sum(op.amount for op in pending if op.amount < 0)
            credits = sum(op.amount for op in pending if op.amount > 0)
            st.button(
                f"{len(pending)} à classer",
                icon=":material/label:",
                on_click=show_filing,
                help=f"{euros(debits)} de débits, comptés en dépenses, et {euros(credits)} de "
                "crédits, pas encore comptés.",
            )
        if partial:
            st.badge(
                f"Mois partiel · {len(covered)} jours sur {kpis.days_in(month)}",
                icon=":material/schedule:",
                color="gray",
            )


main()
