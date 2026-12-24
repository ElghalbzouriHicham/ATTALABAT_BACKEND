from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update

from .. import sage, schemas
from ..db import RegleBlocage, Service, Utilisateur, get_db
from ..securite import admin

router = APIRouter(prefix="/admin", tags=["administration"], dependencies=[Depends(admin)])


@router.get("")
def tout(db=Depends(get_db)):
    return {
        "utilisateurs": [schemas.utilisateur(u) for u in
                         db.scalars(select(Utilisateur).order_by(Utilisateur.nom))],
        "services": [{"code": s.code, "intitule": s.intitule,
                      "responsable_code": s.responsable_code}
                     for s in db.scalars(select(Service).order_by(Service.intitule))],
        "regles": [{"code": r.code, "libelle": r.libelle, "service_code": r.service_code,
                    "delai_jours": r.delai_jours, "actif": r.actif}
                   for r in db.scalars(select(RegleBlocage))],
    }


@router.put("/utilisateurs/{id}")
def modifier_utilisateur(id: int, m: schemas.AdminUtilisateur, moi=Depends(admin), db=Depends(get_db)):
    u = db.get(Utilisateur, id)
    if not u:
        raise HTTPException(404, "Utilisateur introuvable")
    if u.id == moi.id and not (m.actif and m.est_admin):
        raise HTTPException(409, "Vous ne pouvez pas retirer votre propre accès")
    # un seul DGA et un seul PDG
    if m.est_dga:
        db.execute(update(Utilisateur).where(Utilisateur.id != id).values(est_dga=False))
    if m.est_pdg:
        db.execute(update(Utilisateur).where(Utilisateur.id != id).values(est_pdg=False))
    for champ, valeur in m.model_dump().items():
        setattr(u, champ, valeur)
    db.commit()
    return schemas.utilisateur(u)


@router.post("/services/synchroniser")
def synchroniser(db=Depends(get_db)):
    lignes = sage.services()
    for ligne in lignes:
        code = str(ligne["code"]).strip()
        s = db.get(Service, code) or Service(code=code)
        s.intitule = ligne["intitule"] or code
        db.add(s)
    db.commit()
    return {"total": len(lignes)}


@router.put("/services/{code}")
def modifier_service(code: str, m: schemas.AdminService, db=Depends(get_db)):
    s = db.get(Service, code)
    if not s:
        raise HTTPException(404, "Service introuvable")
    s.responsable_code = m.responsable_code or None
    db.commit()
    return {"ok": True}


@router.put("/regles/{code}")
def modifier_regle(code: str, m: schemas.AdminRegle, db=Depends(get_db)):
    r = db.get(RegleBlocage, code)
    if not r:
        raise HTTPException(404, "Règle introuvable")
    r.service_code, r.delai_jours, r.actif = m.service_code or None, m.delai_jours, m.actif
    db.commit()
    return {"ok": True}
