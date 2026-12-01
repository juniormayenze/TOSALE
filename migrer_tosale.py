import argparse
import csv
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import Boolean, DateTime, MetaData, create_engine, text

BASE_DIR = Path(__file__).resolve().parent
SQLITE_PATH = BASE_DIR / "instance" / "tosale.db"
BACKUP_DIR = BASE_DIR / "backups"

TABLES = [
    "user", "annonce", "photo_annonce", "favori",
    "notification", "message", "vue_annonce", "contact_annonce"
]

def normaliser_url(url):
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url

def convertir_valeur(valeur, colonne):
    if valeur is None:
        return None
    if isinstance(colonne.type, DateTime) and isinstance(valeur, str):
        valeur = valeur.strip()
        if not valeur:
            return None
        try:
            return datetime.fromisoformat(valeur.replace("Z", "+00:00"))
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
                try:
                    return datetime.strptime(valeur, fmt)
                except ValueError:
                    pass
            raise ValueError(f"Date illisible : {colonne.table.name}.{colonne.name} = {valeur}")
    if isinstance(colonne.type, Boolean):
        return bool(valeur)
    return valeur

def lire_sqlite():
    if not SQLITE_PATH.exists():
        raise FileNotFoundError(f"Base SQLite introuvable : {SQLITE_PATH}")
    connexion = sqlite3.connect(SQLITE_PATH)
    connexion.row_factory = sqlite3.Row
    try:
        return {
            table: [
                dict(row) for row in connexion.execute(
                    f'SELECT * FROM "{table}" ORDER BY id'
                ).fetchall()
            ]
            for table in TABLES
        }
    finally:
        connexion.close()

def verifier_relations(d):
    users = {r["id"] for r in d["user"]}
    annonces = {r["id"] for r in d["annonce"]}
    erreurs = []
    for r in d["annonce"]:
        if r["user_id"] not in users:
            erreurs.append(f'annonce {r["id"]}: utilisateur absent')
    for r in d["photo_annonce"]:
        if r["annonce_id"] not in annonces:
            erreurs.append(f'photo {r["id"]}: annonce absente')
    for r in d["favori"]:
        if r["user_id"] not in users:
            erreurs.append(f'favori {r["id"]}: utilisateur absent')
    for t in ("notification", "vue_annonce", "contact_annonce"):
        for r in d[t]:
            if r.get("annonce_id") is not None and r["annonce_id"] not in annonces:
                erreurs.append(f'{t} {r["id"]}: annonce absente')
    for r in d["notification"]:
        if r["user_id"] not in users:
            erreurs.append(f'notification {r["id"]}: utilisateur absent')
    for r in d["message"]:
        if r["expediteur_id"] not in users or r["destinataire_id"] not in users:
            erreurs.append(f'message {r["id"]}: utilisateur absent')
    for r in d["contact_annonce"]:
        if r["utilisateur_id"] not in users:
            erreurs.append(f'contact {r["id"]}: utilisateur absent')
    return erreurs

def main():
    parser = argparse.ArgumentParser(description="Migration TOSALE SQLite vers PostgreSQL")
    parser.add_argument("--execute", action="store_true", help="Exécuter réellement le transfert")
    args = parser.parse_args()

    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL absente dans PowerShell.")

    donnees = lire_sqlite()
    erreurs = verifier_relations(donnees)
    if erreurs:
        print("ARRÊT : références invalides :")
        for e in erreurs:
            print(" -", e)
        raise SystemExit(1)

    ids_users = {r["id"] for r in donnees["user"]}
    ids_annonces = {r["id"] for r in donnees["annonce"]}
    orphelins = [
        r for r in donnees["favori"]
        if r["user_id"] not in ids_users or r["annonce_id"] not in ids_annonces
    ]
    donnees["favori"] = [r for r in donnees["favori"] if r not in orphelins]

    print("\\n===== APERÇU DE LA MIGRATION TOSALE =====")
    for t in TABLES:
        print(f"{t}: {len(donnees[t])} ligne(s)")
    print(f"Favoris orphelins à archiver : {len(orphelins)}")
    print(f"Total transférable : {sum(len(donnees[t]) for t in TABLES)}")

    engine = create_engine(normaliser_url(url), pool_pre_ping=True)
    metadata = MetaData()
    try:
        metadata.reflect(bind=engine, only=TABLES)
        manquantes = [t for t in TABLES if t not in metadata.tables]
        if manquantes:
            raise RuntimeError(f"Tables PostgreSQL manquantes : {manquantes}")

        with engine.connect() as conn:
            comptes = {
                t: conn.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar_one()
                for t in TABLES
            }

        print("\\n===== ÉTAT POSTGRESQL =====")
        for t, n in comptes.items():
            print(f"{t}: {n} ligne(s)")
        if any(comptes.values()):
            raise RuntimeError("PostgreSQL n'est pas vide. Arrêt pour éviter les doublons.")

        if not args.execute:
            print("\\nCONTRÔLE TERMINÉ : aucune donnée n'a été écrite.")
            print("Si l'aperçu est correct, lance : python migrer_tosale.py --execute")
            return

        if orphelins:
            BACKUP_DIR.mkdir(exist_ok=True)
            archive = BACKUP_DIR / "favoris_orphelins_avant_migration.csv"
            with archive.open("w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=list(orphelins[0].keys()))
                writer.writeheader()
                writer.writerows(orphelins)
            print(f"Favoris orphelins archivés dans : {archive}")

        with engine.begin() as conn:
            for t in TABLES:
                table = metadata.tables[t]
                lignes = donnees[t]
                if not lignes:
                    continue
                source_cols = set(lignes[0])
                dest_cols = {c.name for c in table.columns}
                if source_cols != dest_cols:
                    raise RuntimeError(
                        f"Colonnes différentes pour {t}: "
                        f"SQLite={sorted(source_cols)} / PostgreSQL={sorted(dest_cols)}"
                    )
                valeurs = [
                    {k: convertir_valeur(row[k], table.c[k]) for k in source_cols}
                    for row in lignes
                ]
                conn.execute(table.insert(), valeurs)
                print(f"Transféré : {t} ({len(valeurs)} ligne(s))")

            for t in TABLES:
                sequence_sql = (
                    f'SELECT setval(pg_get_serial_sequence(:table_name, \'id\'), '
                    f'COALESCE((SELECT MAX(id) FROM "{t}"), 1), '
                    f'(SELECT COUNT(*) > 0 FROM "{t}"))'
                )
                conn.execute(text(sequence_sql), {"table_name": t})

        print("\\nMIGRATION TERMINÉE AVEC SUCCÈS.")
        print("Lance ensuite : python verifier_postgres.py")
    finally:
        engine.dispose()

if __name__ == "__main__":
    main()
