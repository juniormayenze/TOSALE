import os
import psycopg
from psycopg import sql

url = os.environ.get("DATABASE_URL")

if not url:
    raise RuntimeError("DATABASE_URL n'est pas configurée.")

with psycopg.connect(
    url,
    connect_timeout=30,
    sslmode="require"
) as connexion:

    with connexion.cursor() as curseur:
        curseur.execute("""
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'public'
            ORDER BY tablename;
        """)

        tables = curseur.fetchall()

        print("\n===== TABLES POSTGRESQL =====")

        if not tables:
            print("Aucune table trouvée.")

        for (table,) in tables:
            requete = sql.SQL(
                "SELECT COUNT(*) FROM {}"
            ).format(sql.Identifier(table))

            curseur.execute(requete)
            nombre = curseur.fetchone()[0]

            print(f"{table} : {nombre}")

print("\nVérification terminée.")