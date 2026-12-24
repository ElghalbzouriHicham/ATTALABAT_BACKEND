import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL

load_dotenv()


def env(nom: str, defaut: str = "") -> str:
    return os.getenv(nom, defaut).strip()


SAGE_MODE = env("SAGE_MODE", "demo")


def odbc(prefixe: str) -> str:
    """Chaîne de connexion SQL Server à partir des variables X3_DB_* ou RH_DB_*."""
    hote = env(f"{prefixe}_DB_HOST")
    if not hote:
        return ""
    port = env(f"{prefixe}_DB_PORT")
    # Instance nommée (hote\instance) : pas de port, le driver le trouve via SQL Server Browser
    serveur = hote if "\\" in hote or not port else f"{hote},{port}"
    mdp = env(f"{prefixe}_DB_PASSWORD").replace("}", "}}")
    return (f"DRIVER={{{env(f'{prefixe}_DB_DRIVER', 'ODBC Driver 17 for SQL Server')}}};"
            f"SERVER={serveur};"
            f"DATABASE={env(f'{prefixe}_DB_NAME')};UID={env(f'{prefixe}_DB_USER')};"
            f"PWD={{{mdp}}};TrustServerCertificate=yes")


def base_mysql():
    """DATABASE_URL si présente, sinon DB_* (MySQL), sinon SQLite pour la démo."""
    if env("DATABASE_URL"):
        return env("DATABASE_URL")
    if env("DB_HOST"):
        # URL.create gère les caractères spéciaux du mot de passe (@, :, /)
        return URL.create("mysql+pymysql", username=env("DB_USER"), password=env("DB_PASSWORD"),
                          host=env("DB_HOST"), port=int(env("DB_PORT", "3306")),
                          database=env("DB_NAME"), query={"charset": "utf8mb4"}
                          ).render_as_string(hide_password=False)
    return "sqlite:///./attalabat.db"


DATABASE_URL = base_mysql()
SAGE_X3_ODBC = odbc("X3")
SAGE_RH_ODBC = odbc("RH")
if SAGE_MODE != "demo" and not (SAGE_RH_ODBC and SAGE_X3_ODBC):
    raise RuntimeError("RH_DB_* et X3_DB_* sont obligatoires hors mode démo")

API_CONTROLE_MONTANT = env("API_CONTROLE_MONTANT")
API_CHAMP_PIECE = env("API_CHAMP_PIECE", "BC")
API_CHAMP_DATE = env("API_CHAMP_DATE", "DATE")

JWT_SECRET = env("JWT_SECRET")
if not JWT_SECRET:
    if SAGE_MODE != "demo":
        raise RuntimeError("JWT_SECRET est obligatoire hors mode démo")
    JWT_SECRET = secrets.token_urlsafe(48)

FRONTEND_URL = env("FRONTEND_URL", "http://localhost:4200").rstrip("/")
SMTP_HOST = env("SMTP_HOST")
SMTP_PORT = int(env("SMTP_PORT", "587"))
SMTP_USER = env("SMTP_USER")
SMTP_PASSWORD = env("SMTP_PASSWORD")
SMTP_FROM = env("SMTP_FROM", "attalabat@jbelannour.ma")
SMTP_SECURITE = env("SMTP_SECURITE", "ssl").lower()  # ssl (465) | starttls (587) | aucune
if not SMTP_HOST and SAGE_MODE != "demo":
    raise RuntimeError("SMTP_HOST est obligatoire hors mode démo")

DOMAINES_EMAIL = [d.strip().lower() for d in env("DOMAINES_EMAIL").split(",") if d.strip()]
UPLOAD_DIR = Path(env("UPLOAD_DIR", "./uploads"))
MAX_FICHIER = int(env("MAX_FICHIER_MO", "10")) * 1024 * 1024
EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".doc", ".docx", ".xls", ".xlsx"}