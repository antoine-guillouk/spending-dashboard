# banking

Dashboard Streamlit local de suivi des dépenses, à partir des exports xlsx du Crédit Agricole. Usage, règles de calcul et confidentialité : [README.md](README.md).

## Où en est le projet

État, décisions, prochaine étape et pièges sont dans `suivi.md` (local, hors git), chargé ici :

@suivi.md

Mets `suivi.md` à jour après chaque étape terminée et avant de finir une session. Garde-le court : remplace ce qui n'est plus vrai, sans journal. N'y écris aucune donnée bancaire (montant, libellé, nom de tiers).

## Règles

- **Données privées** : `data/` contient les vraies opérations. Ne l'ouvre que si Antoine pose une question qui le demande, avec la requête la plus étroite possible.
- Captures d'écran et essais d'interface : dans une copie du projet avec des données fictives, jamais sur `data/`.
- Seuls les marchands de paiements par carte peuvent partir au LLM. Ni virement, ni prélèvement, ni date, ni montant.
- Code en anglais, interface et documentation en français. Montants en centimes entiers.
- Interface en Streamlit et Altair natifs. Seul CSS admis : `STYLE` dans `app.py` (marge de page, fond des cartes).
- Goûts d'Antoine : couleurs franches et opaques, jamais de barres transparentes ; affichage dense, peu de défilement. Une couleur par famille de catégories (`categories.toml`), rouge réservé à un problème.
- Avant de conclure : `uv run ruff check && uv run ruff format --check && uv run pytest`.
- Un changement de `.streamlit/config.toml` demande de relancer le serveur.
