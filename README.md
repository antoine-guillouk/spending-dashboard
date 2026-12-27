# spending-dashboard

Tableau de bord local pour suivre ses dépenses, avec Streamlit et Altair. Les opérations viennent de la banque, en lecture seule par [Enable Banking](https://enablebanking.com), ou des exports xlsx du Crédit Agricole. Elles sont enregistrées sur la machine ; Claude peut, en option, classer les marchands.

![Vue d'ensemble : revenus, dépenses, reste du mois et épargne](docs/overview.png)

*Les captures montrent des données fictives.*

| Dépenses | Récurrents | Budgets |
|---|---|---|
| [![Détail des dépenses par catégorie](docs/spending.png)](docs/spending.png) | [![Calendrier des paiements récurrents](docs/recurring.png)](docs/recurring.png) | [![Jauges des plafonds par catégorie](docs/budgets.png)](docs/budgets.png) |

## Fonctionnalités

- **Vue d'ensemble** : revenus, dépenses fixes et variables, reste du mois, épargne et soldes des comptes.
- **Dépenses** : détail par catégorie, recherche par libellé.
- **Récurrents** : abonnements et prélèvements détectés, calendrier et coût annuel.
- **Budgets** : un plafond par catégorie de dépense variable, avec alerte et projection.
- **À classer** : une catégorie choisie vaut pour le même marchand ou créancier, passé et futur, sauf les opérations classées une à une.

## Installation

Il faut [uv](https://docs.astral.sh/uv/). La version de Python et les dépendances sont installées au premier lancement. Le classement par Claude lit sa clé dans le Trousseau de macOS ; le reste n'est pas propre au Mac, mais n'a été essayé que sur macOS.

```sh
git clone https://github.com/antoine-guillouk/spending-dashboard.git
cd spending-dashboard
uv run streamlit run src/spending_dashboard/app.py
```

## Au quotidien : un dossier de prod

Pour modifier le code sans risque pour tes opérations, garde-les dans un second dossier, calé sur la dernière release :

```sh
git worktree add --detach ../spending-dashboard-prod v0.1.0
cd ../spending-dashboard-prod
# Si tu as déjà des données, serveur arrêté : mv ../spending-dashboard/data .
uv run streamlit run src/spending_dashboard/app.py
```

Pour passer à la release suivante, arrête le serveur puis lance `scripts/update_prod.sh` dans ce dossier : il sauvegarde la base dans `data/backups/` avant de changer de version.

Ne supprime pas ce dossier (`git worktree remove` compris) sans avoir copié `data/` : la base et ses sauvegardes partiraient avec.

## Utilisation

1. Connecte ta banque avec **Banques**, ou dépose un export (voir plus bas).
2. Clique **Actualiser** pour récupérer les nouvelles opérations.
3. Dans « À classer », classe une fois les virements et prélèvements. Un virement vers un livret se classe en « Épargne ».

### Connecter une banque

Enable Banking est gratuit pour lire ses propres comptes. Chacun crée sa propre application :

1. Crée un compte sur [enablebanking.com](https://enablebanking.com), puis une application **Production** avec l'adresse de retour `https://localhost:8443/callback`. Le navigateur télécharge une clé `.pem` : garde son nom.
2. Clique « Activate by linking accounts » et lie tes comptes.
3. Dans le dashboard, ouvre **Banques**, dépose la clé, choisis ta banque et suis les étapes.

L'accès dure 180 jours au plus ; le dashboard prévient 14 jours avant la fin. Seuls les comptes de paiement sont accessibles : les livrets n'apparaissent en général pas. Les libellés n'ont été vérifiés que pour le Crédit Agricole. Pour une autre banque, une opération non reconnue se classe à la main, et ses formules s'ajoutent dans [`labels.py`](src/spending_dashboard/labels.py).

### Importer un export du Crédit Agricole

Exporte les opérations de tes comptes en xlsx, dépose le fichier dans `data/inbox/`, créé au premier lancement, puis clique **Actualiser**. Les exports qui se chevauchent ne créent pas de doublons. Commence par plusieurs mois : les récurrents demandent trois mois.

Tu peux connecter la banque après avoir importé des fichiers : l'historique et les catégories sont repris, et les fichiers n'ajoutent alors plus rien à ce compte. Dans l'autre sens, n'importe pas par fichier un compte connecté dès le départ : il compterait deux fois.

Un clic sur un mois dans un graphique mensuel sélectionne ce mois pour toute la page. Dans « Dépenses », un clic sur une catégorie affiche son détail, un second clic revient à toutes les catégories.

Les opérations se cherchent par libellé dans « Dépenses » (mois et catégorie affichés) et dans « À classer » (tous les mois ; coche « Afficher aussi les opérations déjà classées » pour tout parcourir). La colonne « Classé par » distingue tes choix (« Moi ») de ceux du modèle (« Modèle »).

Dans un export, un compte est traité comme un compte courant si son nom commence par « Compte de Dépôt », « Compte Chèque » ou « Compte Courant » ; tout autre compte est traité comme un livret d'épargne.

Les catégories et leurs familles de couleurs se règlent dans [`categories.toml`](categories.toml).

## Classement par Claude (facultatif)

Ajoute ta clé API Anthropic dans le Trousseau (la commande la demande sans l'afficher) :

```sh
security add-generic-password -s spending-dashboard -a anthropic-api-key -w
```

Si la clé passe par une gateway LLM, ajoute aussi son adresse, sinon les appels vont à l'API d'Anthropic :

```sh
security add-generic-password -s spending-dashboard -a gateway-url -w
```

Chaque actualisation envoie alors les marchands de carte encore inconnus, avec les marchands de carte déjà classés et leur catégorie comme exemples : tes corrections, signalées comme telles, guident ainsi les marchands semblables. Un marchand déjà classé garde sa catégorie. Le dashboard affiche avant l'envoi les marchands déjà en attente ; ceux des nouvelles opérations partent dès leur arrivée. Sans clé, tout se classe à la main.

## Confidentialité

- Seuls les noms de marchands des paiements par carte sont envoyés, avec la liste des catégories : ni date, ni montant, ni virement, ni prélèvement. Les marchands de carte déjà classés, même à la main, repartent à chaque envoi avec leur catégorie. Un nom de marchand peut être sensible, par exemple celui d'un médecin. Une gateway, si tu en utilises une, peut journaliser ces noms.
- Les données sont enregistrées dans `data/`, hors git. Une sauvegarde Time Machine les contient.
- Avec une banque connectée, les opérations passent par Enable Banking, qui déclare ne pas les conserver. L'accès est en lecture seule, et le mot de passe de la banque n'est saisi que sur la page de celle-ci.
- La clé d'Enable Banking est un fichier non chiffré dans `data/enable-banking/`, lisible par ton seul compte : active le chiffrement du disque. Pour couper l'accès, révoque-le auprès de ta banque ou d'Enable Banking.
- Le serveur n'écoute que sur `127.0.0.1`.

## Règles de calcul

- Le mois est celui de la date d'opération de la banque.
- Un remboursement réduit sa catégorie. Un crédit non classé n'est compté nulle part.
- Reste du mois = revenus moins dépenses, avant l'épargne.
- Rythme du mois = dépenses variables cumulées jour par jour. Quand une catégorie est choisie, toutes ses dépenses comptent.
- Épargne = versements vers les livrets et opérations classées « Épargne » (assurance vie, PEA dans une autre banque), moins retraits. Ces dernières ne sont pas des dépenses.
- Paiement récurrent = prélèvement vu au moins deux mois, paiement par carte d'une catégorie fixe vu au moins trois mois, ou autre paiement mensuel stable sur trois mois. Seuls ceux encore actifs sont affichés. Coût mensuel = médiane des trois derniers mois payés.
- Fixe = catégories `fixed` de `categories.toml` et tous les prélèvements.

## Développement

Pour travailler sans toucher à tes opérations, génère des données fictives et lance l'application dessus. La variable `SPENDING_DATA` remplace le dossier `data/`.

```sh
uv run python scripts/demo_data.py
SPENDING_DATA=data-demo uv run streamlit run src/spending_dashboard/app.py
```

Vérifications, aussi lancées par la CI à chaque PR :

```sh
uv run pytest
uv run ruff check && uv run ruff format --check
```

Projet écrit avec [Claude Code](https://claude.com/claude-code) ; les consignes données à l'agent sont dans [`AGENTS.md`](AGENTS.md). Licence [MIT](LICENSE).
