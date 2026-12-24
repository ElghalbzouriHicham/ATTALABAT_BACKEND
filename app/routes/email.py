"""Signature depuis le lien reçu par e-mail. Le GET n'agit jamais : les antivirus ouvrent les liens."""
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select

from .. import schemas, workflow
from ..db import Signature, get_db
from ..securite import empreinte
from .demandes import envoyer_fichier

router = APIRouter(prefix="/email", tags=["e-mail"])


def etape_du_jeton(db, jeton: str) -> Signature:
    s = db.scalar(select(Signature).where(Signature.jeton_hash == empreinte(jeton)))
    if (not s or s.statut != "EN_ATTENTE" or s.jeton_expire < datetime.now()
            or not s.signataire.actif):
        raise HTTPException(410, "Lien expiré ou déjà utilisé. Connectez-vous à l'application.")
    return s


@router.get("/{jeton}")
def voir(jeton: str, db=Depends(get_db)):
    s = etape_du_jeton(db, jeton)
    return {"signataire": s.signataire.nom_complet, "role": s.role,
            "demande": schemas.demande(s.demande, True)}


@router.get("/{jeton}/fichiers/{fichier_id}")
def fichier(jeton: str, fichier_id: int, db=Depends(get_db)):
    return envoyer_fichier(etape_du_jeton(db, jeton).demande, fichier_id)


@router.post("/{jeton}")
def decider(jeton: str, corps: schemas.Decision, taches: BackgroundTasks, db=Depends(get_db)):
    d = workflow.decider(db, etape_du_jeton(db, jeton), corps.approuve, corps.commentaire,
                         "email", taches, corps.definitive, corps.echeance)
    return {"statut": d.statut}
