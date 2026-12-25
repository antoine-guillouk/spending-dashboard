# banking

Dashboard local de suivi des dépenses, à partir des exports xlsx du Crédit Agricole.

## Utilisation

1. Sur le site du Crédit Agricole, exporte les opérations de tous tes comptes en xlsx. Commence par plusieurs mois : les récurrents demandent trois mois.
2. Dépose le fichier dans `data/inbox/`. Les exports qui se chevauchent ne créent pas de doublons.
3. Lance le dashboard et clique **Importer** :

   ```sh
   uv run streamlit run src/banking/app.py
   ```

4. Dans « À classer », classe une fois les virements et prélèvements.

Un clic sur un mois dans un graphique mensuel sélectionne ce mois pour toute la page. Dans « Dépenses », un clic sur une catégorie affiche son détail, un second clic revient à toutes les catégories.

Les opérations se cherchent par libellé dans « Dépenses » (mois et catégorie affichés) et dans « À classer » (tous les mois ; coche « Afficher aussi les opérations déjà classées » pour tout parcourir). La colonne « Classé par » distingue tes choix (« Moi ») de ceux du modèle (« Modèle ») ; un marchand de carte corrigé avant le 24/12/2026 reste marqué « Modèle ».

## Classement par Claude (facultatif)

Ajoute ta clé API Anthropic dans le Trousseau (la commande la demande sans l'afficher) :

```sh
security add-generic-password -s banking -a anthropic-api-key -w
```

Si la clé passe par une gateway LLM, ajoute aussi son adresse, sinon les appels vont à l'API d'Anthropic :

```sh
security add-generic-password -s banking -a gateway-url -w
```

Chaque import envoie alors les marchands de carte encore inconnus, avec les marchands de carte déjà classés et leur catégorie comme exemples : tes corrections, signalées comme telles, guident ainsi les marchands semblables (celles d'avant le 24/12/2026 partent sans ce signalement). Un marchand déjà classé garde sa catégorie. Le dashboard affiche avant l'envoi les marchands déjà en attente ; ceux d'un nouvel export partent dès son import. Sans clé, tout se classe à la main.

## Confidentialité

- Seuls les noms de marchands des paiements par carte sont envoyés, avec la liste des catégories : ni date, ni montant, ni virement, ni prélèvement. Les marchands de carte déjà classés, même à la main, repartent à chaque envoi avec leur catégorie. Un nom de marchand peut être sensible, par exemple celui d'un médecin. Une gateway, si tu en utilises une, peut journaliser ces noms.
- Les données restent dans `data/`, hors git. Une sauvegarde Time Machine les contient.
- Le serveur n'écoute que sur `127.0.0.1`.

## Règles de calcul

- Le mois est celui de la date d'opération de la banque.
- Un remboursement réduit sa catégorie. Un crédit non classé n'est compté nulle part.
- Reste du mois = revenus moins dépenses, avant l'épargne.
- Rythme du mois = dépenses variables cumulées jour par jour. Quand une catégorie est choisie, toutes ses dépenses comptent.
- Épargne = versements vers les livrets et opérations classées « Épargne » (assurance vie, PEA dans une autre banque), moins retraits. Ces dernières ne sont pas des dépenses.
- Paiement récurrent = prélèvement vu au moins deux mois, paiement par carte d'une catégorie fixe vu au moins trois mois, ou autre paiement mensuel stable sur trois mois. Coût mensuel = médiane des trois derniers mois payés.
- Fixe = catégories `fixed` de `categories.toml` et tous les prélèvements.

## Développement

```sh
uv run pytest
uv run ruff check && uv run ruff format --check
```
