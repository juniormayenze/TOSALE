from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from datetime import datetime


# ==========================================
# INITIALISATION DE LA BASE DE DONNEES
# ==========================================

db = SQLAlchemy()


# ==========================================
# 1. UTILISATEURS
# ==========================================

class User(UserMixin, db.Model):

    __tablename__ = "user"

    id = db.Column(db.Integer, primary_key=True)

    nom = db.Column(
        db.String(100),
        nullable=False
    )

    email = db.Column(
        db.String(120),
        unique=True,
        nullable=False
    )

    telephone = db.Column(
        db.String(30)
    )

    password = db.Column(
        db.String(255),
        nullable=False
    )

    date_creation = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )


    # Rôle de sécurité : utilisateur standard ou administrateur
    role = db.Column(
        db.String(20),
        nullable=False,
        default="utilisateur"
    )

    # Derniere activite de l'utilisateur (presence en ligne)
    last_seen = db.Column(
        db.DateTime,
        nullable=True,
        default=datetime.utcnow
    )

    # Un compte suspendu ne peut plus ouvrir de session.
    actif = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    @property
    def is_active(self):
        return bool(self.actif)


# ==========================================
# 2. ANNONCES
# ==========================================

class Annonce(db.Model):

    __tablename__ = "annonce"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    titre = db.Column(
        db.String(150),
        nullable=False
    )

    description = db.Column(
        db.Text,
        nullable=False
    )

    categorie = db.Column(
        db.String(80),
        nullable=False
    )

    prix = db.Column(
        db.Float
    )

    # Nombre de consultations de l'annonce
    nombre_vues = db.Column(
        db.Integer,
        default=0,
        nullable=False
    )

    # Une annonce désactivée n'est plus visible publiquement.
    est_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    ville = db.Column(
        db.String(80),
        default="Kolwezi"
    )

    telephone = db.Column(
        db.String(30),
        nullable=False
    )

    date_publication = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    photos = db.relationship(
        "PhotoAnnonce",
        backref="annonce",
        cascade="all, delete-orphan"
    )


# ==========================================
# 3. PHOTOS DES ANNONCES
# ==========================================

class PhotoAnnonce(db.Model):

    __tablename__ = "photo_annonce"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    nom_fichier = db.Column(
        db.String(255),
        nullable=False
    )

    date_ajout = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    annonce_id = db.Column(
        db.Integer,
        db.ForeignKey("annonce.id"),
        nullable=False
    )


# ==========================================
# 4. FAVORIS
# ==========================================

class Favori(db.Model):

    __tablename__ = "favori"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    annonce_id = db.Column(
        db.Integer,
        db.ForeignKey("annonce.id"),
        nullable=False
    )

    date_ajout = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    annonce = db.relationship("Annonce")

    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "annonce_id",
            name="unique_favori"
        ),
    )


# ==========================================
# 5. NOTIFICATIONS
# ==========================================

class Notification(db.Model):

    __tablename__ = "notification"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    message = db.Column(
        db.String(255),
        nullable=False
    )

    lu = db.Column(
        db.Boolean,
        default=False
    )

    date_creation = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    annonce_id = db.Column(
        db.Integer,
        db.ForeignKey("annonce.id"),
        nullable=True
    )

    annonce = db.relationship("Annonce")


# ==========================================
# 6. MESSAGERIE INTERNE
# ==========================================

class Message(db.Model):

    __tablename__ = "message"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    expediteur_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    destinataire_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    contenu = db.Column(
        db.Text,
        nullable=False
    )

    date_envoi = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    lu = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    expediteur = db.relationship(
        "User",
        foreign_keys=[expediteur_id],
        backref="messages_envoyes"
    )

    destinataire = db.relationship(
        "User",
        foreign_keys=[destinataire_id],
        backref="messages_recus"
    )

    def __repr__(self):
        return f"<Message {self.id}>"

# ==========================================
# 7. HISTORIQUE DES VUES DES ANNONCES
# ==========================================

class VueAnnonce(db.Model):
    """Enregistre chaque consultation d'une annonce."""

    __tablename__ = "vue_annonce"

    id = db.Column(db.Integer, primary_key=True)

    annonce_id = db.Column(
        db.Integer,
        db.ForeignKey("annonce.id"),
        nullable=False,
        index=True
    )

    date_vue = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False,
        index=True
    )

    annonce = db.relationship("Annonce")


# ==========================================
# 8. DEMANDES DE CONTACT SUR LES ANNONCES
# ==========================================

class ContactAnnonce(db.Model):
    """Historique des clics pour contacter le vendeur d'une annonce."""

    __tablename__ = "contact_annonce"

    id = db.Column(db.Integer, primary_key=True)

    annonce_id = db.Column(
        db.Integer,
        db.ForeignKey("annonce.id"),
        nullable=False,
        index=True
    )

    utilisateur_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True
    )

    date_contact = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False,
        index=True
    )

    annonce = db.relationship("Annonce")
    utilisateur = db.relationship("User")
