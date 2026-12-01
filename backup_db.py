import sqlite3
import os
from datetime import datetime, timedelta

# Chemin de la base de données
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "instance", "tosale.db")

# Dossier des sauvegardes
BACKUP_DIR = os.path.join(BASE_DIR, "backups")
os.makedirs(BACKUP_DIR, exist_ok=True)

def sauvegarder_database():

    if not os.path.exists(DB_PATH):
        print("ERREUR : Base de données introuvable.")
        return

    date_actuelle = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

    fichier_backup = os.path.join(
        BACKUP_DIR,
        f"tosale_backup_{date_actuelle}.db"
    )

    try:
        with sqlite3.connect(DB_PATH) as source:
            with sqlite3.connect(fichier_backup) as destination:
                source.backup(destination)

        print("Sauvegarde réussie :", fichier_backup)

        # Supprimer les sauvegardes de plus de 30 jours
        limite = datetime.now() - timedelta(days=30)

        for fichier in os.listdir(BACKUP_DIR):
            chemin = os.path.join(BACKUP_DIR, fichier)

            if fichier.endswith(".db"):
                date_modification = datetime.fromtimestamp(
                    os.path.getmtime(chemin)
                )

                if date_modification < limite:
                    os.remove(chemin)
                    print("Ancienne sauvegarde supprimée :", fichier)

    except Exception as erreur:
        print("Erreur pendant la sauvegarde :", erreur)


if __name__ == "__main__":
    sauvegarder_database()