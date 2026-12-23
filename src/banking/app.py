"""Streamlit dashboard. Run with `uv run streamlit run src/banking/app.py`."""

from contextlib import closing
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from banking import kpis, store
from banking.categorize import CategorizeError, categorize, merchant_text
from banking.parse import CARD
from banking.store import INCOME, SAVINGS, UNFILED

ROOT = Path(__file__).parents[2]
DATA = ROOT / "data"
INBOX, ARCHIVE = DATA / "inbox", DATA / "archive"

DARK = st.context.theme.type == "dark"
INK, PANEL, SOFT, OTHER = (
    ("#f8fafc", "#192134", "#2b364f", "#7c8aa0")
    if DARK
    else ("#0f172a", "#ffffff", "#e3e8f0", "#94a3b8")
)
IN, OUT, BAD = ("#00a888", "#e76624", "#ef4444") if DARK else ("#00b894", "#f47230", "#dc2626")
FAMILIES = (
    ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#9887ef"]
    if DARK
    else ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#6a4ce2"]
)
# Streamlit has no setting for the page padding or the fill of a card.
STYLE = f"""<style>
[data-testid="stMainBlockContainer"] {{ padding-top: 4rem; padding-bottom: 2rem; }}
[data-testid="stMetric"], [class*="st-key-card-"] {{ background: {PANEL}; }}
</style>"""
EUROS = st.column_config.NumberColumn(format="euro")
DAY = st.column_config.DateColumn(format="DD/MM/YYYY")
AXIS = alt.Axis(
    labelExpr="replace(format(datum.value, ',.0f'), /,/g, '\u202f') + ' €'",
    tickCount=5,
    gridColor=SOFT,
    domain=False,
)
MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin"]
MONTHS += ["juil.", "août", "sept.", "oct.", "nov.", "déc."]
TABS = ["Vue d'ensemble", "Dépenses", "Budgets", "À classer & récurrents"]
EVERYTHING = "Toutes les catégories"
OVER, SOON = "⚠ Dépassé", "Dépassement prévu"


def euros(cents: int, digits: int = 2) -> str:
    return f"{cents / 100:,.{digits}f} €".replace(",", "\u202f").replace(".", ",")


def month_name(month: str) -> str:
    year, number = month.split("-")
    return f"{MONTHS[int(number) - 1]} {year}"


def card(name: str, title: str, parent=st):
    box = parent.container(border=True, key=f"card-{name}", height="stretch")
    box.markdown(f"**{title}**")
    return box


def family_colors(categories) -> dict[str, str]:
    return {**dict(zip(categories.families, FAMILIES, strict=False)), "Autre": OTHER}


def finish(chart: alt.LayerChart, height) -> alt.LayerChart:
    return chart.properties(height=height, background="transparent")


def ranked_bars(rows: list[tuple], name: str, colors: dict[str, str]) -> alt.LayerChart:
    """Bars with the amount beside them. A row is (label, cents, family, text, limit or None)."""
    frame = pd.DataFrame(rows, columns=[name, "Cents", "Famille", "Texte", "Limite"])
    frame["Valeur"], frame["Plafond"] = frame["Cents"] / 100, frame["Limite"].astype(float) / 100
    frame["Montant"] = frame["Cents"].map(euros)
    frame["Budget"] = [
        "sans plafond" if pd.isna(cents) else euros(int(cents)) for cents in frame["Limite"]
    ]
    # The text starts after the bar or the limit mark, whichever is longer.
    frame["Bout"] = frame[["Valeur", "Plafond"]].max(axis=1).clip(lower=0)
    room = [min(frame["Valeur"].min(), 0), max(frame["Bout"].max(), 1) * 1.35]
    limited = frame["Limite"].notna().any()
    base = alt.Chart(frame).encode(
        y=alt.Y(
            name,
            sort=None,
            title=None,
            axis=alt.Axis(labelLimit=170, labelColor=INK, domain=False, ticks=False),
        ),
        tooltip=[name, "Montant", *(["Budget"] if limited else [])],
    )
    scale = alt.Scale(domain=room, nice=False)
    layers = [
        base.mark_bar(cornerRadiusEnd=3, size=13).encode(
            x=alt.X("Valeur", axis=None, scale=scale),
            color=alt.Color(
                "Famille",
                legend=None,
                scale=alt.Scale(domain=list(colors), range=list(colors.values())),
            ),
        ),
        base.mark_text(align="left", dx=7, color=INK).encode(
            x=alt.X("Bout", scale=scale), text="Texte"
        ),
    ]
    if limited:
        mark = base.mark_tick(color=INK, size=19, thickness=2)
        layers.append(mark.encode(x=alt.X("Plafond", scale=scale)))
    return finish(alt.layer(*layers), alt.Step(22))


def month_axis(history: pd.DataFrame) -> tuple[dict[str, str], alt.X]:
    """Short month labels. The second line gives the year, or says that the month is partial."""
    labels = {}
    for index, (name, partial) in enumerate(zip(history["Mois"], history["Partiel"], strict=True)):
        short, year = month_name(name).split()
        second = "partiel" if partial else year if index == 0 or name.endswith("-01") else ""
        labels[name] = f"{short}|{second}"
    axis = alt.Axis(labelAngle=0, labelExpr="split(datum.label, '|')", labelColor=INK, ticks=False)
    scale = alt.Scale(paddingInner=0.3, paddingOuter=0.15)
    return labels, alt.X("Nom", sort=list(labels.values()), title=None, axis=axis, scale=scale)


def month_band(labels: dict[str, str], x: alt.X, month: str) -> alt.Chart:
    """A band behind the selected month: every bar keeps its full color."""
    return (
        alt.Chart(pd.DataFrame({"Nom": [labels[name] for name in labels if name == month]}))
        .mark_rect(color=SOFT, cornerRadius=4)
        .encode(x=x)
    )


def monthly_bars(flows: pd.DataFrame, history, colors, month, stacked=False, limit=None):
    """Bars per month for flows of (Mois, Flux, Cents), side by side or stacked."""
    labels, x = month_axis(history)
    flows = flows.assign(
        Nom=flows["Mois"].map(labels),
        Période=flows["Mois"].map(month_name),
        Valeur=flows["Cents"] / 100,
        Montant=flows["Cents"].map(euros),
        Ordre=flows["Flux"].map({name: rank for rank, name in enumerate(colors)}),
    )
    legend = alt.Legend(orient="top", labelColor=INK, columns=4) if len(colors) > 1 else None
    bars = (
        alt.Chart(flows)
        .mark_bar(cornerRadiusEnd=0 if stacked else 3)
        .encode(
            x=x,
            y=alt.Y("Valeur", title=None, axis=AXIS),
            color=alt.Color(
                "Flux",
                title=None,
                legend=legend,
                scale=alt.Scale(domain=list(colors), range=list(colors.values())),
            ),
            tooltip=["Période", "Flux", "Montant"],
        )
    )
    if stacked:
        # A thin gap in the card color keeps neighbouring segments apart.
        bars = bars.mark_bar(stroke=PANEL, strokeWidth=1).encode(order="Ordre")
    elif len(colors) > 1:
        bars = bars.encode(xOffset=alt.XOffset("Flux", sort=list(colors)))
    layers = [month_band(labels, x, month), bars]
    if limit is not None:
        line = alt.Chart(pd.DataFrame({"Valeur": [limit / 100], "Budget": [euros(limit)]}))
        layers.append(
            line.mark_rule(color=INK, strokeWidth=2, strokeDash=[5, 4]).encode(
                y="Valeur", tooltip="Budget"
            )
        )
    return finish(alt.layer(*layers), 270)


def savings_chart(history: pd.DataFrame, month: str) -> alt.LayerChart:
    """Savings of each month, red below zero, and the running total since January."""
    labels, x = month_axis(history)
    frame = history.assign(
        Nom=history["Mois"].map(labels),
        Période=history["Mois"].map(month_name),
        Année=history["Mois"].str[:4],
        Valeur=history["Épargne"] / 100,
        Total=history["Cumul"] / 100,
        Montant=history["Épargne"].map(euros),
        Cumulé=history["Cumul"].map(euros),
        Texte=history["Cumul"].map(lambda cents: euros(cents, 0)),
    )
    tooltip = ["Période", "Montant", alt.Tooltip("Cumulé", title="Cumul depuis janvier")]
    base = alt.Chart(frame).encode(x=x, tooltip=tooltip)
    y = alt.Y("Valeur", title=None, axis=AXIS)
    sign = alt.condition("datum.Valeur < 0", alt.value(BAD), alt.value(IN))
    total = alt.Y("Total")
    return finish(
        alt.layer(
            month_band(labels, x, month),
            base.mark_bar(cornerRadiusEnd=3).encode(y=y, color=sign),
            base.mark_line(color=INK, strokeWidth=2).encode(y=total, detail="Année"),
            base.mark_point(color=INK, fill=INK, size=28, opacity=1).encode(y=total),
            alt.Chart(frame.tail(1))
            .mark_text(color=INK, dy=-13, fontWeight="bold")
            .encode(x=x, y=total, text="Texte"),
        ),
        270,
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
        "Épargne nette" + ("" if rate is None else f" · {rate:.0%} des revenus"),
        "Fixe",
        "Variable",
    ]
    helps = [
        None,
        None,
        (
            "Versements vers les livrets et opérations classées « Épargne », moins retraits. "
            "Le taux demande un revenu dans le mois."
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
        left, right = st.columns(2)
        flows = history.melt(["Mois"], ["Revenus", "Dépenses"], "Flux", "Cents")
        card("flows", "Revenus et dépenses", left).altair_chart(
            monthly_bars(flows, history, {"Revenus": IN, "Dépenses": OUT}, month),
            alt="Revenus et dépenses de chaque mois",
        )
        card(
            "savings", "Épargne nette par mois · courbe : cumul depuis janvier", right
        ).altair_chart(
            savings_chart(history, month), alt="Épargne nette de chaque mois et cumul de l'année"
        )

    for column, (account, (amount, day)) in zip(
        st.columns(max(len(balances), 1)), balances.items(), strict=False
    ):
        column.metric(f"{account} · solde au {day:%d/%m/%Y}", euros(amount), border=True)

    with st.expander("Voir les chiffres"):
        table = history.drop(columns="Partiel").iloc[::-1]
        # Real dates, so that sorting the column follows the calendar.
        table["Mois"] = pd.to_datetime(table["Mois"] + "-01")
        amounts = ["Revenus", "Dépenses", "Épargne", "Cumul"]
        table[amounts] /= 100
        month_column = st.column_config.DateColumn(format="MM/YYYY")
        cumul = st.column_config.NumberColumn("Épargne depuis janvier", format="euro")
        columns = {"Mois": month_column, **dict.fromkeys(amounts, EUROS), "Cumul": cumul}
        st.dataframe(table, hide_index=True, column_config=columns, height="content")


def spending(ops, month_ops, history, month, saved, categories) -> None:
    colors = family_colors(categories)
    chosen = st.selectbox(
        "Catégorie",
        [EVERYTHING, *categories.spending, UNFILED],
        help="Filtre l'évolution, les marchands et les opérations.",
    )
    every = chosen == EVERYTHING
    shown = month_ops if every else [op for op in month_ops if op.category == chosen]

    left, right = st.columns(2)
    box = card("categories", "Par catégorie · trait : plafond", left)
    totals = sorted(kpis.by_category(month_ops).items(), key=lambda item: -item[1])
    whole = sum(cents for _, cents in totals)
    if totals:
        rows = []
        for name, cents in totals:
            limit = saved.get(name) if name in categories.variable else None
            text = euros(cents, 0) + (f" · {cents / whole:.0%}" if whole > 0 else "")
            if limit is not None and cents > limit:
                text += f" · {OVER.lower()}"
            rows.append((name, cents, categories.family(name), text, limit))
        box.altair_chart(
            ranked_bars(rows, "Catégorie", colors), alt="Dépenses du mois par catégorie"
        )
    else:
        box.caption("Aucune dépense ce mois-ci.")

    box = card("trend", "Évolution" if every else f"Évolution · {chosen}", right)
    if len(history) < 2:
        box.caption("L'évolution apparaîtra à partir de deux mois importés.")
    else:
        flows = []
        for name in history["Mois"]:
            by_flow = dict.fromkeys(colors, 0) if every else {chosen: 0}
            for category, cents in kpis.by_category(kpis.in_month(ops, name)).items():
                if every:
                    by_flow[categories.family(category)] += cents
                elif category == chosen:
                    by_flow[chosen] = cents
            flows += [(name, flow, cents) for flow, cents in by_flow.items()]
        frame = pd.DataFrame(flows, columns=["Mois", "Flux", "Cents"])
        hues = colors if every else {chosen: colors[categories.family(chosen)]}
        limit = saved.get(chosen) if chosen in categories.variable else None
        box.altair_chart(
            monthly_bars(frame, history, hues, month, stacked=every, limit=limit),
            alt="Dépenses de chaque mois",
        )

    left, right = st.columns([2, 3])
    box = card("merchants", "Top marchands (carte)", left)
    if merchants := kpis.top_merchants(shown):
        family = {op.key: categories.family(op.category) for op in shown if op.key}
        rows = [(key, cents, family[key], euros(cents), None) for key, cents in merchants]
        box.altair_chart(ranked_bars(rows, "Marchand", colors), alt="Dépenses du mois par marchand")
    else:
        box.caption("Aucun paiement par carte.")
    table = pd.DataFrame(
        [
            (op.date, short_label(op), op.amount / 100,
             "Virement interne" if op.internal else op.category, op.account)
            for op in shown
        ],
        columns=["Date", "Libellé", "Montant", "Catégorie", "Compte"],
    )  # fmt: skip
    card("operations", f"Opérations · {len(shown)}", right).dataframe(
        table,
        hide_index=True,
        height="content" if len(shown) < 8 else 280,
        column_config={"Date": DAY, "Montant": EUROS},
    )


def short_label(op) -> str:
    """The merchant is enough for a card payment: the rest of the label is the same everywhere."""
    return op.key if op.kind == CARD and op.key else op.label.split("\n")[0]


def budget_rows(month_ops, month, covered, saved, categories) -> list[tuple]:
    """(category, limit, spent, projection, state) in cents for each variable category."""
    spent = kpis.by_category(month_ops)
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
                state = OVER
            elif ahead is not None and ahead > limit:
                state = SOON
        rows.append((category, limit, real, ahead, state))
    return rows


def budget_bars(rows: list[tuple]) -> alt.LayerChart:
    """Bullet graph: pale bar for the limit, thin bar for the spending, tick for the projection."""
    frame = pd.DataFrame(rows, columns=["Catégorie", "Plafond", "Réel", "Projection", "État"])
    for column in ("Plafond", "Réel", "Projection"):
        frame[f"{column} €"] = [
            "—" if pd.isna(cents) else euros(int(cents)) for cents in frame[column]
        ]
        frame[column] = frame[column].astype(float) / 100
    base = alt.Chart(frame).encode(
        y=alt.Y(
            "Catégorie",
            sort=None,
            title=None,
            axis=alt.Axis(labelLimit=200, labelColor=INK, domain=False, ticks=False),
        ),
        tooltip=["Catégorie", "Plafond €", "Réel €", "Projection €", "État"],
    )
    over = alt.condition("datum['Réel'] > datum['Plafond']", alt.value(BAD), alt.value(IN))
    return finish(
        alt.layer(
            base.mark_bar(color=SOFT, size=18, cornerRadiusEnd=3).encode(
                x=alt.X("Plafond", title=None, axis=AXIS)
            ),
            base.mark_bar(size=8, cornerRadiusEnd=3).encode(x="Réel", color=over),
            base.mark_tick(color=INK, size=18, thickness=2).encode(x="Projection"),
        ),
        alt.Step(28),
    )


def budgets(conn, rows) -> None:
    if limited := [row for row in rows if row[1] is not None]:
        card("budgets", "Fond clair : plafond · barre : réel · trait : projection").altair_chart(
            budget_bars(limited), alt="Dépenses du mois par rapport aux plafonds"
        )
    frame = pd.DataFrame(rows, columns=["Catégorie", "Plafond", "Réel", "Projection", "État"])
    amounts = ["Plafond", "Réel", "Projection"]
    frame[amounts] = frame[amounts].astype(float) / 100
    st.caption(
        "Plafonds mensuels des catégories variables. La projection prolonge le rythme des jours "
        "couverts par l'export ; elle apparaît à partir du 7."
    )
    with st.form("budgets"):
        edited = st.data_editor(
            frame,
            hide_index=True,
            height="content",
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
    left, right = st.columns([2, 1], vertical_alignment="center")
    if left.toggle("Afficher aussi les opérations déjà classées"):
        choices = [EVERYTHING, *categories.spending, INCOME, SAVINGS, UNFILED]
        chosen = right.selectbox("Catégorie affichée", choices, label_visibility="collapsed")
        shown = [op for op in ops if not op.internal and chosen in (EVERYTHING, op.category)]
        if not shown:
            st.caption("Aucune opération dans cette catégorie.")
            return
    else:
        shown = kpis.unfiled(ops)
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


def subscriptions(ops, months, categories) -> None:
    found = kpis.recurring(ops, categories)
    box = card("recurring", f"Paiements récurrents · {len(found)}")
    if found:
        left, right = box.columns(2)
        left.metric("Par mois", euros(sum(r.monthly for r in found)))
        right.metric("Par an", euros(sum(r.yearly for r in found)))
        table = pd.DataFrame(
            [(r.key, r.category, r.monthly / 100, r.yearly / 100, r.since) for r in found],
            columns=["Marchand", "Catégorie", "Par mois", "Par an", "Depuis"],
        )
        columns = {"Par mois": EUROS, "Par an": EUROS, "Depuis": DAY}
        box.dataframe(table, hide_index=True, column_config=columns, height="content")
        box.caption(
            "Prélèvements, abonnements et paiements mensuels stables encore actifs. "
            "Par mois : médiane des trois derniers mois payés. « Depuis » part du premier import."
        )
    elif len(months) < 3:
        box.caption("La détection demande au moins trois mois importés.")
    else:
        box.caption("Aucun paiement récurrent détecté.")
    if new := kpis.new_subscriptions(ops):
        rows = [(op.key, op.date, -op.amount / 100) for op in new]
        table = pd.DataFrame(rows, columns=["Marchand", "Premier paiement", "Montant"])
        columns = {"Montant": EUROS, "Premier paiement": DAY}
        card("new", "Nouveaux depuis 60 jours").dataframe(
            table, hide_index=True, column_config=columns, height="content"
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

    st.html(STYLE)
    title, middle, right = st.columns([5, 2, 1], vertical_alignment="center")
    title.markdown("## Mes dépenses")
    month = None
    if months:
        month = middle.selectbox(
            "Mois", months[::-1], format_func=month_name, label_visibility="collapsed"
        )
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
    saved = store.load_budgets(conn)
    limits = budget_rows(month_ops, month, covered, saved, categories)
    status(month_ops, covered, month, limits)

    history = pd.DataFrame(
        [
            (
                name,
                len(kpis.covered_days(periods, name)) < kpis.days_in(name),
                kpis.income(found),
                kpis.spending(found),
                kpis.savings(found),
                kpis.savings_since_january(ops, name),
            )
            for name in months[-12:]
            for found in [kpis.in_month(ops, name)]
        ],
        columns=["Mois", "Partiel", "Revenus", "Dépenses", "Épargne", "Cumul"],
    )
    tabs = st.tabs(TABS, key="tab", on_change="rerun")
    with tabs[0]:
        previous = kpis.previous_ops(ops, periods, month)
        overview(month_ops, previous, history, month, categories, store.latest_balances(conn))
    with tabs[1]:
        spending(ops, month_ops, history, month, saved, categories)
    with tabs[2]:
        budgets(conn, limits)
    with tabs[3]:
        filing(conn, ops, categories)
        subscriptions(ops, months, categories)


def show_tab(name: str) -> None:
    st.session_state["tab"] = name


def status(month_ops, covered, month, limits) -> None:
    """One line for what needs attention, with its action beside it."""
    partial, pending = len(covered) < kpis.days_in(month), kpis.unfiled(month_ops)
    late = {state: [row[0] for row in limits if row[4] == state] for state in (OVER, SOON)}
    if not partial and not pending and not any(late.values()):
        return
    with st.container(horizontal=True, vertical_alignment="center"):
        if pending:
            debits = -sum(op.amount for op in pending if op.amount < 0)
            credits = sum(op.amount for op in pending if op.amount > 0)
            st.button(
                f"{len(pending)} à classer",
                icon=":material/label:",
                on_click=show_tab,
                args=(TABS[3],),
                help=f"{euros(debits)} de débits, comptés en dépenses, et {euros(credits)} de "
                "crédits, pas encore comptés.",
            )
        for state, icon in ((OVER, "error"), (SOON, "trending_up")):
            if names := late[state]:
                st.button(
                    f"{state.removeprefix('⚠ ')} : {', '.join(names)}",
                    key=f"late-{icon}",
                    icon=f":material/{icon}:",
                    on_click=show_tab,
                    args=(TABS[2],),
                )
        if partial:
            st.badge(
                f"Mois partiel · {len(covered)} jours sur {kpis.days_in(month)}",
                icon=":material/schedule:",
                color="gray",
            )


main()
