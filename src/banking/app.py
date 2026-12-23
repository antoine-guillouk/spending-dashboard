"""Streamlit dashboard. Run with `uv run streamlit run src/banking/app.py`."""

from contextlib import closing
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from banking import kpis, store
from banking.categorize import CategorizeError, categorize, merchant_text
from banking.store import INCOME, UNFILED

ROOT = Path(__file__).parents[2]
DATA = ROOT / "data"
INBOX, ARCHIVE = DATA / "inbox", DATA / "archive"

DARK = st.context.theme.type == "dark"
BLUE, ORANGE = ("#338ced", "#e76624") if DARK else ("#257de0", "#f47230")
EUROS = st.column_config.NumberColumn(format="%.2f €")


def euros(cents: int) -> str:
    return f"{cents / 100:,.2f} €".replace(",", "\u202f").replace(".", ",")


def bars(frame: pd.DataFrame, value: str, label: str) -> alt.Chart:
    """Ranked horizontal bars, one color: length already carries the amount."""
    return (
        alt.Chart(frame)
        .mark_bar(color=BLUE, cornerRadiusEnd=4, size=16)
        .encode(
            x=alt.X(value, title="€"),
            y=alt.Y(label, sort="-x", title=None, axis=alt.Axis(labelLimit=220)),
            tooltip=[label, alt.Tooltip(value, format=",.2f")],
        )
        .properties(height=alt.Step(28))
    )


def monthly_bars(frame: pd.DataFrame, value: str) -> alt.Chart:
    return (
        alt.Chart(frame)
        .mark_bar(color=BLUE, cornerRadiusEnd=4, size=20)
        .encode(
            x=alt.X("Mois:O", title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y(value, title="€"),
            tooltip=["Mois", alt.Tooltip(value, format=",.2f")],
        )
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


def overview(month_ops, history, categories, balances) -> None:
    spent, earned = kpis.spending(month_ops), kpis.income(month_ops)
    fixed, rate = kpis.fixed_spending(month_ops, categories), kpis.savings_rate(month_ops)
    tiles = st.columns(5)
    tiles[0].metric("Revenus", euros(earned))
    tiles[1].metric("Dépenses", euros(spent))
    tiles[2].metric(
        "Épargne nette",
        euros(kpis.savings(month_ops)),
        help="Versements vers les livrets moins retraits. Taux = épargne / revenus.",
    )
    tiles[2].caption("Taux : " + ("—" if rate is None else f"{rate:.0%} des revenus"))
    tiles[3].metric("Fixe", euros(fixed), help="Catégories fixes et tous les prélèvements.")
    tiles[4].metric("Variable", euros(spent - fixed))

    if len(history) < 2:
        st.caption("Les tendances apparaîtront à partir de deux mois importés.")
    else:
        flows = history.melt("Mois", ["Revenus", "Dépenses"], "Flux", "Montant")
        left, right = st.columns(2)
        left.subheader("Revenus et dépenses")
        left.altair_chart(
            alt.Chart(flows)
            .mark_bar(cornerRadiusEnd=4)
            .encode(
                x=alt.X("Mois:O", title=None, axis=alt.Axis(labelAngle=0)),
                xOffset=alt.XOffset("Flux", sort=["Revenus", "Dépenses"]),
                y=alt.Y("Montant", title="€"),
                color=alt.Color(
                    "Flux",
                    title=None,
                    scale=alt.Scale(domain=["Revenus", "Dépenses"], range=[BLUE, ORANGE]),
                    legend=alt.Legend(orient="top"),
                ),
                tooltip=["Mois", "Flux", alt.Tooltip("Montant", format=",.2f")],
            )
        )
        right.subheader("Épargne nette")
        right.altair_chart(monthly_bars(history, "Épargne"))
        with st.expander("Voir les chiffres"):
            columns = dict.fromkeys(["Revenus", "Dépenses", "Épargne"], EUROS)
            st.dataframe(history, hide_index=True, column_config=columns)

    st.subheader("Derniers soldes")
    for column, (account, (amount, day)) in zip(
        st.columns(max(len(balances), 1)), balances.items(), strict=False
    ):
        column.metric(account, euros(amount))
        column.caption(f"au {day:%d/%m/%Y}")


def spending(ops, month_ops, months, categories) -> None:
    left, right = st.columns(2)
    totals = pd.DataFrame(kpis.by_category(month_ops).items(), columns=["Catégorie", "Montant"])
    totals["Montant"] /= 100
    left.subheader("Par catégorie")
    merchants = pd.DataFrame(kpis.top_merchants(month_ops), columns=["Marchand", "Montant"])
    merchants["Montant"] /= 100
    right.subheader("Top marchands (carte)")
    if totals.empty:
        left.caption("Aucune dépense ce mois-ci.")
    else:
        left.altair_chart(bars(totals, "Montant", "Catégorie"))
    if merchants.empty:
        right.caption("Aucun paiement par carte ce mois-ci.")
    else:
        right.altair_chart(bars(merchants, "Montant", "Marchand"))

    if len(months) > 1:
        st.subheader("Évolution d'une catégorie")
        chosen = st.selectbox("Catégorie", categories.spending)
        rows = [
            (m, kpis.by_category(kpis.in_month(ops, m)).get(chosen, 0) / 100) for m in months[-12:]
        ]
        st.altair_chart(monthly_bars(pd.DataFrame(rows, columns=["Mois", "Montant"]), "Montant"))

    st.subheader("Opérations")
    table = pd.DataFrame(
        [
            (op.date, op.label.split("\n")[0], op.amount / 100, op.account,
             "Virement interne" if op.internal else op.category)
            for op in month_ops
        ],
        columns=["Date", "Libellé", "Montant", "Compte", "Catégorie"],
    )  # fmt: skip
    st.dataframe(table, hide_index=True, column_config={"Montant": EUROS})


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
                "Plafond": st.column_config.NumberColumn(format="%.2f €", min_value=0),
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
        "catégorie à réduire."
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
                "Montant": EUROS,
                "Catégorie": st.column_config.SelectboxColumn(
                    options=[*categories.spending, INCOME]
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
        columns = {"Par mois": EUROS, "Par an": EUROS}
        st.dataframe(table, hide_index=True, column_config=columns)
    elif len(months) < 3:
        st.caption("La détection demande au moins trois mois importés.")
    else:
        st.caption("Aucun paiement récurrent détecté.")
    if new := kpis.new_subscriptions(ops):
        st.subheader("Nouveaux depuis 60 jours")
        rows = [(op.key, op.date, -op.amount / 100) for op in new]
        table = pd.DataFrame(rows, columns=["Marchand", "Premier paiement", "Montant"])
        st.dataframe(table, hide_index=True, column_config={"Montant": EUROS})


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
    month = left.selectbox("Mois", months[::-1]) if months else None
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
    covered = kpis.covered_days(store.load_periods(conn), month)
    if len(covered) < kpis.days_in(month):
        st.info(f"Mois partiel : {len(covered)} jours couverts sur {kpis.days_in(month)}.")
    if pending := kpis.unfiled(month_ops):
        debits = -sum(op.amount for op in pending if op.amount < 0)
        credits = sum(op.amount for op in pending if op.amount > 0)
        st.warning(
            f"{len(pending)} opération(s) à classer ce mois-ci : {euros(debits)} de débits, "
            f"comptés en dépenses, et {euros(credits)} de crédits, pas encore comptés."
        )

    history = pd.DataFrame(
        [
            (m, kpis.income(o) / 100, kpis.spending(o) / 100, kpis.savings(o) / 100)
            for m in months[-12:]
            for o in [kpis.in_month(ops, m)]
        ],
        columns=["Mois", "Revenus", "Dépenses", "Épargne"],
    )
    tabs = st.tabs(["Vue d'ensemble", "Dépenses", "Budgets", "À classer & récurrents"])
    with tabs[0]:
        overview(month_ops, history, categories, store.latest_balances(conn))
    with tabs[1]:
        spending(ops, month_ops, months, categories)
    with tabs[2]:
        budgets(conn, month_ops, month, covered, categories)
    with tabs[3]:
        filing(conn, ops, categories)
        subscriptions(ops, months)


main()
