from spending_dashboard import charts


def test_families_beyond_the_palette_are_grey(monkeypatch):
    monkeypatch.setattr(charts, "theme", lambda: charts.LIGHT)
    names = [f"F{number}" for number in range(7)]
    colors = charts.family_colors(names)
    assert list(colors) == [*names, "Autre"]
    assert colors["F5"] == charts.LIGHT.families[5]
    assert colors["F6"] == colors["Autre"] == charts.LIGHT.other
    assert charts.family_colors(["Autre"]) == {"Autre": charts.LIGHT.other}
