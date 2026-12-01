import os


class Config:

    SECRET_KEY = os.environ.get(
        "SECRET_KEY",
        "tosale-cle-secrete-de-developpement"
    )

    DATABASE_URL = os.environ.get("DATABASE_URL")

    if DATABASE_URL:
        if DATABASE_URL.startswith("postgres://"):
            DATABASE_URL = DATABASE_URL.replace(
                "postgres://",
                "postgresql+psycopg://",
                1
            )
        elif DATABASE_URL.startswith("postgresql://"):
            DATABASE_URL = DATABASE_URL.replace(
                "postgresql://",
                "postgresql+psycopg://",
                1
            )

        if not os.environ.get("SECRET_KEY"):
            raise RuntimeError(
                "SECRET_KEY doit être configurée en production."
            )

        SQLALCHEMY_DATABASE_URI = DATABASE_URL

    else:
        SQLALCHEMY_DATABASE_URI = "sqlite:///tosale.db"

    SQLALCHEMY_TRACK_MODIFICATIONS = False