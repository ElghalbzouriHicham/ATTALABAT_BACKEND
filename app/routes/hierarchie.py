"""Mon circuit de signature (aperçu dynamique) et réclamation au responsable RH."""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import config
from ..db import get_db
from ..mail import notifier
from ..securite import courant
from ..workflow import etapes_circuit

router = APIRouter(prefix="/moi", tags=["hierarchie"])


class Reclamation(BaseModel):
    message: str = Field(min_length=5, max_length=2000)


@router.get("/circuit")
def mon_circuit(u=Depends(courant), db=Depends(get_db)):
    """Le circuit que suivrait ma prochaine demande, avec les blocages éventuels."""
    etapes = etapes_circuit(db, u)
    db.rollback()  # simple lecture : on n'enregistre pas les mises à jour calculées au passage
    return {
        "bloque": any(e["anomalie"] and not e["vacant"] for e in etapes),
        "vacant_poste": next((e["poste"] for e in etapes if e["vacant"]), None),
        "etapes": [{"role": e["role"], "nom": e["nom"], "poste": e["poste"], "interim": e["interim"],
                    "anomalie": e["anomalie"], "vacant": bool(e["vacant"])} for e in etapes],
    }


@router.post("/reclamation")
def reclamation(corps: Reclamation, taches: BackgroundTasks, u=Depends(courant), db=Depends(get_db)):
    rh = config.env("RH_EMAIL")
    if not rh:
        raise HTTPException(409, "L'adresse du responsable RH n'est pas configurée (RH_EMAIL)")
    etapes = etapes_circuit(db, u)
    db.rollback()
    circuit = "\n".join(f"- {e['role']} : {e['nom'] or 'AUCUN'} ({e['poste'] or '-'})"
                        f"{' [INTÉRIM]' if e['interim'] else ''}{' <= ' + e['anomalie'] if e['anomalie'] else ''}"
                        for e in etapes)
    taches.add_task(
        notifier, rh, f"Réclamation circuit de signature : {u.nom_complet}",
        f"De : {u.nom_complet} ({u.poste}) <{u.email}>, matricule {u.code_x3}\n\n{corps.message.strip()}\n\n"
        f"Circuit actuellement calculé pour cette personne :\n{circuit}\n\n"
        "Pour corriger : vérifier le poste, la fiche de poste (poste supérieur) et le poste d'intérim dans X3.")
    return {"message": "Réclamation envoyée au service RH"}