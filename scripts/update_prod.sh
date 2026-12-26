#!/bin/sh
# Back up the database, then move this production folder to the latest release tag.
set -eu
cd "$(dirname "$0")/.."

# Production sits on a tag; a folder on a branch is for development.
if git symbolic-ref -q HEAD >/dev/null; then
    echo "Ce dossier est sur une branche : lance ce script dans le dossier de prod." >&2
    exit 1
fi
git fetch --quiet --tags
tag=$(git -c versionsort.suffix=- tag --list 'v*' --sort=-v:refname | head -n 1)
if [ -z "$tag" ]; then
    echo "Aucun tag de version : rien à installer." >&2
    exit 1
fi

if [ -f data/banking.sqlite ]; then
    mkdir -p data/backups
    backup="data/backups/banking-$(date +%Y%m%d-%H%M%S).sqlite"
    sqlite3 data/banking.sqlite ".backup '$backup'"
    echo "Base sauvegardée dans $backup"
else
    echo "Aucune base dans data/ : rien à sauvegarder."
fi

git checkout --quiet --detach "$tag"
echo "Prod sur $tag. Relance le serveur."
