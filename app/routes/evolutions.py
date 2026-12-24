from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..db import Demande, Signature, get_db
from ..securite import courant

router = APIRouter(tags=["évolutions"])


@router.get("/mes-signatures")
def mes_signatures(u=Depends(courant), db=Depends(get_db)):
    """Tout ce que l'utilisateur a signé ou refusé pour les demandes des autres."""
    q = (select(Signature, Demande).join(Demande, Demande.id == Signature.demande_id)
         .where(Signature.signataire_id == u.id, Signature.role != "Demandeur",
                Signature.statut.in_(("APPROUVEE", "REJETEE")))
         .order_by(Signature.signe_le.desc()))
    return [{
        "id": s.id, "demande_id": d.id, "type": d.type, "motif": d.motif,
        "collaborateur": d.demandeur.nom_complet, "code_collaborateur": d.demandeur.code_x3,
        "role": s.role, "decision": s.statut, "commentaire": s.commentaire, "canal": s.canal,
        "signe_le": s.signe_le.isoformat() if s.signe_le else None,
        "statut_demande": d.statut, "pieces": [p.numero for p in d.pieces],
    } for s, d in db.execute(q)]