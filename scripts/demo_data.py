"""Fill a data folder with six months of invented operations, to work without the real ones."""

import sys
from datetime import date, timedelta
from pathlib import Path

import openpyxl

from spending_dashboard import store
from spending_dashboard.parse import classify_label

CHECKING = "Compte de Dépôt n° 00000000001"
SAVINGS = "Livret A carte n° 00000000002"

# (day of the month, kind of label, party, amount in euros, category)
MONTHLY = [
    (2, "debit", "Agence Exemple", -820, "Logement"),
    (4, "debit", "Energie Exemple", -64, "Énergie & télécom"),
    (6, "debit", "Assurance Exemple", -23.5, "Assurances"),
    (8, "card", "FILMS EXEMPLE", -13.99, "Abonnements"),
    (3, "card", "MARCHE DU COIN", -54.2, "Courses"),
    (11, "card", "MARCHE DU COIN", -38.7, "Courses"),
    (19, "card", "MARCHE DU COIN", -61.4, "Courses"),
    (7, "card", "CAFE BLEU", -12.5, "Restos & bars"),
    (21, "card", "CHEZ PAULETTE", -42, "Restos & bars"),
    (9, "card", "TRAINS EXEMPLE", -47, "Transport"),
    (14, "card", "LIBRAIRIE DEMO", -24.9, "Culture & loisirs"),
    (16, "card", "SALLE DEMO", -29, "Sport"),
    (23, "card", "BOUTIQUE DEMO", -75, "Shopping"),
    (27, "transfer", "EMPLOYEUR EXEMPLE", 2450, store.INCOME),
]
LABELS = {
    "card": "Paiement par carte - X0000 {} LYON   {:%d/%m}",
    "debit": "Prélèvement - {} - Demo",
    "transfer": "Virement en votre faveur - {}",
}
BUDGETS = {"Courses": 20000, "Restos & bars": 5000, "Shopping": 12000}  # cents


def write_export(path: Path, today: date) -> None:
    months = [divmod(today.year * 12 + today.month - 1 - back, 12) for back in range(5, -1, -1)]
    start = date(months[0][0], months[0][1] + 1, 1)
    checking, savings = [], []
    for number, (year, index) in enumerate(months):
        for day, kind, party, amount, _ in MONTHLY:
            when = date(year, index + 1, day)
            if when > today:
                continue
            if kind == "card":
                seen = when - timedelta(days=1)
                label = f"Paiement par carte - X0000 {party} LYON   {seen:%d/%m}"
                amount = round(amount * (1 + number % 3 / 10), 2)  # months that differ
            elif kind == "debit":
                label = f"Prélèvement - {party} - Demo"
            else:
                label = f"Virement en votre faveur - {party}"
            checking.append((when, label, amount))
        move = date(year, index + 1, 28)
        if move <= today:
            checking.append((move, "Virement émis - Livret A", -200))
            savings.append((move, "Virement en votre faveur - Compte courant", 200))

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append((f"Téléchargement du {today:%d/%m/%Y}",))
    for title, balance, rows in (
        (CHECKING, "1 350,00 €", checking),
        (SAVINGS, "4 200,00 €", savings),
    ):
        sheet.append((None,))
        sheet.append((title,))
        sheet.append((None, f"Solde au {today:%d/%m/%Y}", balance))
        sheet.append((None,))
        sheet.append((f"Liste des opérations entre le {start:%d/%m/%Y} et le {today:%d/%m/%Y}",))
        sheet.append(("Date d'opération", "Libellé", "Débit euros", "Crédit euros"))
        for when, label, amount in rows:
            debit, credit = (-amount, None) if amount < 0 else (None, amount)
            sheet.append((f"{when:%d/%m/%Y}", label, debit, credit))
    book.save(path)


def main(folder: Path) -> None:
    database = folder / "banking.sqlite"
    if database.exists():
        sys.exit(f"{database} existe déjà : choisis un autre dossier.")
    (folder / "archive").mkdir(parents=True, exist_ok=True)
    export = folder / "archive" / "demo.xlsx"
    write_export(export, date.today())
    conn = store.connect(database)
    store.import_file(conn, export)
    labels = {
        "card": "Paiement par carte - X0000 {} LYON   01/01",
        "debit": "Prélèvement - {}",
        "transfer": "Virement en votre faveur - {}",
    }
    store.remember_keys(
        conn,
        {
            classify_label(labels[kind].format(party))[1]: category
            for _, kind, party, _, category in MONTHLY
        },
    )
    store.save_budgets(conn, BUDGETS)
    conn.close()
    print(f"Données fictives dans {folder}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "data-demo"))
