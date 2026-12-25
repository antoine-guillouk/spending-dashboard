"""Altair charts of the dashboard. Amounts come in cents and are shown in euros."""

from dataclasses import dataclass
from datetime import date, timedelta

import altair as alt
import pandas as pd
import streamlit as st

MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin"]
MONTHS += ["juil.", "août", "sept.", "oct.", "nov.", "déc."]
WEEKDAYS = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
GAUGE_TICKS = 40
BAR_STEP = 24  # height of a line of horizontal bars


@dataclass(frozen=True)
class Theme:
    ink: str
    panel: str
    soft: str
    other: str
    income: str
    spending: str
    bad: str
    families: tuple[str, ...]


LIGHT = Theme(
    ink="#0f172a",
    panel="#ffffff",
    soft="#e3e8f0",
    other="#94a3b8",
    income="#00b894",
    spending="#f47230",
    bad="#dc2626",
    families=("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#6a4ce2"),
)
DARK = Theme(
    ink="#f8fafc",
    panel="#192134",
    soft="#2b364f",
    other="#7c8aa0",
    income="#00a888",
    spending="#e76624",
    bad="#ef4444",
    families=("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#9887ef"),
)


def theme() -> Theme:
    """A function, because this module is loaded once while the reader may switch theme."""
    return DARK if st.context.theme.type == "dark" else LIGHT


def family_colors(families) -> dict[str, str]:
    """Families beyond the palette share the grey of "Autre"."""
    grey = theme().other
    colors = dict.fromkeys(families, grey) | dict(zip(families, theme().families, strict=False))
    return colors | {"Autre": grey}


def euros(cents: int, digits: int = 2) -> str:
    return f"{cents / 100:,.{digits}f} €".replace(",", "\u202f").replace(".", ",")


def signed_euros(cents: int) -> str:
    return ("+" if cents > 0 else "") + euros(cents, 0)


def month_name(month: str) -> str:
    year, number = month.split("-")
    return f"{MONTHS[int(number) - 1]} {year}"


def finish(layers: list, height) -> alt.LayerChart:
    return alt.layer(*layers).properties(height=height, background="transparent")


def money_axis() -> alt.Axis:
    return alt.Axis(
        labelExpr="replace(format(datum.value, ',.0f'), /,/g, '\u202f') + ' €'",
        tickCount=5,
        gridColor=theme().soft,
        domain=False,
    )


def color_scale(colors: dict[str, str]) -> alt.Scale:
    return alt.Scale(domain=list(colors), range=list(colors.values()))


def band(names: pd.DataFrame, field: str, selected: str | None, **position) -> alt.Chart:
    """A band behind each value of `field`, visible for the selected one.

    Every bar keeps its full color, and the bands also catch the clicks around the bars. A click
    on a mark that spans several values, such as a line, says nothing.
    """
    pick = alt.selection_point(
        name="pick",
        fields=[field],
        on="click[event.item && event.item.mark.marktype != 'line']",
        toggle=False,
        clear=False,
    )
    shown = alt.condition(
        alt.datum[field] == selected, alt.value(theme().soft), alt.value("transparent")
    )
    return (
        alt.Chart(names)
        .mark_rect(cornerRadius=4, cursor="pointer")
        .encode(color=shown, **position)
        .add_params(pick)
    )


def ranked_bars(
    rows: list[tuple], name: str, colors: dict[str, str], selected=None, clickable=False
) -> alt.LayerChart:
    """Bars with the amount beside them. A row is (label, cents, family, text, limit or None)."""
    ink = theme().ink
    frame = pd.DataFrame(rows, columns=[name, "Cents", "Famille", "Texte", "Limite"])
    frame["Valeur"], frame["Plafond"] = frame["Cents"] / 100, frame["Limite"].astype(float) / 100
    frame["Montant"] = frame["Cents"].map(euros)
    frame["Budget"] = [
        "sans plafond" if pd.isna(cents) else euros(int(cents)) for cents in frame["Limite"]
    ]
    # The text starts after the bar or the limit mark, whichever is longer.
    frame["Bout"] = frame[["Valeur", "Plafond"]].max(axis=1).clip(lower=0)
    room = [min(frame["Valeur"].min(), 0), max(frame["Bout"].max(), 1) * 1.45]
    limited = frame["Limite"].notna().any()
    y = alt.Y(
        name,
        # An explicit order: Streamlit swaps the data in place, and the axis would keep the old one.
        sort=list(frame[name]),
        title=None,
        axis=alt.Axis(labelLimit=170, labelColor=ink, labelFlush=False, domain=False, ticks=False),
    )
    base = alt.Chart(frame).encode(y=y, tooltip=[name, "Montant", *(["Budget"] if limited else [])])
    scale = alt.Scale(domain=room, nice=False)
    layers = [
        *([band(frame[[name]], name, selected, y=y)] if clickable else []),
        base.mark_bar(cornerRadiusEnd=3, size=13).encode(
            x=alt.X("Valeur", axis=None, scale=scale),
            color=alt.Color("Famille", legend=None, scale=color_scale(colors)),
        ),
        base.mark_text(align="left", dx=7, color=ink).encode(
            x=alt.X("Bout", scale=scale), text="Texte"
        ),
    ]
    if limited:
        mark = base.mark_tick(color=ink, size=19, thickness=2, opacity=1)
        layers.append(mark.encode(x=alt.X("Plafond", scale=scale)))
    return finish(layers, alt.Step(BAR_STEP))


def movement_bars(changes: list[tuple[str, int]]) -> alt.LayerChart:
    """Change of spending per category, (label, cents): more to the right, less to the left."""
    frame = pd.DataFrame(changes, columns=["Catégorie", "Cents"])
    frame["Valeur"] = frame["Cents"] / 100
    frame["Écart"] = frame["Cents"].map(signed_euros)
    low, high = min(frame["Valeur"].min(), 0), max(frame["Valeur"].max(), 0)
    # Room for the text at each end that has bars.
    room = (high - low) * 0.55
    scale = alt.Scale(domain=[low - room * (low < 0), high + room * (high > 0)], nice=False)
    base = alt.Chart(frame).encode(
        y=alt.Y(
            "Catégorie",
            sort=list(frame["Catégorie"]),
            title=None,
            axis=alt.Axis(labelLimit=110, labelColor=theme().ink, domain=False, ticks=False),
        ),
        x=alt.X("Valeur", axis=None, scale=scale),
        tooltip=["Catégorie", "Écart"],
    )
    more = "datum.Valeur > 0"
    color = alt.condition(more, alt.value(theme().spending), alt.value(theme().income))
    layers = [base.mark_bar(cornerRadiusEnd=3, size=13).encode(color=color)]
    for test, align, dx in ((more, "left", 5), ("datum.Valeur <= 0", "right", -5)):
        mark = base.transform_filter(test).mark_text(align=align, dx=dx, color=theme().ink)
        layers.append(mark.encode(text="Écart"))
    return finish(layers, alt.Step(BAR_STEP))


def month_axis(history: pd.DataFrame) -> tuple[dict[str, str], alt.X]:
    """Short month labels. The second line gives the year, or says that the month is partial."""
    labels = {}
    for index, (name, partial) in enumerate(zip(history["Mois"], history["Partiel"], strict=True)):
        short, year = month_name(name).split()
        second = "partiel" if partial else year if index == 0 or name.endswith("-01") else ""
        labels[name] = f"{short}|{second}"
    axis = alt.Axis(
        labelAngle=0, labelExpr="split(datum.label, '|')", labelColor=theme().ink, ticks=False
    )
    scale = alt.Scale(paddingInner=0.3, paddingOuter=0.15)
    return labels, alt.X("Nom", sort=list(labels.values()), title=None, axis=axis, scale=scale)


def month_band(labels: dict[str, str], x: alt.X, month: str) -> alt.Chart:
    names = pd.DataFrame({"Mois": labels.keys(), "Nom": labels.values()})
    return band(names, "Mois", month, x=x)


def limit_rule(limit: int) -> alt.Chart:
    frame = pd.DataFrame({"Valeur": [limit / 100], "Budget": [euros(limit)]})
    rule = alt.Chart(frame).mark_rule(color=theme().ink, strokeWidth=2, strokeDash=[5, 4])
    return rule.encode(y="Valeur", tooltip="Budget")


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
    legend = (
        alt.Legend(orient="top", labelColor=theme().ink, columns=4) if len(colors) > 1 else None
    )
    bars = alt.Chart(flows).encode(
        x=x,
        y=alt.Y("Valeur", title=None, axis=money_axis()),
        color=alt.Color("Flux", title=None, legend=legend, scale=color_scale(colors)),
        tooltip=["Période", "Flux", "Montant"],
    )
    if stacked:
        # A thin gap in the card color keeps neighbouring segments apart.
        bars = bars.mark_bar(stroke=theme().panel, strokeWidth=1, cursor="pointer")
        bars = bars.encode(order="Ordre")
    else:
        bars = bars.mark_bar(cornerRadiusEnd=3, cursor="pointer")
        if len(colors) > 1:
            bars = bars.encode(xOffset=alt.XOffset("Flux", sort=list(colors)))
    layers = [month_band(labels, x, month), bars]
    if limit is not None:
        layers.append(limit_rule(limit))
    return finish(layers, 250)


def signed_bars(history: pd.DataFrame, name: str, month: str, running=None) -> alt.LayerChart:
    """One amount per month, red below zero. `running` names the running total since January."""
    ink = theme().ink
    labels, x = month_axis(history)
    frame = history.assign(
        Nom=history["Mois"].map(labels),
        Période=history["Mois"].map(month_name),
        Valeur=history[name] / 100,
        Montant=history[name].map(euros),
    )
    tooltip = ["Période", alt.Tooltip("Montant", title=name)]
    if running:
        frame["Année"] = frame["Mois"].str[:4]
        frame["Total"] = frame[running] / 100
        frame["Cumulé"] = frame[running].map(euros)
        frame["Texte"] = frame[running].map(lambda cents: euros(cents, 0))
        tooltip.append(alt.Tooltip("Cumulé", title="Cumul depuis janvier"))
    base = alt.Chart(frame).encode(x=x, tooltip=tooltip)
    sign = alt.condition("datum.Valeur < 0", alt.value(theme().bad), alt.value(theme().income))
    layers = [
        month_band(labels, x, month),
        base.mark_bar(cornerRadiusEnd=3, cursor="pointer").encode(
            y=alt.Y("Valeur", title=None, axis=money_axis()), color=sign
        ),
    ]
    if running:
        total = alt.Y("Total")
        # The amount goes on the side that the line does not come from.
        year = frame.loc[frame["Année"] == frame["Année"].iloc[-1], "Total"]
        falling = len(year) > 1 and year.iloc[-1] < year.iloc[-2]
        layers += [
            base.mark_line(color=ink, strokeWidth=2).encode(y=total, detail="Année"),
            base.mark_point(color=ink, fill=ink, size=28, opacity=1).encode(y=total),
            alt.Chart(frame.tail(1))
            .mark_text(color=ink, dy=15 if falling else -13, fontWeight="bold")
            .encode(x=x, y=total, text="Texte"),
        ]
    return finish(layers, 230)


def pace_lines(series: dict[str, list[int]], limit: int | None) -> alt.LayerChart:
    """Running total per day: the selected month as an area, the month before as a dashed line."""
    current, *others = series
    frame = pd.DataFrame(
        [
            (name, day, cents / 100, euros(cents))
            for name, totals in series.items()
            for day, cents in enumerate(totals, start=1)
        ],
        columns=["Période", "Jour", "Valeur", "Cumul"],
    )
    hues = dict(zip(series, (theme().spending, theme().ink), strict=False))
    axis = alt.Axis(
        values=[1, 5, 10, 15, 20, 25, 30], labelColor=theme().ink, grid=False, format="d"
    )
    base = alt.Chart(frame).encode(
        x=alt.X("Jour", title=None, axis=axis, scale=alt.Scale(domain=[1, 31])),
        y=alt.Y("Valeur", title=None, axis=money_axis()),
        tooltip=["Période", "Jour", "Cumul"],
    )
    color = alt.Color(
        "Période",
        title=None,
        scale=color_scale(hues),
        legend=alt.Legend(orient="top", labelColor=theme().ink, symbolType="stroke"),
    )
    selected = base.transform_filter(alt.datum["Période"] == current)
    layers = [
        selected.mark_area(color=theme().soft, opacity=1),
        selected.mark_line(strokeWidth=3).encode(color=color),
    ]
    if others:
        before = base.transform_filter(alt.datum["Période"] != current)
        layers.append(before.mark_line(strokeWidth=1.5, strokeDash=[5, 4]).encode(color=color))
    # Invisible but wide points: the tooltip does not need an exact aim.
    layers.append(base.mark_point(size=250, opacity=0))
    if limit is not None:
        layers.append(limit_rule(limit))
    return finish(layers, 230)


def share_ring(totals: dict[str, int], colors: dict[str, str]) -> alt.LayerChart:
    """Share of each family. The legend holds the amounts, so nothing depends on the hover."""
    whole = sum(totals.values())
    texts = {
        name: f"{name} · {euros(cents, 0)} · {cents / whole:.0%}" for name, cents in totals.items()
    }
    frame = pd.DataFrame(
        [(texts[name], cents / 100, rank) for rank, (name, cents) in enumerate(totals.items())],
        columns=["Famille", "Valeur", "Rang"],
    )
    hues = {texts[name]: colors[name] for name in totals}
    legend = alt.Legend(
        orient="bottom", columns=1, labelColor=theme().ink, labelLimit=300, symbolType="circle"
    )
    ring = (
        alt.Chart(frame)
        .mark_arc(innerRadius=52, outerRadius=84, stroke=theme().panel, strokeWidth=2)
        .encode(
            theta=alt.Theta("Valeur", stack=True),
            order="Rang",
            color=alt.Color("Famille", title=None, scale=color_scale(hues), legend=legend),
            tooltip=["Famille"],
        )
    )
    return finish([ring], 300)


def payment_calendar(month: str, payments: dict[date, list[tuple[str, int]]]) -> alt.LayerChart:
    """The month as a calendar. `payments` gives the (label, cents) of each day."""
    first = date.fromisoformat(f"{month}-01")
    rows, day = [], first
    while day.month == first.month:
        paid = payments.get(day, [])
        rows.append(
            (
                WEEKDAYS[day.weekday()],
                (day.day + first.weekday() - 1) // 7,
                day.day,
                euros(sum(cents for _, cents in paid), 0) if paid else "",
                ", ".join(f"{label} {euros(cents)}" for label, cents in paid) or "Aucun paiement",
                bool(paid),
            )
        )
        day += timedelta(days=1)
    frame = pd.DataFrame(rows, columns=["Jour", "Semaine", "Numéro", "Total", "Paiements", "Payé"])
    top = alt.Axis(orient="top", labelAngle=0, labelColor=theme().ink, domain=False, ticks=False)
    base = alt.Chart(frame).encode(
        x=alt.X("Jour", sort=WEEKDAYS, title=None, axis=top, scale=alt.Scale(padding=0.06)),
        y=alt.Y("Semaine:O", title=None, axis=None, scale=alt.Scale(padding=0.08)),
        tooltip=["Numéro", "Paiements"],
    )
    fill = alt.condition("datum['Payé']", alt.value(theme().families[0]), alt.value(theme().soft))
    ink = alt.condition("datum['Payé']", alt.value("#ffffff"), alt.value(theme().ink))
    layers = [
        base.mark_rect(cornerRadius=6).encode(color=fill),
        base.mark_text(dy=-9, fontSize=10).encode(text="Numéro", color=ink),
        base.mark_text(dy=7, fontSize=13, fontWeight="bold").encode(text="Total", color=ink),
    ]
    return finish(layers, 300)


def gauge(spent: int, limit: int, ahead: int | None) -> alt.LayerChart:
    """Tick bar of a budget: spent, then projected, then free. Red is what exceeds the limit."""
    top = max(limit, spent, ahead or 0, 1)
    rows = []
    for index in range(GAUGE_TICKS):
        middle = (index + 0.5) / GAUGE_TICKS * top
        state = "free"
        if middle <= spent:
            state = "over" if middle > limit else "spent"
        elif ahead is not None and middle <= ahead:
            state = "ahead"
        rows.append((middle / 100, state))
    colors = {
        "spent": theme().income,
        "over": theme().bad,
        "ahead": theme().other,
        "free": theme().soft,
    }
    scale = alt.Scale(domain=[0, top / 100], nice=False)
    ticks = (
        alt.Chart(pd.DataFrame(rows, columns=["Valeur", "État"]))
        .mark_tick(orient="vertical", thickness=4, size=24, cornerRadius=2, opacity=1)
        .encode(
            x=alt.X("Valeur", axis=None, scale=scale),
            color=alt.Color("État", legend=None, scale=color_scale(colors)),
            tooltip=alt.value(None),
        )
    )
    mark = (
        alt.Chart(pd.DataFrame({"Valeur": [limit / 100]}))
        .mark_tick(orient="vertical", thickness=2, size=36, color=theme().ink, opacity=1)
        .encode(x=alt.X("Valeur", scale=scale), tooltip=alt.value(None))
    )
    return finish([ticks, mark], 40)
