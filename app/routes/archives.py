"""Archive des demandes validées définitivement : PDG, administrateur et service archive."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from .. import config, schemas
from ..db import Demande, Utilisateur, get_db
from ..securite import courant
from .demandes import envoyer_fichier

router = APIRouter(prefix="/archives", tags=["archive"])


def autorise(u: Utilisateur) -> bool:
    codes = {c.strip() for c in config.env("ARCHIVE_MATRICULES").split(",") if c.strip()}
    return u.est_pdg or u.est_admin or u.code_x3 in codes


def lecteur(u=Depends(courant)) -> Utilisateur:
    if not autorise(u):
        raise HTTPException(403, "Accès réservé à l'archive")
    return u


def fiche(d: Demande, detail: bool = False) -> dict:
    dates = [s.signe_le for s in d.signatures if s.cycle == d.cycle and s.signe_le]
    return {**schemas.demande(d, detail), "service": d.service_code,
            "archivee_le": max(dates).isoformat() if dates else None}


def trouver(db, id: int) -> Demande:
    d = db.get(Demande, id)
    if not d or d.statut != "ARCHIVEE":
        raise HTTPException(404, "Dossier introuvable dans l'archive")
    return d


@router.get("/droits")
def droits(u=Depends(courant)):
    return {"acces": autorise(u)}


@router.get("")
def liste(u=Depends(lecteur), db=Depends(get_db)):
    q = select(Demande).where(Demande.statut == "ARCHIVEE").order_by(Demande.id.desc())
    return [fiche(d) for d in db.scalars(q)]


@router.get("/{id}")
def detail(id: int, u=Depends(lecteur), db=Depends(get_db)):
    return fiche(trouver(db, id), True)


@router.get("/{id}/fichiers/{fichier_id}")
def fichier(id: int, fichier_id: int, u=Depends(lecteur), db=Depends(get_db)):
    return envoyer_fichier(trouver(db, id), fichier_id)