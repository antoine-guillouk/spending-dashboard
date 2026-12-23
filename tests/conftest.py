import openpyxl
import pytest

HEADER = ("Date d'opération", "Libellé", "Débit euros", "Crédit euros")


@pytest.fixture
def export(tmp_path):
    """Write a synthetic export. `accounts` maps a title to (balance, rows)."""

    def write(accounts, name="CA.xlsx", start="01/03/2026", end="20/03/2026"):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append((f"Téléchargement du {end}",))
        for title, (balance, rows) in accounts.items():
            sheet.append((None,))
            sheet.append(("MME      DURAND CAMILLE",))
            sheet.append((title,))
            sheet.append((None,))
            sheet.append((None, f"Solde au {end}", balance))
            sheet.append((None,))
            if rows:
                sheet.append((f"Liste des opérations du compte entre le {start} et le {end}",))
                sheet.append(HEADER)
                for row in rows:
                    sheet.append(row)
            else:
                sheet.append(("Aucune opération effectuée sur ce compte sur la période",))
        path = tmp_path / name
        book.save(path)
        return path

    return write


CHECKING = "Compte de Dépôt n° 00000000001"
LDD = "LDD Solidaire carte n° 00000000002"
COFFEE = ("05/03/2026", "Paiement par carte - X0000 CAFE BLEU LYON   04/03", 3.5, None)
FILM = ("06/03/2026", "Paiement par carte - X0000 FILMS COM PARIS  05/03 - Filmo", 9.99, None)
RENT = ("10/03/2026", "Prélèvement - 1 Rue Exemple - Agence - Loyer\nREF1\nREF2", 800, None)
WERO = ("11/03/2026", "Virement en votre faveur - WERO de ALEX MARTIN - pizza\nabc", None, 12)
INSURER = ("12/03/2026", "Virement en votre faveur - MUTUA 123456789 - MME DURAND", None, 20)
MOVE_IN = ("13/03/2026", "Virement en votre faveur - DE MME DURAND CAMILLE", None, 500)
MOVE_OUT = ("12/03/2026", "Virement émis - WEB MME DURAND CAMILLE", 500, None)


@pytest.fixture
def march(export):
    rows = [COFFEE, COFFEE, FILM, RENT, WERO, INSURER, MOVE_IN]
    return export(
        {
            CHECKING: (" 658,62 €", rows),
            "Livret A carte n° 00000000003": (" 0,01 €", []),
            LDD: (" 6\u202f000,00 €", [MOVE_OUT]),
        }
    )
