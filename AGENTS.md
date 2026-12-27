# spending-dashboard

Dashboard Streamlit local de suivi des dépenses, à partir d'Enable Banking ou des exports xlsx du Crédit Agricole. Usage, règles de calcul et confidentialité : [README.md](README.md).

## Où en est le projet

État, décisions, prochaine étape et pièges sont dans `scratch/projet/suivi.md` (local, hors git). S'il n'est pas déjà dans ton contexte, lis-le d'abord.

Mets `suivi.md` à jour après chaque étape terminée et avant de finir une session. Garde-le court : remplace ce qui n'est plus vrai, l'historique va dans `journal.md`, à côté. N'y écris aucune donnée bancaire (montant, libellé, nom de tiers).

## Règles

- **Données privées** : `../spending-dashboard-prod/data/` (et tout `data/`) contient les vraies opérations. Ne l'ouvre que si Antoine pose une question qui le demande, avec la requête la plus étroite possible.
- Captures d'écran et essais d'interface : sur des données fictives (`scripts/demo_data.py`, puis `SPENDING_DATA=data-demo`), jamais sur les vraies.
- Seuls les marchands de paiements par carte peuvent partir au LLM. Ni virement, ni prélèvement, ni date, ni montant.
- Code en anglais, interface et documentation en français. Montants en centimes entiers.
- Pages dans `app.py`, graphiques dans `charts.py`, calculs dans `kpis.py`, lecture des libellés dans `labels.py` (une banque de plus = ses formules dans les motifs), export xlsx dans `parse.py`, API bancaire dans `enable_banking.py`, comptes connectés et reprise d'historique dans `linking.py`. Interface en Streamlit et Altair natifs. Seul CSS admis : `STYLE` dans `app.py` (marge de page, fond des cartes).
- Goûts d'Antoine : couleurs franches et opaques, jamais de barres transparentes ; affichage dense, peu de défilement. Une mise en page propre à chaque onglet, sans trou ni même graphique partout. Une couleur par famille de catégories (`categories.toml`), rouge réservé à un problème.
- Avant de conclure : `uv run ruff check && uv run ruff format --check && uv run pytest`.
- Après chaque étape de code, avant de conclure : relecture par un agent neuf (outil Agent, pas un fork), sur une copie hors du projet (`git archive HEAD` commité, puis les fichiers modifiés par-dessus) sans `AGENTS.md`, `CLAUDE.md`, `scratch/` ni `data/`. Dans le projet, les consignes et les notes se chargent toutes seules et biaisent la relecture. Le prompt donne seulement le chemin de la copie et la commande du diff. Il cherche les bugs et le code spaghetti (doublons, fonctions trop longues, responsabilités mêlées). Corrige ce qui est fondé, puis relance les vérifications.
- Une branche par sujet : `main` est protégée et ne reçoit que des PR dont la CI est verte. Commite en local après chaque étape vérifiée, sans demander. Ne pousse, n'ouvre de PR et ne fusionne que quand Antoine le demande.
- Release, sur demande d'Antoine : `version` dans `pyproject.toml` (et `uv lock`) par une PR, puis `gh release create v0.x.y --target main --generate-notes`. La prod se met à jour avec `scripts/update_prod.sh`, lancé dans son dossier.
- Le dépôt GitHub est public : ni donnée bancaire, ni adresse interne, ni nom d'employeur dans un fichier suivi ou un message de commit.
- Un changement de `.streamlit/config.toml` demande de relancer le serveur.
