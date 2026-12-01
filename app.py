import os
import uuid
from datetime import datetime, timedelta, timezone
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    abort
)

from flask import jsonify

from flask_login import (
    LoginManager,
    login_user,
    login_required,
    logout_user,
    current_user
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from werkzeug.utils import secure_filename
from werkzeug.exceptions import RequestEntityTooLarge

from sqlalchemy import inspect, text

from config import Config
from models import db, User, Annonce, PhotoAnnonce, Favori, Notification, Message, VueAnnonce, ContactAnnonce


# =====================================
# CONFIGURATION DE TOSALE
# =====================================

app = Flask(__name__)
app.config.from_object(Config)

# Protection contre les attaques CSRF
csrf = CSRFProtect(app)

# Protection contre les tentatives répétées
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    # En production, définir RATELIMIT_STORAGE_URI avec une URL Redis.
    # memory:// convient uniquement au développement ou à un test local.
    storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
)

app.config["UPLOAD_FOLDER"] = os.path.join(
    app.root_path, "static", "uploads"
)

app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

EXTENSIONS_AUTORISEES = {"png", "jpg", "jpeg", "webp"}

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

db.init_app(app)


def extension_autorisee(nom_fichier):
    return (
        "." in nom_fichier
        and nom_fichier.rsplit(".", 1)[1].lower()
        in EXTENSIONS_AUTORISEES
    )


# =====================================
# GESTION DES UTILISATEURS
# =====================================

login_manager = LoginManager()
login_manager.init_app(app)

login_manager.login_view = "connexion"
login_manager.login_message = "Veuillez vous connecter pour continuer."
login_manager.login_message_category = "error"


@login_manager.user_loader
def charger_utilisateur(user_id):
    utilisateur = db.session.get(User, int(user_id))
    # Une session déjà ouverte est également invalidée si le compte est suspendu.
    if utilisateur is not None and not getattr(utilisateur, "actif", True):
        return None
    return utilisateur


# =====================================
# SUIVI DE LA PRESENCE DES UTILISATEURS
# =====================================

@app.before_request
def actualiser_derniere_activite():
    """Actualise la derniere activite de tout utilisateur connecte."""
    if current_user.is_authenticated:
        try:
            current_user.last_seen = datetime.now(timezone.utc)
            db.session.commit()
        except Exception:
            db.session.rollback()


@app.route("/api/presence/<int:user_id>", methods=["GET"])
@login_required
def obtenir_presence(user_id):
    """Retourne le statut public de présence d'un interlocuteur."""
    utilisateur = db.session.get(User, user_id)
    if utilisateur is None:
        return jsonify({"erreur": "Utilisateur introuvable"}), 404

    en_ligne = utilisateur_est_en_ligne(utilisateur)
    derniere_activite = None
    if utilisateur.last_seen:
        date_activite = utilisateur.last_seen
        if date_activite.tzinfo is None:
            date_activite = date_activite.replace(tzinfo=timezone.utc)
        derniere_activite = (
            date_activite.astimezone(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z")
        )
    return jsonify({
        "en_ligne": en_ligne,
        "derniere_activite": derniere_activite
    })


@app.route("/api/presence/ping", methods=["POST"])
@login_required
def actualiser_presence():
    """Point de presence appele periodiquement par le navigateur."""
    try:
        current_user.last_seen = datetime.now(timezone.utc)
        db.session.commit()
        return jsonify({"ok": True})
    except Exception:
        db.session.rollback()
        return jsonify({"ok": False}), 500


def utilisateur_est_en_ligne(utilisateur, delai_minutes=2):
    """Considere un utilisateur en ligne si son activite date de moins de 2 minutes."""
    if not utilisateur or not utilisateur.last_seen:
        return False
    # SQLite et les anciennes colonnes PostgreSQL peuvent renvoyer
    # une date sans fuseau horaire. On l'interprète comme UTC.
    derniere_activite = utilisateur.last_seen
    if derniere_activite.tzinfo is None:
        derniere_activite = derniere_activite.replace(tzinfo=timezone.utc)

    return derniere_activite >= (
        datetime.now(timezone.utc) - timedelta(minutes=delai_minutes)
    )


# =====================================
# NOMBRE DE NOTIFICATIONS NON LUES
# =====================================

@app.context_processor
def inject_notifications_count():

    nombre_notifications = 0

    if current_user.is_authenticated:
        nombre_notifications = Notification.query.filter_by(
            user_id=current_user.id,
            lu=False
        ).count()

    nombre_messages_non_lus = 0

    if current_user.is_authenticated:
        nombre_messages_non_lus = Message.query.filter_by(
            destinataire_id=current_user.id,
            lu=False
        ).count()

    return {
        "nombre_notifications": nombre_notifications,
        "nombre_messages_non_lus": nombre_messages_non_lus
    }


# =====================================
# CREATION DE LA BASE DE DONNEES
# =====================================

with app.app_context():
    # Crée uniquement les tables absentes. Ne supprime aucune table ni donnée.
    db.create_all()

    # Vérifier le type de base pour utiliser des valeurs booléennes compatibles
    # avec SQLite et PostgreSQL.
    dialecte = db.engine.dialect.name
    valeur_vraie = "TRUE" if dialecte == "postgresql" else "1"

    # Migration additive : rôle des utilisateurs.
    colonnes_user = {
        colonne["name"]
        for colonne in inspect(db.engine).get_columns("user")
    }
    if "role" not in colonnes_user:
        with db.engine.begin() as connexion:
            connexion.execute(text(
                "ALTER TABLE user "
                "ADD COLUMN role VARCHAR(20) NOT NULL DEFAULT 'utilisateur'"
            ))

    # Migration additive : date de dernière activité.
    colonnes_user = {
        colonne["name"]
        for colonne in inspect(db.engine).get_columns("user")
    }
    if "last_seen" not in colonnes_user:
        with db.engine.begin() as connexion:
            connexion.execute(text(
                "ALTER TABLE user ADD COLUMN last_seen TIMESTAMP NULL"
            ))

    # Migration additive : statut actif/inactif des comptes.
    colonnes_user = {
        colonne["name"]
        for colonne in inspect(db.engine).get_columns("user")
    }
    if "actif" not in colonnes_user:
        with db.engine.begin() as connexion:
            connexion.execute(text(
                "ALTER TABLE user "
                f"ADD COLUMN actif BOOLEAN NOT NULL DEFAULT {valeur_vraie}"
            ))

    # Migration additive : activation/désactivation des annonces.
    colonnes_annonce = {
        colonne["name"]
        for colonne in inspect(db.engine).get_columns("annonce")
    }
    if "est_active" not in colonnes_annonce:
        with db.engine.begin() as connexion:
            connexion.execute(text(
                "ALTER TABLE annonce "
                f"ADD COLUMN est_active BOOLEAN NOT NULL DEFAULT {valeur_vraie}"
            ))

    # Migration additive : compteur de vues des annonces.
    colonnes_annonce = {
        colonne["name"]
        for colonne in inspect(db.engine).get_columns("annonce")
    }
    if "nombre_vues" not in colonnes_annonce:
        with db.engine.begin() as connexion:
            connexion.execute(text(
                "ALTER TABLE annonce "
                "ADD COLUMN nombre_vues INTEGER NOT NULL DEFAULT 0"
            ))

    # Attribuer le rôle administrateur au compte principal s'il existe.
    compte_admin = User.query.filter(
        db.func.lower(User.email) == "muhelwamayenzejunior@gmail.com"
    ).first()
    if compte_admin and compte_admin.role != "admin":
        compte_admin.role = "admin"
        db.session.commit()




# =====================================
# ESPACE ADMINISTRATEUR TOSALE
# =====================================

@app.route("/admin")
@login_required
def tableau_admin():
    if getattr(current_user, "role", "utilisateur") != "admin":
        abort(403)

    nombre_utilisateurs = User.query.count()
    nombre_annonces = Annonce.query.count()
    nombre_vues = db.session.query(
        db.func.coalesce(db.func.sum(Annonce.nombre_vues), 0)
    ).scalar()
    nombre_favoris = Favori.query.count()
    nombre_messages = Message.query.count()

    utilisateurs = User.query.order_by(
        User.date_creation.desc()
    ).limit(20).all()

    annonces_recentes = Annonce.query.order_by(
        Annonce.date_publication.desc()
    ).limit(20).all()

    return render_template(
        "admin_dashboard.html",
        nombre_utilisateurs=nombre_utilisateurs,
        nombre_annonces=nombre_annonces,
        nombre_vues=int(nombre_vues or 0),
        nombre_favoris=nombre_favoris,
        nombre_messages=nombre_messages,
        utilisateurs=utilisateurs,
        annonces_recentes=annonces_recentes
    )




# =====================================
# OUTILS DE SECURITE ADMINISTRATEUR
# =====================================

def verifier_admin():
    if not current_user.is_authenticated:
        return redirect(url_for("connexion"))
    if getattr(current_user, "role", "utilisateur") != "admin":
        abort(403)
    return None


# =====================================
# GESTION ADMINISTRATEUR DES UTILISATEURS
# =====================================

@app.route("/admin/utilisateurs")
@login_required
def admin_utilisateurs():
    refus = verifier_admin()
    if refus:
        return refus

    recherche = request.args.get("q", "").strip()
    requete = User.query

    if recherche:
        terme = f"%{recherche}%"
        requete = requete.filter(
            db.or_(
                User.nom.ilike(terme),
                User.email.ilike(terme),
                User.telephone.ilike(terme)
            )
        )

    utilisateurs = requete.order_by(User.date_creation.desc()).all()
    return render_template(
        "admin_utilisateurs.html",
        utilisateurs=utilisateurs,
        recherche=recherche,
        email_admin="muhelwamayenzejunior@gmail.com"
    )


@app.route("/admin/utilisateur/<int:user_id>/basculer-statut", methods=["POST"])
@login_required
def admin_basculer_utilisateur(user_id):
    refus = verifier_admin()
    if refus:
        return refus

    utilisateur = db.session.get(User, user_id)
    if utilisateur is None:
        abort(404)

    if utilisateur.id == current_user.id or (
        (utilisateur.email or "").lower() == "muhelwamayenzejunior@gmail.com"
    ):
        flash("Le compte administrateur principal est protégé.", "error")
        return redirect(url_for("admin_utilisateurs"))

    utilisateur.actif = not bool(utilisateur.actif)
    try:
        db.session.commit()
        etat = "réactivé" if utilisateur.actif else "suspendu"
        flash(f"Le compte de {utilisateur.nom} a été {etat}.", "success")
    except Exception:
        db.session.rollback()
        flash("Impossible de modifier le statut de ce compte.", "error")

    return redirect(url_for("admin_utilisateurs"))


# =====================================
# GESTION ADMINISTRATEUR DES ANNONCES
# =====================================

@app.route("/admin/annonces")
@login_required
def admin_annonces():
    refus = verifier_admin()
    if refus:
        return refus

    recherche = request.args.get("q", "").strip()
    requete = Annonce.query

    if recherche:
        terme = f"%{recherche}%"
        requete = requete.filter(
            db.or_(
                Annonce.titre.ilike(terme),
                Annonce.categorie.ilike(terme),
                Annonce.ville.ilike(terme),
                Annonce.telephone.ilike(terme)
            )
        )

    annonces = requete.order_by(Annonce.date_publication.desc()).all()
    return render_template(
        "admin_annonces.html",
        annonces=annonces,
        recherche=recherche
    )


@app.route("/admin/annonce/<int:annonce_id>/basculer-statut", methods=["POST"])
@login_required
def admin_basculer_annonce(annonce_id):
    refus = verifier_admin()
    if refus:
        return refus

    annonce = db.session.get(Annonce, annonce_id)
    if annonce is None:
        abort(404)

    annonce.est_active = not bool(annonce.est_active)
    try:
        db.session.commit()
        etat = "réactivée" if annonce.est_active else "désactivée"
        flash(f"L'annonce « {annonce.titre} » a été {etat}.", "success")
    except Exception:
        db.session.rollback()
        flash("Impossible de modifier le statut de cette annonce.", "error")

    return redirect(url_for("admin_annonces"))


@app.route("/admin/annonce/<int:annonce_id>/supprimer", methods=["POST"])
@login_required
def admin_supprimer_annonce(annonce_id):
    refus = verifier_admin()
    if refus:
        return refus

    annonce = db.session.get(Annonce, annonce_id)
    if annonce is None:
        abort(404)

    photos_a_supprimer = [
        os.path.join(app.config["UPLOAD_FOLDER"], photo.nom_fichier)
        for photo in annonce.photos
    ]

    try:
        # Nettoyer les tables liées avant de supprimer l'annonce.
        Favori.query.filter_by(annonce_id=annonce.id).delete(
            synchronize_session=False
        )
        Notification.query.filter_by(annonce_id=annonce.id).delete(
            synchronize_session=False
        )
        VueAnnonce.query.filter_by(annonce_id=annonce.id).delete(
            synchronize_session=False
        )
        ContactAnnonce.query.filter_by(annonce_id=annonce.id).delete(
            synchronize_session=False
        )

        db.session.delete(annonce)
        db.session.commit()

        for chemin in photos_a_supprimer:
            if os.path.isfile(chemin):
                os.remove(chemin)

        flash("L'annonce a été supprimée définitivement.", "success")
    except Exception:
        db.session.rollback()
        flash("Erreur : l'annonce n'a pas pu être supprimée.", "error")

    return redirect(url_for("admin_annonces"))


# =====================================
# PAGE D'ACCUEIL ET RECHERCHE AVANCÉE
# =====================================

@app.route("/")
def accueil():

    recherche = request.args.get("q", "").strip()
    ville = request.args.get("ville", "").strip()
    categorie = request.args.get("categorie", "").strip()

    prix_min_saisi = request.args.get("prix_min", "").strip()
    prix_max_saisi = request.args.get("prix_max", "").strip()

    tri = request.args.get("tri", "recent")

    requete = Annonce.query.filter_by(est_active=True)

    # RECHERCHE PAR MOT-CLÉ
    if recherche:
        requete = requete.filter(
            db.or_(
                Annonce.titre.ilike(f"%{recherche}%"),
                Annonce.description.ilike(f"%{recherche}%"),
                Annonce.categorie.ilike(f"%{recherche}%")
            )
        )

    # FILTRE PAR VILLE
    if ville:
        requete = requete.filter_by(ville=ville)

    # FILTRE PAR CATÉGORIE
    if categorie:
        requete = requete.filter_by(categorie=categorie)

    # PRIX MINIMUM
    try:
        if prix_min_saisi:
            prix_min = float(prix_min_saisi)

            if prix_min < 0:
                raise ValueError

            requete = requete.filter(
                Annonce.prix >= prix_min
            )

    except ValueError:
        flash("Le prix minimum est invalide.", "error")

    # PRIX MAXIMUM
    try:
        if prix_max_saisi:
            prix_max = float(prix_max_saisi)

            if prix_max < 0:
                raise ValueError

            requete = requete.filter(
                Annonce.prix <= prix_max
            )

    except ValueError:
        flash("Le prix maximum est invalide.", "error")

    # TRI DES ANNONCES
    if tri == "prix_croissant":
        requete = requete.order_by(
            Annonce.prix.is_(None).asc(),
            Annonce.prix.asc()
        )
    elif tri == "prix_decroissant":
        requete = requete.order_by(
            Annonce.prix.is_(None).asc(),
            Annonce.prix.desc()
        )
    else:
        tri = "recent"
        requete = requete.order_by(
            Annonce.date_publication.desc()
        )

    # PAGINATION : 12 annonces par page
    page = request.args.get("page", 1, type=int)
    pagination = requete.paginate(
        page=page,
        per_page=12,
        error_out=False
    )
    annonces = pagination.items

    # CONSERVER LES FILTRES LORS DU CHANGEMENT DE PAGE
    parametres_recherche = request.args.to_dict()
    parametres_recherche.pop("page", None)

    # FAVORIS DE L'UTILISATEUR CONNECTÉ
    favoris_ids = set()
    if current_user.is_authenticated:
        favoris = Favori.query.filter_by(
            user_id=current_user.id
        ).all()
        favoris_ids = {
            favori.annonce_id
            for favori in favoris
        }

    # NOMBRE DE FAVORIS PAR ANNONCE
    favoris_counts = dict(
        db.session.query(
            Favori.annonce_id,
            db.func.count(Favori.id)
        ).group_by(
            Favori.annonce_id
        ).all()
    )

    return render_template(
        "index.html",
        annonces=annonces,
        recherche=recherche,
        ville_selectionnee=ville,
        categorie_selectionnee=categorie,
        prix_min_saisi=prix_min_saisi,
        prix_max_saisi=prix_max_saisi,
        tri_selectionne=tri,
        favoris_ids=favoris_ids,
        favoris_counts=favoris_counts,
        pagination=pagination,
        parametres_recherche=parametres_recherche
    )


# =====================================
# INSCRIPTION
# =====================================

@app.route("/inscription", methods=["GET", "POST"])
def inscription():

    if current_user.is_authenticated:
        return redirect(url_for("espace_personnel"))

    if request.method == "POST":

        nom = request.form.get("nom", "").strip()
        email = request.form.get("email", "").strip().lower()
        telephone = request.form.get("telephone", "").strip()
        password = request.form.get("password", "")

        if not nom or not email or not telephone or not password:
            flash("Veuillez remplir tous les champs.", "error")
            return redirect(url_for("inscription"))

        if len(password) < 8:
            flash(
                "Le mot de passe doit contenir au moins 8 caractères.",
                "error"
            )
            return redirect(url_for("inscription"))

        utilisateur_existant = User.query.filter_by(
            email=email
        ).first()

        if utilisateur_existant:
            flash(
                "Cette adresse e-mail possède déjà un compte.",
                "error"
            )
            return redirect(url_for("inscription"))

        mot_de_passe_securise = generate_password_hash(password)

        nouvel_utilisateur = User(
            nom=nom,
            email=email,
            telephone=telephone,
            password=mot_de_passe_securise
        )

        try:
            db.session.add(nouvel_utilisateur)
            db.session.commit()

            login_user(nouvel_utilisateur)

            flash(
                "Bienvenue sur TOSALE ! Votre compte a été créé.",
                "success"
            )

            return redirect(url_for("espace_personnel"))

        except Exception:
            db.session.rollback()

            flash(
                "Une erreur est survenue. Veuillez réessayer.",
                "error"
            )

    return render_template("register.html")


# =====================================
# CONNEXION
# =====================================

@app.route("/connexion", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def connexion():

    if current_user.is_authenticated:
        return redirect(url_for("espace_personnel"))

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        utilisateur = User.query.filter_by(email=email).first()

        if utilisateur and check_password_hash(
            utilisateur.password,
            password
        ):

            if not utilisateur.actif:
                flash(
                    "Votre compte est temporairement suspendu. "
                    "Veuillez contacter l'administration TOSALE.",
                    "error"
                )
                return render_template("login.html")

            login_user(utilisateur)

            flash(
                "Connexion réussie. Bienvenue sur TOSALE !",
                "success"
            )

            return redirect(url_for("espace_personnel"))

        flash(
            "Adresse e-mail ou mot de passe incorrect.",
            "error"
        )

    return render_template("login.html")


# =====================================
# ESPACE PERSONNEL
# =====================================

@app.route("/mon-espace")
@login_required
def espace_personnel():

    # 1. Récupérer les annonces du vendeur
    mes_annonces = Annonce.query.filter_by(
        user_id=current_user.id
    ).order_by(
        Annonce.date_publication.desc()
    ).all()

    # 2. Nombre de favoris enregistrés par le vendeur
    nombre_favoris = Favori.query.filter_by(
        user_id=current_user.id
    ).count()

    # 3. Messages non lus
    messages_non_lus = Message.query.filter_by(
        destinataire_id=current_user.id,
        lu=False
    ).count()

    # 4. Notifications non lues
    notifications_non_lues = Notification.query.filter_by(
        user_id=current_user.id,
        lu=False
    ).count()

    # 5. Nombre total de vues sur les annonces du vendeur
    total_vues = sum(
        annonce.nombre_vues or 0
        for annonce in mes_annonces
    )

    # 6. Nombre total de favoris reçus sur ses annonces
    favoris_recus = Favori.query.join(
        Annonce,
        Favori.annonce_id == Annonce.id
    ).filter(
        Annonce.user_id == current_user.id
    ).count()

    # 7. Nombre total de messages reçus
    messages_recus = Message.query.filter_by(
        destinataire_id=current_user.id
    ).count()

    # 8. Annonce la plus consultée
    annonce_plus_vue = max(
        mes_annonces,
        key=lambda annonce: annonce.nombre_vues or 0,
        default=None
    )

    # 9. Nombre de favoris pour chaque annonce
    favoris_par_annonce = dict(
        db.session.query(
            Favori.annonce_id,
            db.func.count(Favori.id)
        ).join(
            Annonce,
            Favori.annonce_id == Annonce.id
        ).filter(
            Annonce.user_id == current_user.id
        ).group_by(
            Favori.annonce_id
        ).all()
    )

    # 10. Période d'analyse : 7 ou 30 jours
    periode = request.args.get("periode", "7")
    if periode not in ("7", "30"):
        periode = "7"

    nombre_jours = int(periode)
    aujourd_hui = datetime.now(timezone.utc).date()
    dates_graphique = [
        aujourd_hui - timedelta(days=decalage)
        for decalage in range(nombre_jours - 1, -1, -1)
    ]
    date_debut = datetime.combine(dates_graphique[0], datetime.min.time())

    # Vues quotidiennes des annonces du vendeur
    vues_par_jour = dict(
        db.session.query(
            db.func.date(VueAnnonce.date_vue),
            db.func.count(VueAnnonce.id)
        ).join(
            Annonce,
            VueAnnonce.annonce_id == Annonce.id
        ).filter(
            Annonce.user_id == current_user.id,
            VueAnnonce.date_vue >= date_debut
        ).group_by(
            db.func.date(VueAnnonce.date_vue)
        ).all()
    )

    # Favoris quotidiens reçus sur les annonces du vendeur
    favoris_par_jour = dict(
        db.session.query(
            db.func.date(Favori.date_ajout),
            db.func.count(Favori.id)
        ).join(
            Annonce,
            Favori.annonce_id == Annonce.id
        ).filter(
            Annonce.user_id == current_user.id,
            Favori.date_ajout >= date_debut
        ).group_by(
            db.func.date(Favori.date_ajout)
        ).all()
    )

    labels_performances = [
        date.strftime("%d/%m")
        for date in dates_graphique
    ]
    donnees_vues = [
        int(vues_par_jour.get(date.isoformat(), 0) or 0)
        for date in dates_graphique
    ]
    donnees_favoris = [
        int(favoris_par_jour.get(date.isoformat(), 0) or 0)
        for date in dates_graphique
    ]

    # 11. Statistiques détaillées pour chaque annonce
    vues_periode_par_annonce = dict(
        db.session.query(
            VueAnnonce.annonce_id,
            db.func.count(VueAnnonce.id)
        ).join(
            Annonce,
            VueAnnonce.annonce_id == Annonce.id
        ).filter(
            Annonce.user_id == current_user.id,
            VueAnnonce.date_vue >= date_debut
        ).group_by(VueAnnonce.annonce_id).all()
    )

    favoris_periode_par_annonce = dict(
        db.session.query(
            Favori.annonce_id,
            db.func.count(Favori.id)
        ).join(
            Annonce,
            Favori.annonce_id == Annonce.id
        ).filter(
            Annonce.user_id == current_user.id,
            Favori.date_ajout >= date_debut
        ).group_by(Favori.annonce_id).all()
    )

    contacts_periode_par_annonce = dict(
        db.session.query(
            ContactAnnonce.annonce_id,
            db.func.count(ContactAnnonce.id)
        ).join(
            Annonce,
            ContactAnnonce.annonce_id == Annonce.id
        ).filter(
            Annonce.user_id == current_user.id,
            ContactAnnonce.date_contact >= date_debut
        ).group_by(ContactAnnonce.annonce_id).all()
    )

    statistiques_annonces = []
    for annonce in mes_annonces:
        vues_periode = int(vues_periode_par_annonce.get(annonce.id, 0) or 0)
        favoris_periode = int(favoris_periode_par_annonce.get(annonce.id, 0) or 0)
        contacts_periode = int(contacts_periode_par_annonce.get(annonce.id, 0) or 0)
        interactions = favoris_periode + contacts_periode
        taux_conversion = (
            round((interactions / vues_periode) * 100, 1)
            if vues_periode > 0 else None
        )
        statistiques_annonces.append({
            "annonce": annonce,
            "vues": vues_periode,
            "favoris": favoris_periode,
            "contacts": contacts_periode,
            "interactions": interactions,
            "conversion": taux_conversion
        })

    statistiques_annonces.sort(
        key=lambda ligne: (
            ligne["interactions"],
            ligne["vues"],
            ligne["annonce"].nombre_vues or 0
        ),
        reverse=True
    )

    vues_periode_total = sum(donnees_vues)
    favoris_periode_total = sum(donnees_favoris)
    contacts_periode_total = sum(contacts_periode_par_annonce.values())
    interactions_periode_total = favoris_periode_total + contacts_periode_total
    taux_conversion_global = (
        round((interactions_periode_total / vues_periode_total) * 100, 1)
        if vues_periode_total > 0 else None
    )

    return render_template(
        "dashboard.html",
        utilisateur=current_user,
        annonces=mes_annonces,
        nombre_favoris=nombre_favoris,
        messages_non_lus=messages_non_lus,
        notifications_non_lues=notifications_non_lues,
        total_vues=total_vues,
        favoris_recus=favoris_recus,
        messages_recus=messages_recus,
        annonce_plus_vue=annonce_plus_vue,
        favoris_par_annonce=favoris_par_annonce,
        labels_performances=labels_performances,
        donnees_vues=donnees_vues,
        donnees_favoris=donnees_favoris,
        periode=periode,
        nombre_jours=nombre_jours,
        vues_periode_total=vues_periode_total,
        favoris_periode_total=favoris_periode_total,
        contacts_periode_total=contacts_periode_total,
        taux_conversion_global=taux_conversion_global,
        statistiques_annonces=statistiques_annonces
    )


# =====================================
# DECONNEXION
# =====================================

@app.route("/deconnexion")
@login_required
def deconnexion():

    logout_user()

    flash(
        "Vous êtes déconnecté de TOSALE.",
        "success"
    )

    return redirect(url_for("accueil"))


# =====================================
# PUBLICATION D'UNE ANNONCE
# =====================================

@app.route("/publier", methods=["GET", "POST"])
@login_required
def publier_annonce():

    if request.method == "POST":

        titre = request.form.get("titre", "").strip()
        description = request.form.get("description", "").strip()
        categorie = request.form.get("categorie", "").strip()
        ville = request.form.get("ville", "").strip()
        telephone = request.form.get("telephone", "").strip()
        prix_saisi = request.form.get("prix", "").strip()

        fichiers = request.files.getlist("photos")

        # VERIFICATION DES CHAMPS OBLIGATOIRES
        if not titre or not description or not categorie or not ville or not telephone:

            flash(
                "Veuillez remplir tous les champs obligatoires.",
                "error"
            )

            return redirect(url_for("publier_annonce"))

        # VERIFICATION DU PRIX
        try:
            prix = float(prix_saisi) if prix_saisi else None

            if prix is not None and prix < 0:
                raise ValueError

        except ValueError:

            flash(
                "Veuillez saisir un prix valide.",
                "error"
            )

            return redirect(url_for("publier_annonce"))

        # SELECTION DES FICHIERS ENVOYES
        fichiers_valides = [
            fichier for fichier in fichiers
            if fichier and fichier.filename.strip()
        ]

        # VERIFICATION DES EXTENSIONS
        for fichier in fichiers_valides:

            nom_original = secure_filename(fichier.filename)

            if not extension_autorisee(nom_original):

                flash(
                    "Format de photo non autorisé. "
                    "Utilisez JPG, JPEG, PNG ou WEBP.",
                    "error"
                )

                return redirect(url_for("publier_annonce"))

        fichiers_enregistres = []

        try:

            # CREATION DE L'ANNONCE
            nouvelle_annonce = Annonce(
                titre=titre,
                description=description,
                categorie=categorie,
                prix=prix,
                ville=ville,
                telephone=telephone,
                user_id=current_user.id
            )

            db.session.add(nouvelle_annonce)
            db.session.flush()

            # ENREGISTREMENT DES PHOTOS
            for fichier in fichiers_valides:

                nom_original = secure_filename(fichier.filename)

                extension = nom_original.rsplit(".", 1)[1].lower()

                nom_unique = f"{uuid.uuid4().hex}.{extension}"

                chemin = os.path.join(
                    app.config["UPLOAD_FOLDER"],
                    nom_unique
                )

                fichier.save(chemin)

                fichiers_enregistres.append(chemin)

                nouvelle_photo = PhotoAnnonce(
                    nom_fichier=nom_unique,
                    annonce_id=nouvelle_annonce.id
                )

                db.session.add(nouvelle_photo)

            db.session.commit()

            flash(
                "Votre annonce a été publiée avec succès !",
                "success"
            )

            return redirect(url_for("accueil"))

        except Exception:

            db.session.rollback()

            # SUPPRESSION DES FICHIERS EN CAS D'ERREUR
            for chemin in fichiers_enregistres:

                if os.path.exists(chemin):
                    os.remove(chemin)

            flash(
                "Erreur lors de la publication. Veuillez réessayer.",
                "error"
            )

    return render_template("publier.html")


# ==========================================
# MODIFICATION D'UNE ANNONCE
# ==========================================

@app.route("/modifier-annonce/<int:annonce_id>", methods=["GET", "POST"])
@login_required
def modifier_annonce(annonce_id):

    annonce = Annonce.query.filter_by(
        id=annonce_id,
        user_id=current_user.id
    ).first_or_404()

    if request.method == "POST":

        titre = request.form.get("titre", "").strip()
        description = request.form.get("description", "").strip()
        categorie = request.form.get("categorie", "").strip()
        ville = request.form.get("ville", "").strip()
        telephone = request.form.get("telephone", "").strip()
        prix_saisi = request.form.get("prix", "").strip()

        fichiers = request.files.getlist("photos")

        # VERIFICATION DES CHAMPS OBLIGATOIRES
        if not titre or not description or not categorie or not ville or not telephone:

            flash(
                "Veuillez remplir tous les champs obligatoires.",
                "error"
            )

            return redirect(url_for(
                "modifier_annonce",
                annonce_id=annonce.id
            ))

        # VERIFICATION DU PRIX
        try:

            prix = float(prix_saisi) if prix_saisi else None

            if prix is not None and prix < 0:
                raise ValueError

        except ValueError:

            flash(
                "Veuillez saisir un prix valide.",
                "error"
            )

            return redirect(url_for(
                "modifier_annonce",
                annonce_id=annonce.id
            ))

        # VERIFICATION DES PHOTOS
        fichiers_valides = [
            fichier for fichier in fichiers
            if fichier and fichier.filename.strip()
        ]

        for fichier in fichiers_valides:

            nom_original = secure_filename(fichier.filename)

            if not extension_autorisee(nom_original):

                flash(
                    "Format de photo non autorisé. "
                    "Utilisez JPG, JPEG, PNG ou WEBP.",
                    "error"
                )

                return redirect(url_for(
                    "modifier_annonce",
                    annonce_id=annonce.id
                ))

        fichiers_enregistres = []

        try:

            # MISE A JOUR DES INFORMATIONS
            annonce.titre = titre
            annonce.description = description
            annonce.categorie = categorie
            annonce.ville = ville
            annonce.telephone = telephone
            annonce.prix = prix

            # AJOUT DES NOUVELLES PHOTOS
            for fichier in fichiers_valides:

                nom_original = secure_filename(fichier.filename)

                extension = nom_original.rsplit(".", 1)[1].lower()

                nom_unique = f"{uuid.uuid4().hex}.{extension}"

                chemin = os.path.join(
                    app.config["UPLOAD_FOLDER"],
                    nom_unique
                )

                fichier.save(chemin)

                fichiers_enregistres.append(chemin)

                nouvelle_photo = PhotoAnnonce(
                    nom_fichier=nom_unique,
                    annonce_id=annonce.id
                )

                db.session.add(nouvelle_photo)

            db.session.commit()

            flash(
                "Votre annonce a été modifiée avec succès !",
                "success"
            )

            return redirect(url_for("espace_personnel"))

        except Exception:

            db.session.rollback()

            # NETTOYAGE DES NOUVELLES PHOTOS EN CAS D'ERREUR
            for chemin in fichiers_enregistres:

                if os.path.exists(chemin):
                    os.remove(chemin)

            flash(
                "Erreur lors de la modification. Veuillez réessayer.",
                "error"
            )

    return render_template(
        "modifier_annonce.html",
        annonce=annonce
    )


# ==========================================
# SUPPRESSION D'UNE ANNONCE
# ==========================================

@app.route("/supprimer-annonce/<int:annonce_id>", methods=["POST"])
@login_required
def supprimer_annonce(annonce_id):

    annonce = Annonce.query.filter_by(
        id=annonce_id,
        user_id=current_user.id
    ).first_or_404()

    # RECUPERATION DES PHOTOS AVANT SUPPRESSION
    photos_a_supprimer = [
        os.path.join(app.config["UPLOAD_FOLDER"], photo.nom_fichier)
        for photo in annonce.photos
    ]

    try:

        db.session.delete(annonce)
        db.session.commit()

        # SUPPRESSION DES FICHIERS PHYSIQUES
        for chemin in photos_a_supprimer:

            if os.path.isfile(chemin):
                os.remove(chemin)

        flash(
            "Votre annonce a été supprimée avec succès !",
            "success"
        )

    except Exception:

        db.session.rollback()

        flash(
            "Erreur lors de la suppression de votre annonce.",
            "error"
        )

    return redirect(url_for("espace_personnel"))


# =====================================
# PAGE DETAIL D'UNE ANNONCE
# =====================================

@app.route("/annonce/<int:annonce_id>")
def detail_annonce(annonce_id):

    annonce = db.session.get(Annonce, annonce_id)

    if annonce is None:
        flash("Cette annonce n'existe pas.", "error")
        return redirect(url_for("accueil"))

    if (
        not annonce.est_active
        and (
            not current_user.is_authenticated
            or (
                current_user.id != annonce.user_id
                and getattr(current_user, "role", "utilisateur") != "admin"
            )
        )
    ):
        abort(404)

    # Compter et historiser les visites, sauf celles du propriétaire.
    if not current_user.is_authenticated or current_user.id != annonce.user_id:
        try:
            annonce.nombre_vues = (annonce.nombre_vues or 0) + 1
            db.session.add(VueAnnonce(annonce_id=annonce.id))
            db.session.commit()
        except Exception:
            db.session.rollback()

    return render_template(
        "detail.html",
        annonce=annonce
    )


# =====================================
# SUPPRESSION D'UNE PHOTO
# =====================================

@app.route("/supprimer-photo/<int:photo_id>", methods=["POST"])
@login_required
def supprimer_photo(photo_id):

    photo = PhotoAnnonce.query.join(Annonce).filter(
        PhotoAnnonce.id == photo_id,
        Annonce.user_id == current_user.id
    ).first_or_404()

    annonce_id = photo.annonce_id

    chemin = os.path.join(
        app.config["UPLOAD_FOLDER"],
        photo.nom_fichier
    )

    try:

        db.session.delete(photo)
        db.session.commit()

        if os.path.isfile(chemin):
            os.remove(chemin)

        flash(
            "Photo supprimée avec succès !",
            "success"
        )

    except Exception:

        db.session.rollback()

        flash(
            "Erreur lors de la suppression de la photo.",
            "error"
        )

    return redirect(url_for(
        "modifier_annonce",
        annonce_id=annonce_id
    ))


# =====================================
# GESTION DES FAVORIS ET NOTIFICATIONS
# =====================================

@app.route("/favori/<int:annonce_id>", methods=["POST"])
@login_required
def ajouter_favori(annonce_id):

    annonce = Annonce.query.get_or_404(annonce_id)

    favori = Favori.query.filter_by(
        user_id=current_user.id,
        annonce_id=annonce.id
    ).first()

    # RETIRER DES FAVORIS
    if favori:

        db.session.delete(favori)
        db.session.commit()

        flash(
            "Annonce retirée de vos favoris.",
            "success"
        )

    # AJOUTER AUX FAVORIS
    else:

        if annonce.user_id == current_user.id:

            flash(
                "Vous ne pouvez pas ajouter votre propre annonce aux favoris.",
                "error"
            )

        else:

            try:

                nouveau_favori = Favori(
                    user_id=current_user.id,
                    annonce_id=annonce.id
                )

                db.session.add(nouveau_favori)

                # CREER UNE NOTIFICATION POUR LE VENDEUR
                nouvelle_notification = Notification(
                    user_id=annonce.user_id,
                    annonce_id=annonce.id,
                    message=(
                        f"Votre annonce '{annonce.titre}' "
                        f"vient d'intéresser une nouvelle personne."
                    )
                )

                db.session.add(nouvelle_notification)

                db.session.commit()

                flash(
                    "Annonce ajoutée aux favoris ! ❤️",
                    "success"
                )

            except Exception:

                db.session.rollback()

                flash(
                    "Une erreur est survenue. Veuillez réessayer.",
                    "error"
                )

    return redirect(
        request.referrer or url_for("accueil")
    )


# =====================================
# PAGE MES FAVORIS
# =====================================

@app.route("/mes-favoris")
@login_required
def mes_favoris():

    favoris = Favori.query.filter_by(
        user_id=current_user.id
    ).order_by(
        Favori.date_ajout.desc()
    ).all()

    annonces_favorites = [
        favori.annonce
        for favori in favoris
        if favori.annonce is not None
    ]

    return render_template(
        "favoris.html",
        annonces_favorites=annonces_favorites
    )


# =====================================
# MES NOTIFICATIONS
# =====================================

@app.route("/mes-notifications")
@login_required
def mes_notifications():

    notifications = Notification.query.filter_by(
        user_id=current_user.id
    ).order_by(
        Notification.date_creation.desc()
    ).all()

    nombre_non_lues = Notification.query.filter_by(
        user_id=current_user.id,
        lu=False
    ).count()

    return render_template(
        "notifications.html",
        notifications=notifications,
        nombre_non_lues=nombre_non_lues
    )


# =====================================
# OUVRIR ET MARQUER UNE NOTIFICATION
# =====================================

@app.route("/notification/<int:notification_id>/ouvrir")
@login_required
def ouvrir_notification(notification_id):

    notification = Notification.query.filter_by(
        id=notification_id,
        user_id=current_user.id
    ).first_or_404()

    notification.lu = True
    db.session.commit()

    if notification.annonce_id:
        return redirect(
            url_for(
                "detail_annonce",
                annonce_id=notification.annonce_id
            )
        )

    return redirect(url_for("mes_notifications"))


# =====================================
# MARQUER TOUTES LES NOTIFICATIONS COMME LUES
# =====================================

@app.route("/notifications/tout-marquer-lues", methods=["POST"])
@login_required
def tout_marquer_comme_lu():

    Notification.query.filter_by(
        user_id=current_user.id,
        lu=False
    ).update({"lu": True})

    db.session.commit()

    flash("Toutes vos notifications ont été marquées comme lues.", "success")

    return redirect(url_for("mes_notifications"))




# =====================================
# MESSAGERIE INTERNE
# =====================================

@app.route("/messagerie")
@login_required
def messagerie():
    """Affiche les conversations de l'utilisateur connecté."""

    messages = Message.query.filter(
        db.or_(
            Message.expediteur_id == current_user.id,
            Message.destinataire_id == current_user.id
        )
    ).order_by(Message.date_envoi.desc()).all()

    # Une seule entrée par interlocuteur, avec le dernier message.
    conversations_par_utilisateur = {}

    for message in messages:
        if message.expediteur_id == current_user.id:
            interlocuteur_id = message.destinataire_id
        else:
            interlocuteur_id = message.expediteur_id

        if interlocuteur_id not in conversations_par_utilisateur:
            interlocuteur = db.session.get(User, interlocuteur_id)
            if interlocuteur is not None:
                non_lus = Message.query.filter_by(
                    expediteur_id=interlocuteur_id,
                    destinataire_id=current_user.id,
                    lu=False
                ).count()

                conversations_par_utilisateur[interlocuteur_id] = {
                    "utilisateur": interlocuteur,
                    "dernier_message": message,
                    "nombre_non_lus": non_lus
                }

    conversations = list(conversations_par_utilisateur.values())

    return render_template(
        "messagerie.html",
        conversations=conversations
    )


@app.route("/conversation/<int:user_id>", methods=["GET"])
@login_required
def conversation(user_id):
    """Ouvre la conversation avec un autre utilisateur."""

    if user_id == current_user.id:
        flash("Vous ne pouvez pas ouvrir une conversation avec vous-même.", "error")
        return redirect(url_for("messagerie"))

    interlocuteur = db.session.get(User, user_id)

    if interlocuteur is None:
        flash("Cet utilisateur n'existe pas.", "error")
        return redirect(url_for("messagerie"))

    # Marquer d'abord comme lus les messages reçus de cet interlocuteur.
    # On le fait AVANT de charger la liste pour que les coches bleues
    # apparaissent immédiatement dans le modèle HTML.
    Message.query.filter_by(
        expediteur_id=interlocuteur.id,
        destinataire_id=current_user.id,
        lu=False
    ).update({"lu": True}, synchronize_session="fetch")

    db.session.commit()

    # Charger ensuite les messages avec leur état lu/non lu à jour.
    messages = Message.query.filter(
        db.or_(
            db.and_(
                Message.expediteur_id == current_user.id,
                Message.destinataire_id == interlocuteur.id
            ),
            db.and_(
                Message.expediteur_id == interlocuteur.id,
                Message.destinataire_id == current_user.id
            )
        )
    ).order_by(Message.date_envoi.asc()).all()

    return render_template(
        "conversation.html",
        interlocuteur=interlocuteur,
        messages=messages,
        interlocuteur_en_ligne=utilisateur_est_en_ligne(interlocuteur),
        interlocuteur_derniere_activite=interlocuteur.last_seen
    )


@app.route("/conversation/<int:user_id>/envoyer", methods=["POST"])
@login_required
def envoyer_message(user_id):
    """Envoie un message à un autre utilisateur."""

    if user_id == current_user.id:
        flash("Vous ne pouvez pas vous envoyer un message.", "error")
        return redirect(url_for("messagerie"))

    destinataire = db.session.get(User, user_id)

    if destinataire is None:
        flash("Le destinataire demandé n'existe pas.", "error")
        return redirect(url_for("messagerie"))

    contenu = request.form.get("contenu", "").strip()

    if not contenu:
        flash("Votre message ne peut pas être vide.", "error")
        return redirect(url_for("conversation", user_id=user_id))

    if len(contenu) > 5000:
        flash("Votre message est trop long (maximum 5 000 caractères).", "error")
        return redirect(url_for("conversation", user_id=user_id))

    try:
        nouveau_message = Message(
            expediteur_id=current_user.id,
            destinataire_id=destinataire.id,
            contenu=contenu
        )

        db.session.add(nouveau_message)
        db.session.commit()

        flash("Votre message a été envoyé.", "success")

    except Exception:
        db.session.rollback()
        flash("Une erreur est survenue pendant l'envoi du message.", "error")

    return redirect(url_for("conversation", user_id=user_id))


@app.route("/contacter-annonce/<int:annonce_id>", methods=["GET"])
@login_required
def contacter_annonce(annonce_id):
    """Démarre une conversation avec le propriétaire d'une annonce."""

    annonce = db.session.get(Annonce, annonce_id)

    if annonce is None:
        flash("Cette annonce n'existe pas.", "error")
        return redirect(url_for("accueil"))

    if annonce.user_id == current_user.id:
        flash("Il s'agit de votre propre annonce.", "error")
        return redirect(url_for("detail_annonce", annonce_id=annonce.id))

    # Enregistrer l'intention de contact pour les statistiques du vendeur.
    try:
        db.session.add(
            ContactAnnonce(
                annonce_id=annonce.id,
                utilisateur_id=current_user.id
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()

    return redirect(url_for("conversation", user_id=annonce.user_id))


@app.route("/api/messages/count")
@login_required
def compter_messages_non_lus():
    nombre = Message.query.filter_by(
        destinataire_id=current_user.id,
        lu=False
    ).count()

    return jsonify({"nombre": nombre})


# =====================================
# GESTION DES ERREURS
# =====================================

@app.errorhandler(RequestEntityTooLarge)
def fichier_trop_volumineux(error):

    flash(
        "Les fichiers envoyés dépassent la limite de 5 Mo.",
        "error"
    )

    return redirect(
        request.referrer or url_for("publier_annonce")
    )


# =====================================
# LANCEMENT DE TOSALE
# =====================================


# =====================================
# COMPTEUR DES NOTIFICATIONS EN TEMPS REEL
# =====================================

@app.route("/api/notifications/count")
@login_required
def compter_notifications():

    nombre = Notification.query.filter_by(
        user_id=current_user.id,
        lu=False
    ).count()

    return jsonify({
        "nombre": nombre
    })

if __name__ == "__main__":
    app.run(debug=True)