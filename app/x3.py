"""Création de la demande dans Sage X3 par le robot, puis récupération du PDF imprimé.

Flux : Attalabat envoie un JSON au robot (HTTP) -> le robot crée la demande dans X3, imprime le PDF dans le
dossier X3_DOSSIER_PDF et rappelle POST /api/x3/retour avec le n° de demande X3 -> Attalabat retrouve le PDF dont
le nom contient ce numéro, le range dans les pièces jointes de la demande -> le demandeur peut alors signer et envoyer.
"""
import secrets
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import select

from . import config, sage
from .db import Demande, Fichier, Service

DOSSIER_PAR_DEFAUT = r"C:\hicham\data\DEMANDES_IMPRIMEES"
LIBELLES = {"PROLONGATION": "Prolongation", "SOLDE": "Solde", "MODIFICATION": "Modification",
            "CREATION": "Création", "ANNULATION": "Annulation", "AUTRE": "Autre"}
# cases à cocher de l'écran X3 : retard / correction d'erreur / autre
COUCHAGES = {"PROLONGATION": "تأخير", "MODIFICATION": "تصحيح الخطأ"}
COUCHAGE_AUTRE = "آخر"
ARTICLE = {"BC": "du", "BR": "du", "BL": "du"}  # le reste : « de la » (DA, pièce…)


def actif() -> bool:
    """Le contrôle X3 n'existe que si l'URL du robot est renseignée (X3_ROBOT_URL)."""
    return bool(config.env("X3_ROBOT_URL"))

def ranger_pdf(db, d: Demande, nom: str, contenu: bytes, evenement: str = "", detail: str = "") -> None:
    """Range le PDF dans les pièces jointes de la demande : elle est alors « créée » dans X3."""
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    chemin = uuid.uuid4().hex + ".pdf"
    (config.UPLOAD_DIR / chemin).write_bytes(contenu)
    f = Fichier(nom=nom, chemin=chemin, taille=len(contenu))
    d.fichiers.append(f)
    db.flush()
    d.x3_fichier_id, d.x3_statut, d.x3_erreur = f.id, "CREEE", None
    db.commit()

def dossier() -> Path:
    return Path(config.env("X3_DOSSIER_PDF", DOSSIER_PAR_DEFAUT))


def delai() -> timedelta:
    return timedelta(minutes=int(config.env("X3_DELAI_MINUTES") or 30))


def couchage(type_demande: str) -> str:
    return COUCHAGES.get(type_demande, COUCHAGE_AUTRE)


def sujet(type_demande: str, pieces: list[tuple[str, str]], libre: str | None = None) -> str:
    """Sujet saisi par le demandeur s'il existe, sinon sujet automatique."""
    saisi = (libre or "").strip()
    if saisi:
        return saisi[:200]
    if type_demande == "AUTRE":
        return "Autre demande"
    libelle = LIBELLES.get(type_demande, type_demande.capitalize())
    if not pieces:
        return libelle
    if len(pieces) == 1:
        t, n = pieces[0]
        return f"{libelle} {ARTICLE.get(t, 'de la')} {n}"
    numeros = [n for _, n in pieces]
    liste = ", ".join(numeros[:4]) + (f" (+{len(numeros) - 4})" if len(numeros) > 4 else "")
    return f"{libelle} des pièces {liste}"


def payload(db, d: Demande) -> dict:
    """Construit le JSON conforme à l'API du robot Sage X3."""

    fiche = sage.employe(d.demandeur.code_x3) or {}

    nom_x3 = (
        f"{fiche.get('nom', '')} {fiche.get('prenom', '')}".strip()
        or d.demandeur.nom_complet
    )

    service = db.get(Service, d.service_code) if d.service_code else None

    # Conversion du type de demande Attalabat vers le type attendu par le robot
    types_mapping = {
        "PROLONGATION": "retard",
        "MODIFICATION": "modification",
        "AUTRE": "autre",
        "SOLDE": "autre",
        "CREATION": "autre",
        "ANNULATION": "autre",
    }

    type_demande = types_mapping.get(d.type, "autre")

    # Construction des données
    demande_data = {
        "sujet": d.sujet or sujet(
            d.type,
            [(p.type_piece, p.numero) for p in d.pieces]
        ),
        "destinataire": config.env("X3_DESTINATAIRE", "PDG"),
        "reference": (service.intitule if service else None)
                     or d.service_code or "",
        "demandeur": nom_x3,
        "type_demande": type_demande,
        "motif": "\n".join([d.motif or ""] + [f"- {p.numero}" for p in d.pieces]).strip(),
        "demande_id": d.id,  
    }

    # Sujet personnalisé pour le type AUTRE
    if type_demande == "autre":
        demande_data["sujet_autre"] = d.sujet or "Autre demande"

    # Récupération de l'adresse e-mail du demandeur
    email = getattr(d.demandeur, "email", None)

    if not email:
        email = config.env("X3_EMAIL_EXPEDITEUR")

    if not email:
        raise ValueError("Adresse email de l'expéditeur introuvable")

    return {
        "donnees": [demande_data],
        "email_expediteur": email,
        "imprimer": True,
        "headless": False,


        "rappel_url": (
            f"{config.env('BACKEND_PUBLIC_URL', 'http://localhost:8000').rstrip('/')}"
            "/api/x3/retour"
        ),
    }

def envoyer_au_robot(db, d: Demande) -> None:
    """Appelle l'API du robot. Le numéro X3 et le PDF arrivent plus tard (retour + dossier)."""
    entetes = {"X-API-Key": config.env("X3_ROBOT_CLE")} if config.env("X3_ROBOT_CLE") else {}
    d.x3_statut, d.x3_erreur, d.x3_numero, d.x3_envoye_le = "EN_COURS", None, None, datetime.now()
    try:
        r = httpx.post(config.env("X3_ROBOT_URL"), json=payload(db, d), headers=entetes, timeout=20)
        r.raise_for_status()
    except Exception as e:
        d.x3_statut, d.x3_erreur = "ERREUR", f"Le robot X3 n'a pas accepté la demande : {e}"
        db.commit()
        raise
    db.commit()


def cle_valide(cle: str | None) -> bool:
    attendue = config.env("X3_CLE_API")
    return bool(attendue and cle and secrets.compare_digest(cle, attendue))


def enregistrer_retour(db, d: Demande, ok: bool, numero: str | None, message: str) -> None:
    if ok and numero:
        d.x3_numero, d.x3_statut, d.x3_erreur = numero.strip(), "NUMERO_RECU", None
        db.commit()
        recuperer(db, d)
    else:
        d.x3_statut, d.x3_erreur = "ERREUR", message or "Le robot a signalé une erreur lors de la création dans X3"
        db.commit()


def chercher_pdf(numero: str) -> Path | None:
    """PDF du dossier dont le nom contient le n° de demande X3 (le plus récent, fichier terminé d'écrire)."""
    if not numero or not dossier().is_dir():
        return None
    candidats = [p for p in dossier().iterdir()
                 if p.suffix.lower() == ".pdf" and numero.lower() in p.name.lower()
                 and p.stat().st_size > 0 and datetime.now().timestamp() - p.stat().st_mtime > 2]
    return max(candidats, key=lambda p: p.stat().st_mtime, default=None)


def recuperer(db, d: Demande) -> bool:
    """Lit le PDF, le range dans les pièces jointes de la demande ; la demande est alors « créée » dans X3."""
    if d.x3_statut != "NUMERO_RECU":
        return False
    pdf = chercher_pdf(d.x3_numero or "")
    if not pdf:
        return False
    contenu = pdf.read_bytes()
    if not contenu.startswith(b"%PDF"):
        return False  # fichier incomplet ou autre chose qu'un PDF : on réessaie au prochain passage
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    chemin = uuid.uuid4().hex + ".pdf"
    (config.UPLOAD_DIR / chemin).write_bytes(contenu)
    f = Fichier(nom=pdf.name, chemin=chemin, taille=len(contenu))
    d.fichiers.append(f)
    db.flush()
    d.x3_fichier_id, d.x3_statut, d.x3_erreur = f.id, "CREEE", None
    db.commit()
    return True


def surveiller(db, maintenant: datetime | None = None) -> None:
    """Appelée régulièrement : récupère les PDF arrivés, signale les créations restées sans réponse."""
    maintenant = maintenant or datetime.now()
    for d in db.scalars(select(Demande).where(Demande.x3_statut.in_(("EN_COURS", "NUMERO_RECU")))):
        if recuperer(db, d):
            continue
        if d.x3_envoye_le and maintenant - d.x3_envoye_le > delai():
            d.x3_erreur = ("Le PDF de la demande n'est pas apparu dans le dossier" if d.x3_statut == "NUMERO_RECU"
                           else "Le robot X3 n'a pas répondu dans le délai")
            d.x3_statut = "ERREUR"
    db.commit()


def peut_envoyer(d: Demande) -> bool:
    """Premier envoi, reprise après erreur, ou relance si le robot ne répond plus."""
    if d.x3_statut in (None, "ERREUR"):
        return True
    return bool(d.x3_statut in ("EN_COURS", "NUMERO_RECU") and d.x3_envoye_le
                and datetime.now() - d.x3_envoye_le > timedelta(minutes=2))


def etat(d: Demande) -> dict:
    return {"actif": actif(), "statut": d.x3_statut, "numero": d.x3_numero, "erreur": d.x3_erreur,
            "fichier_id": d.x3_fichier_id}