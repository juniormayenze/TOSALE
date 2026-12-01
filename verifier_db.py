import sqlite3

connexion = sqlite3.connect("instance/tosale.db")

tables = [
    "user",
    "annonce",
    "photo_annonce",
    "favori",
    "notification",
    "message",
    "vue_annonce",
    "contact_annonce"
]

print("\n===== CONTENU DE TOSALE =====\n")

for table in tables:
    resultat = connexion.execute(
        f"SELECT COUNT(*) FROM {table}"
    ).fetchone()[0]

    print(f"{table} : {resultat}")

connexion.close()