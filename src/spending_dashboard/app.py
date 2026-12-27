"""Streamlit dashboard. Run with `uv run streamlit run src/spending_dashboard/app.py`."""

import os
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from spending_dashboard import charts, enable_banking, kpis, linking, store
from spending_dashboard.categorize import CategorizeError, categorize, example_lines, merchant_text
from spending_dashboard.charts import euros, month_name, theme
from spending_dashboard.kpis import OVER, SOON
from spending_dashboard.labels import CARD
from spending_dashboard.store import INCOME, SAVINGS, UNFILED

ROOT = Path(__file__).parents[2]
DATA = Path(os.environ.get("SPENDING_DATA") or ROOT / "data")
INBOX, ARCHIVE = DATA / "inbox", DATA / "archive"
DATABASE = DATA / "banking.sqlite"
BANK = enable_banking.Client(DATA / "enable-banking")
RENEW_BEFORE = timedelta(days=14)

# Streamlit has no setting for the page padding or the fill of a card.
STYLE = f"""<style>
[data-testid="stMainBlockContainer"] {{ padding-top: 4rem; padding-bottom: 2rem; }}
[data-testid="stMetric"], [class*="st-key-card-"] {{ background: {theme().panel}; }}
</style>"""
EUROS = st.column_config.NumberColumn(format="euro")
DAY = st.column_config.DateColumn(format="DD/MM/YYYY")
TABS = OVERVIEW, SPENDING, RECURRING, BUDGETS, FILING = [
    "Vue d'ensemble",
    "Dépenses",
    "Récurrents",
    "Budgets",
    "À classer",
]
LEFT_OVER = "Reste du mois"
MOVEMENTS = 7
ROW = 330  # height of a row of cards
CATEGORIES_HEAD = 140  # title, filter and padding of the card of categories
EVERYTHING = "Toutes les catégories"


def card(name: str, title: str, parent=st, height="stretch"):
    """Pass the same fixed height to the cards of a row to align them across columns."""
    box = parent.container(border=True, key=f"card-{name}", height=height)
    box.markdown(f"**{title}**")
    return box


def clickable(
    box, name: str, chart, on_pick, context: tuple, description: str, height="stretch"
) -> None:
    """Show a chart where a click on a bar or its band calls `on_pick` with the value."""
    # The context in the key drops the last click, so the same bar can be clicked again later.
    key = "-".join((name, *context))

    def picked() -> None:
        # A mark that belongs to no value, such as the limit of a budget, gives an empty value.
        for value in (v for point in st.session_state[key].selection.pick for v in point.values()):
            if value:
                on_pick(value)

    box.altair_chart(chart, key=key, on_select=picked, alt=description, height=height)


def month_card(parent, name: str, title: str, chart, month: str, description: str) -> None:
    clickable(card(name, title, parent, ROW), name, chart, pick_month, (month,), description)


def pick_month(month: str) -> None:
    st.session_state["month"] = month


def pick_category(category: str) -> None:
    """A second click on the same category shows everything again."""
    same = st.session_state["category"] == category
    st.session_state["category"] = EVERYTHING if same else category


def refresh(conn, categories) -> None:
    """Read the banks, then the files left in the inbox, then file the new merchants."""
    messages = []
    sources = (
        ("synchronisé", enable_banking.sync(conn, BANK, date.today())),
        ("importé", store.import_inbox(conn, INBOX, ARCHIVE).items()),
    )
    for done, results in sources:
        for name, result in results:
            if isinstance(result, int):
                messages.append(("success", f"{name} : {result} nouvelle(s) opération(s)"))
            else:
                messages.append(("error", f"{name} non {done} : {result}"))
    if not messages:
        nothing = f"Aucune banque connectée, et aucun export dans {DATA.name}/inbox/."
        messages.append(("info", nothing))
    try:
        examples = example_lines(store.filed_card_labels(conn), categories.spending)
        found = categorize(store.unknown_card_labels(conn), categories.spending, examples=examples)
        store.remember_keys(conn, found)
        if found:
            messages.append(("success", f"{len(found)} marchand(s) classé(s) par Claude"))
    except CategorizeError as error:
        messages.append(("warning", f"Marchands non classés. {error}"))
    st.session_state["messages"] = messages
    st.rerun()


@st.dialog("Banques", width="large")
def banks_dialog() -> None:
    # The dialog runs again on its own, after the page has closed its connection.
    with closing(store.connect(DATABASE)) as conn:
        banks(conn)


def banks(conn) -> None:
    for bank, until in linking.load_connections(conn).items():
        st.markdown(f"**{bank}** · accès jusqu'au {until:%d/%m/%Y}")
    if BANK.key_file() is None:
        add_key()
        return
    try:
        if "login" in st.session_state:
            finish_login(conn, st.session_state["login"])
        else:
            choose_bank()
    except enable_banking.AddressError as error:
        st.error(str(error))
    except (enable_banking.BankError, linking.AdoptionError) as error:
        st.session_state.pop("login", None)
        st.error(str(error))


def add_key() -> None:
    st.markdown(
        "La connexion passe par [Enable Banking](https://enablebanking.com), gratuit pour ses "
        "propres comptes. Crée une application **Production** avec l'adresse de retour "
        f"`{enable_banking.REDIRECT}`, active-la avec « Activate by linking accounts », puis dépose "
        "ici la clé `.pem` téléchargée."
    )
    sent = st.file_uploader("Clé de l'application", type="pem")
    if sent:
        try:
            BANK.save_key(sent.name, sent.getvalue())
        except enable_banking.BankError as error:
            st.error(str(error))
        else:
            st.rerun(scope="fragment")


def choose_bank() -> None:
    if "banks" not in st.session_state:
        st.session_state["banks"] = sorted(enable_banking.bank_consents(BANK))
    bank = st.selectbox(
        "Banque à connecter ou à renouveler",
        st.session_state["banks"],
        index=None,
        placeholder="Choisis ta banque",
    )
    if st.button("Se connecter", type="primary", disabled=bank is None):
        st.session_state["login"] = enable_banking.start_login(BANK, bank)
        st.rerun(scope="fragment")


def finish_login(conn, login) -> None:
    st.link_button(f"1. Ouvrir la page de {login.bank}", login.url, type="primary")
    st.markdown(
        "2. Connecte-toi et n'accepte qu'un **accès à tes comptes**, jamais un paiement.  \n"
        "3. La page d'arrivée affiche une erreur, c'est normal : copie toute son adresse."
    )
    with st.form("login-address", border=False):
        address = st.text_input("Adresse de la page d'arrivée")
        done = st.form_submit_button("Terminer", type="primary")
    if st.button("Annuler"):
        del st.session_state["login"]
        st.rerun(scope="fragment")
    if done and address:
        with st.spinner("Lecture de l'historique…"):
            found = enable_banking.finish_login(conn, BANK, login, address, date.today())
        del st.session_state["login"]
        st.session_state["messages"] = found
        st.rerun()


def comparison(previous) -> str | None:
    """What the changes are measured against."""
    if not previous:
        return None
    _, name, last = previous
    days = f" (1-{last})" if last < kpis.days_in(name) else ""
    return f"vs {month_name(name).split()[0]}{days}"


def tile(parent, name, amount, old, against, delta_color="normal", hue=None, **options) -> None:
    # Streamlit reads the direction of the change from an ASCII minus sign.
    parent.metric(
        name,
        f":{hue}[{euros(amount)}]" if hue else euros(amount),
        None if old is None else euros(amount - old),
        delta_color="off" if amount == old else delta_color,
        delta_arrow="off" if amount == old else "auto",
        delta_description=against,
        height="stretch",
        **options,
    )


def overview_tiles(month_ops, previous, categories) -> None:
    def figures(ops):
        spent, fixed = kpis.spending(ops), kpis.fixed_spending(ops, categories)
        return kpis.income(ops), spent, fixed, spent - fixed, kpis.left_over(ops), kpis.savings(ops)

    income, spent, fixed, variable, left_over, saved = zip(
        figures(month_ops), figures(previous[0]) if previous else [None] * 6, strict=True
    )
    against = comparison(previous)
    first, wide, third, last = st.columns([1, 3, 1, 1])
    tile(first, "Revenus", *income, against, border=True)

    # One card, because the fixed and variable parts add up to the spending.
    box = wide.container(border=True, key="card-spending", height="stretch")
    total, equal, left, plus, right = box.columns([8, 1, 8, 1, 8], vertical_alignment="center")
    tile(total, "Dépenses", *spent, against, "inverse")
    equal.markdown("### =")
    # Spending more is bad news, but the two parts are only descriptive.
    for column, name, amounts, info in (
        (left, "Fixe", fixed, "Catégories fixes et tous les prélèvements."),
        (right, "Variable", variable, "Toutes les autres dépenses."),
    ):
        share = f" · {amounts[0] / spent[0]:.0%}" if spent[0] > 0 else ""
        tile(column, name + share, *amounts, against, "off", help=info)
    plus.markdown("### +")

    tile(
        third,
        LEFT_OVER,
        *left_over,
        against,
        hue="red" if left_over[0] < 0 else "green" if left_over[0] else None,
        help="Revenus moins dépenses, avant l'épargne. Un crédit à classer n'est pas encore compté.",
        border=True,
    )
    rate = kpis.savings_rate(month_ops)
    tile(
        last,
        "Épargne nette" + ("" if rate is None else f" · {rate:.0%}"),
        *saved,
        against,
        help="Versements vers les livrets et opérations classées « Épargne », moins retraits. "
        "Le pourcentage est la part des revenus du mois.",
        border=True,
    )


def overview(month_ops, previous, history, month, categories, balances) -> None:
    overview_tiles(month_ops, previous, categories)
    if len(history) < 2:
        st.caption("Les tendances apparaîtront à partir de deux mois importés.")
        accounts(card("accounts", "Comptes"), balances)
    else:
        main_side, side = st.columns([3, 1])
        flows = history.melt(["Mois"], ["Revenus", "Dépenses"], "Flux", "Cents")
        hues = {"Revenus": theme().income, "Dépenses": theme().spending}
        month_card(
            main_side,
            "flows",
            "Revenus et dépenses",
            charts.monthly_bars(flows, history, hues, month),
            month,
            "Revenus et dépenses de chaque mois",
        )
        left, right = main_side.columns(2)
        month_card(
            left,
            "left-over",
            f"{LEFT_OVER} · revenus − dépenses",
            charts.signed_bars(history, LEFT_OVER, month),
            month,
            "Revenus moins dépenses de chaque mois",
        )
        month_card(
            right,
            "savings",
            "Épargne nette · courbe : cumul annuel",
            charts.signed_bars(history, "Épargne", month, running="Cumul"),
            month,
            "Épargne nette de chaque mois et cumul de l'année",
        )
        movements(side, month_ops, previous)
        accounts(card("accounts", "Comptes", side, ROW), balances)

    with st.expander("Voir les chiffres"):
        history_table(history)


def history_table(history) -> None:
    table = history.drop(columns="Partiel").iloc[::-1]
    # Real dates, so that sorting the column follows the calendar.
    table["Mois"] = pd.to_datetime(table["Mois"] + "-01")
    amounts = ["Revenus", "Dépenses", LEFT_OVER, "Épargne", "Cumul"]
    table[amounts] /= 100
    month_column = st.column_config.DateColumn(format="MM/YYYY")
    cumul = st.column_config.NumberColumn("Épargne depuis janvier", format="euro")
    columns = {"Mois": month_column, **dict.fromkeys(amounts, EUROS), "Cumul": cumul}
    st.dataframe(table, hide_index=True, column_config=columns, height="content")


def movements(parent, month_ops, previous) -> None:
    if not previous:
        box = card("movements", "Ce qui a bougé", parent, ROW)
        box.caption("Pas de mois précédent comparable.")
        return
    box = card("movements", f"Ce qui a bougé · {comparison(previous)}", parent, ROW)
    if changes := kpis.changes(month_ops, previous[0])[:MOVEMENTS]:
        box.altair_chart(charts.movement_bars(changes), alt="Écarts de dépenses par catégorie")
    else:
        box.caption("Aucun écart.")


def accounts(box, balances) -> None:
    for account, (amount, day) in balances.items():
        box.metric(f"{account} · au {day:%d/%m}", euros(amount))


def spending(ops, month_ops, periods, month, history, saved, categories) -> None:
    colors = charts.family_colors(categories.families)
    listing, detail = st.columns([2, 3])
    totals = kpis.by_category(month_ops)
    # The first row grows with the list of categories, and its two cards stay aligned.
    first_row = max(ROW, charts.BAR_STEP * len(totals) + CATEGORIES_HEAD)
    box = card("categories", "Par catégorie · trait : plafond", listing, first_row)
    chosen = box.selectbox(
        "Catégorie",
        [EVERYTHING, *categories.spending, UNFILED],
        key="category",
        label_visibility="collapsed",
        help="Clique aussi sur une barre pour voir son détail.",
    )
    every = chosen == EVERYTHING
    if totals:
        clickable(
            box,
            "categories",
            charts.ranked_bars(
                category_rows(totals, saved, categories),
                "Catégorie",
                colors,
                chosen,
                clickable=True,
            ),
            pick_category,
            (month, chosen),
            "Dépenses du mois par catégorie",
            height="content",
        )
    else:
        box.caption("Aucune dépense ce mois-ci.")

    scoped = ops if every else [op for op in ops if op.category == chosen]
    shown = kpis.in_month(scoped, month)
    limit = saved.get(chosen) if chosen in categories.variable else None

    box = card("trend", f"Évolution · {chosen}", detail, first_row)
    if len(history) < 2:
        box.caption("L'évolution apparaîtra à partir de deux mois importés.")
    else:
        hues = colors if every else {chosen: colors[categories.family(chosen)]}
        flow_of = categories.family if every else lambda _: chosen
        rows = kpis.monthly_flows(scoped, history["Mois"], list(hues), flow_of)
        frame = pd.DataFrame(rows, columns=["Mois", "Flux", "Cents"])
        clickable(
            box,
            "trend",
            charts.monthly_bars(frame, history, hues, month, stacked=every, limit=limit),
            pick_month,
            (month, chosen),
            "Dépenses de chaque mois",
        )
    # The fixed costs hide the rest behind one big step, and there is nothing to decide about them.
    paced = kpis.variable_ops(ops, categories) if every else scoped
    title = "Rythme du mois · " + ("dépenses variables" if every else chosen)
    pace_card(card("pace", title, detail, ROW), kpis.pace(paced, periods, month), limit)

    box = card("merchants", "Top marchands (carte)", listing, ROW)
    if merchants := kpis.top_merchants(shown):
        family = {op.key: categories.family(op.category) for op in shown if op.key}
        rows = [(key, cents, family[key], euros(cents), None) for key, cents in merchants]
        box.altair_chart(
            charts.ranked_bars(rows, "Marchand", colors), alt="Dépenses du mois par marchand"
        )
    else:
        box.caption("Aucun paiement par carte.")
    operations(shown)


def search_box(parent, key: str) -> str:
    return parent.text_input(
        "Rechercher un libellé",
        key=key,
        placeholder="Rechercher un libellé",
        icon=":material/search:",
        label_visibility="collapsed",
    )


def operations(shown) -> None:
    box = card("operations", f"Opérations · {len(shown)}")
    if text := search_box(box, "search-operations"):
        shown = kpis.search(shown, text)
        if not shown:
            box.caption("Aucune opération trouvée dans ce mois et cette catégorie.")
            return
        box.caption(f"{len(shown)} résultat(s)")
    table = pd.DataFrame(
        [
            (op.date, short_label(op), op.amount / 100,
             "Virement interne" if op.internal else op.category, op.account)
            for op in shown
        ],
        columns=["Date", "Libellé", "Montant", "Catégorie", "Compte"],
    )  # fmt: skip
    box.dataframe(
        table,
        hide_index=True,
        height="content" if len(shown) < 8 else 280,
        column_config={"Date": DAY, "Montant": EUROS},
    )


def pace_card(box, series: dict[str, list[int]], limit) -> None:
    """The gap with the month before on the same day in words, then the two curves."""
    named = {month_name(month): totals for month, totals in series.items()}
    current, *others = named.items()
    for name, totals in others:
        # As for the tiles of the overview, a long month is compared to the end of a short one.
        day = min(len(current[1]), len(totals))
        gap = current[1][-1] - totals[day - 1]
        color, word = ("red", "de plus") if gap > 0 else ("green", "de moins")
        text = f":{color}[**{euros(abs(gap), 0)} {word}**]" if gap else "**Autant**"
        box.markdown(f"{text} qu'au {day} {name}")
    box.altair_chart(
        charts.pace_lines(named, limit),
        alt="Dépenses cumulées par jour",
        height="stretch",
    )


def category_rows(totals, saved, categories) -> list[tuple]:
    """Rows of `ranked_bars`, the largest category first."""
    whole = sum(totals.values())
    rows = []
    for name, cents in sorted(totals.items(), key=lambda item: -item[1]):
        limit = saved.get(name) if name in categories.variable else None
        text = euros(cents, 0) + (f" · {cents / whole:.0%}" if whole > 0 else "")
        if limit is not None and cents > limit:
            text += f" · {OVER.lower()}"
        rows.append((name, cents, categories.family(name), text, limit))
    return rows


def short_label(op) -> str:
    """The merchant is enough for a card payment: the rest of the label is the same everywhere."""
    return op.key if op.kind == CARD and op.key else op.label.split("\n")[0]


def budgets(conn, rows) -> None:
    limited = [row for row in rows if row.limit is not None]
    if limited:
        st.caption(
            "Vert : dépensé · gris : projection à ce rythme, à partir du "
            f"{kpis.PROJECTION_FROM_DAY} · rouge : au-delà du "
            "plafond · trait : plafond"
        )
        # The budgets with a problem come first, then the closest to their limit.
        urgency = [OVER, SOON]
        limited.sort(
            key=lambda row: (
                urgency.index(row.state) if row.state in urgency else len(urgency),
                -row.spent / max(row.limit, 1),
            )
        )
        for start in range(0, len(limited), 3):
            for column, row in zip(st.columns(3), limited[start : start + 3], strict=False):
                budget_tile(column, row)
    with st.expander("Modifier les plafonds", expanded=not limited), st.form("budgets"):
        frame = pd.DataFrame(rows, columns=["Catégorie", "Plafond", "Réel", "Projection", "État"])
        amounts = ["Plafond", "Réel", "Projection"]
        frame[amounts] = frame[amounts].astype(float) / 100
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


def budget_tile(column, row: kpis.Budget) -> None:
    category, limit, spent, ahead, state = row
    box = column.container(border=True, key=f"card-budget-{category}")
    color = {OVER: "red", SOON: "orange"}.get(state, "green")
    box.markdown(f"**{category}** :{color}-badge[{state}]")
    box.subheader(f"{euros(spent, 0)} :small[sur {euros(limit, 0)}]", anchor=False)
    box.altair_chart(charts.gauge(spent, limit, ahead), alt=f"{category} : {state}")
    left = limit - spent
    text = f"Reste {euros(left, 0)}" if left >= 0 else f"Dépassé de {euros(-left, 0)}"
    if ahead is not None and ahead != spent:
        text += f" · projection {euros(ahead, 0)}"
    box.caption(text)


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
    if text := search_box(st, "search-filing"):
        shown = kpis.search(shown, text)
        if not shown:
            st.caption("Aucune opération trouvée.")
            return
    st.caption(
        "« Toutes » applique la catégorie à toutes les opérations du même marchand ou créancier, "
        "passées et futures. Un Wero se classe toujours seul. Pour un remboursement, choisis la "
        "catégorie à réduire. « Épargne » sert aux versements vers un livret, une autre banque "
        "ou une assurance vie : ils ne comptent pas en dépenses. Enregistre avant de changer la recherche ou "
        "le filtre, sinon les choix en cours sont perdus."
    )
    frame = pd.DataFrame(
        [
            (op.date, op.label.split("\n")[0], op.amount / 100,
             None if op.category == UNFILED else op.category,
             None if op.category == UNFILED else "Modèle" if op.by_model else "Moi",
             op.key is not None)
            for op in shown
        ],
        columns=["Date", "Libellé", "Montant", "Catégorie", "Classé par", "Toutes"],
    )  # fmt: skip
    # No key on the editor: its edits would then follow the row number to another operation.
    with st.form("filing"):
        edited = st.data_editor(
            frame,
            hide_index=True,
            disabled=["Date", "Libellé", "Montant", "Classé par"],
            column_config={
                "Date": DAY,
                "Montant": EUROS,
                # Hidden when it would be empty on every line.
                "Classé par": None if all(op.category == UNFILED for op in shown) else "Classé par",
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


def recurring(ops, history, month, categories) -> None:
    found = kpis.recurring(ops, categories)
    if not found:
        if len(history) < 3:
            st.caption("La détection demande au moins trois mois importés.")
        else:
            st.caption("Aucun paiement récurrent détecté.")
        new_payments(st, ops)
        return

    figures, share, calendar = st.columns([1, 1.4, 2.6])
    for label, value in (
        ("Paiements récurrents", len(found)),
        ("Par mois", euros(sum(r.monthly for r in found))),
        ("Par an", euros(sum(r.yearly for r in found))),
    ):
        figures.metric(label, value, border=True, height="stretch")

    totals = Counter()
    for r in found:
        totals[categories.family(r.category)] += r.monthly
    card("recurring-share", "Coût mensuel par famille", share).altair_chart(
        charts.share_ring(dict(totals.most_common()), charts.family_colors(categories.families)),
        alt="Part de chaque famille dans le coût mensuel",
    )

    paid = kpis.debits_by_key(ops)
    days = defaultdict(list)
    for r in found:
        for op in kpis.in_month(paid[r.key], month):
            days[op.date].append((r.key, -op.amount))
    card("calendar", f"Calendrier des paiements · {month_name(month)}", calendar).altair_chart(
        charts.payment_calendar(month, days), alt="Jours des paiements récurrents du mois"
    )

    listing, side = st.columns([3, 1])
    table = pd.DataFrame(
        [(r.key, r.category, r.monthly / 100, r.yearly / 100, r.since) for r in found],
        columns=["Marchand", "Catégorie", "Par mois", "Par an", "Depuis"],
    )
    box = card("recurring", "Détail", listing)
    box.dataframe(
        table,
        hide_index=True,
        height="content",
        column_config={
            "Par mois": EUROS,
            "Par an": EUROS,
            "Depuis": DAY,
        },
    )
    box.caption(
        "Prélèvements, abonnements et paiements mensuels stables encore actifs, quel que soit le "
        "mois choisi. Par mois : médiane des trois derniers mois payés. « Depuis » part du premier "
        "import."
    )
    new_payments(side, ops)


def new_payments(parent, ops) -> None:
    box = card("new", f"Nouveaux depuis {kpis.NEW_DAYS} jours", parent)
    new = kpis.new_subscriptions(ops)
    for op in new:
        box.metric(f"{op.key} · {op.date:%d/%m}", euros(-op.amount))
    if not new:
        box.caption("Aucun nouveau paiement.")


def main() -> None:
    st.set_page_config(page_title="Mes dépenses", layout="wide")
    for folder in (INBOX, ARCHIVE):
        folder.mkdir(parents=True, exist_ok=True)
    DATA.chmod(0o700)
    categories = store.load_categories(ROOT / "categories.toml")
    with closing(store.connect(DATABASE)) as conn:
        page(conn, categories)


def page(conn, categories) -> None:
    ops = store.load_operations(conn, categories)
    months = sorted({kpis.month_of(op.date) for op in ops})

    st.html(STYLE)
    title, middle, left, right = st.columns([5, 2, 1, 1], vertical_alignment="center")
    title.markdown("## Mes dépenses")
    month = None
    if months:
        if "messages" in st.session_state:  # an import just ran: show the latest month
            st.session_state["month"] = months[-1]
        month = middle.selectbox(
            "Mois",
            months[::-1],
            format_func=month_name,
            label_visibility="collapsed",
            key="month",
        )
    if left.button("Banques", width="stretch"):
        banks_dialog()
    if right.button("Actualiser", type="primary", width="stretch"):
        refresh(conn, categories)
    for bank, until in linking.load_connections(conn).items():
        if until - date.today() <= RENEW_BEFORE:
            st.warning(f"L'accès à {bank} s'arrête le {until:%d/%m/%Y} : renouvelle-le.")
    for level, text in st.session_state.pop("messages", []):
        getattr(st, level)(text)
    if waiting := store.unknown_card_labels(conn):
        with st.expander(
            f"{len(waiting)} marchand(s) à envoyer à Claude à la prochaine actualisation"
        ):
            st.caption(
                "Seuls ces noms sont envoyés, avec la liste des catégories et, comme exemples, les "
                "commerces déjà classés ci-dessous."
            )
            st.code("\n".join(merchant_text(label) for label in waiting.values()), language=None)
            examples = example_lines(store.filed_card_labels(conn), categories.spending)
            if examples:
                st.code("\n".join(examples), language=None, height=200)
    if month is None:
        st.info(
            "Connecte ta banque avec « Banques », ou dépose un export Crédit Agricole (.xlsx) dans "
            f"{DATA.name}/inbox/ puis clique « Actualiser »."
        )
        return

    month_ops = kpis.in_month(ops, month)
    periods = store.load_periods(conn)
    covered = kpis.covered_days(periods, month)
    saved = store.load_budgets(conn)
    limits = kpis.budget_rows(month_ops, month, covered, saved, categories)
    status(month_ops, covered, month, limits)

    history = pd.DataFrame(
        [
            (
                name,
                len(kpis.covered_days(periods, name)) < kpis.days_in(name),
                kpis.income(found),
                kpis.spending(found),
                kpis.left_over(found),
                kpis.savings(found),
                kpis.savings_since_january(ops, name),
            )
            for name in months[-12:]
            for found in [kpis.in_month(ops, name)]
        ],
        columns=["Mois", "Partiel", "Revenus", "Dépenses", LEFT_OVER, "Épargne", "Cumul"],
    )
    tabs = dict(zip(TABS, st.tabs(TABS, key="tab", on_change="rerun"), strict=True))
    with tabs[OVERVIEW]:
        previous = kpis.previous_ops(ops, periods, month)
        overview(month_ops, previous, history, month, categories, store.latest_balances(conn))
    with tabs[SPENDING]:
        spending(ops, month_ops, periods, month, history, saved, categories)
    with tabs[RECURRING]:
        recurring(ops, history, month, categories)
    with tabs[BUDGETS]:
        budgets(conn, limits)
    with tabs[FILING]:
        filing(conn, ops, categories)


def show_tab(name: str) -> None:
    st.session_state["tab"] = name


def status(month_ops, covered, month, limits) -> None:
    """One line for what needs attention, with its action beside it."""
    partial, pending = len(covered) < kpis.days_in(month), kpis.unfiled(month_ops)
    late = {state: [row.category for row in limits if row.state == state] for state in (OVER, SOON)}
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
                args=(FILING,),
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
                    args=(BUDGETS,),
                )
        if partial:
            st.badge(
                f"Mois partiel · {len(covered)} jours sur {kpis.days_in(month)}",
                icon=":material/schedule:",
                color="gray",
            )


main()
