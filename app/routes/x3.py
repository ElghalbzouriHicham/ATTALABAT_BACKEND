"""Création de la demande dans Sage X3 (robot) : envoi, retour du robot, état."""
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

from .. import config, schemas, x3
from ..db import Demande, get_db
from ..securite import courant
from .demandes import a_moi, lire

router = APIRouter(tags=["x3"])


class RetourX3(BaseModel):
    demande_id: int
    ok: bool = True
    numero_x3: str | None = Field(default=None, max_length=60)
    message: str = Field(default="", max_length=2000)


@router.get("/x3/etat")
def etat(u=Depends(courant)):
    return {"actif": x3.actif()}


@router.post("/demandes/{id}/x3")
def creer_dans_x3(id: int, u=Depends(courant), db=Depends(get_db)):
    """Le demandeur envoie son brouillon au robot : la demande est créée dans X3, son PDF revient ensuite."""
    d = a_moi(db, id, u)
    if not x3.actif():
        raise HTTPException(409, "La création dans X3 n'est pas activée (X3_ROBOT_URL)")
    if d.x3_statut == "CREEE":
        raise HTTPException(409, "Cette demande est déjà créée dans X3")
    if not x3.peut_envoyer(d):
        raise HTTPException(409, "La création dans X3 est déjà en cours")
    if not d.sujet:
        d.sujet = x3.sujet(d.type, [(p.type_piece, p.numero) for p in d.pieces])
    try:
        x3.envoyer_au_robot(db, d)
    except Exception:
        raise HTTPException(502, d.x3_erreur or "Le robot X3 est injoignable")
    return schemas.demande(d, True)


@router.post("/x3/retour")
def retour(corps: RetourX3, x_api_key: str | None = Header(default=None), db=Depends(get_db)):
    """Rappel du robot : numéro de la demande créée dans X3 (ou erreur). Protégé par la clé X3_CLE_API."""
    if not x3.cle_valide(x_api_key):
        raise HTTPException(401, "Clé API invalide")
    d = db.get(Demande, corps.demande_id)
    if not d:
        raise HTTPException(404, "Demande introuvable")
    x3.enregistrer_retour(db, d, corps.ok, corps.numero_x3, corps.message)
    return {"statut": d.x3_statut}


@router.get("/demandes/{id}/x3/journal")
def journal_x3(id: int, u=Depends(courant), db=Depends(get_db)):
    """Suivi de la création dans X3 : toutes les étapes entre Attalabat et le robot."""
    d = lire(db, id, u)
    if not (u.est_admin or d.demandeur_id == u.id):  # le détail technique reste au demandeur et à l'administrateur
        raise HTTPException(404, "Demande introuvable")
    return x3.journal(db, d)


@router.post("/x3/pdf")
async def recevoir_pdf(demande_id: int = Form(...), numero_x3: str = Form(...), fichier: UploadFile = File(...),
                       x_api_key: str | None = Header(default=None), db=Depends(get_db)):
    """Autre voie que le dossier partagé : le robot envoie lui-même le PDF imprimé (même clé X3_CLE_API)."""
    if not x3.cle_valide(x_api_key):
        raise HTTPException(401, "Clé API invalide")
    d = db.get(Demande, demande_id)
    if not d:
        raise HTTPException(404, "Demande introuvable")
    if d.x3_statut == "CREEE":
        return {"statut": d.x3_statut}  # déjà reçu : le robot peut réessayer sans créer de doublon
    contenu = await fichier.read(config.MAX_FICHIER + 1)
    if len(contenu) > config.MAX_FICHIER or not contenu.startswith(b"%PDF"):
        raise HTTPException(422, "Le fichier doit être un PDF dans la limite de taille")
    d.x3_numero = numero_x3.strip()
    nom = fichier.filename or f"Demande_{d.x3_numero}.pdf"
    x3.ranger_pdf(db, d, nom, contenu, "PDF_RECU_API", f"{nom} ({len(contenu)} octets), n° X3 {d.x3_numero}")
    return {"statut": d.x3_statut}