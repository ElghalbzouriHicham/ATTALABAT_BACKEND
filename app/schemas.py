from datetime import date
from typing import Literal
from sqlalchemy import select
from sqlalchemy.orm import object_session
from pydantic import BaseModel, EmailStr, Field
from . import x3
TypeDemande = Literal["PROLONGATION", "SOLDE", "MODIFICATION", "CREATION", "ANNULATION", "AUTRE"]


class Inscription(BaseModel):
    code_x3: str = Field(min_length=1, max_length=30)
    email: EmailStr
    telephone: str = Field(min_length=6, max_length=30)
    mot_de_passe: str = Field(min_length=8, max_length=128)


class Code(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6)


class Connexion(BaseModel):
    email: EmailStr
    mot_de_passe: str


class Profil(BaseModel):
    telephone: str = Field(min_length=6, max_length=30)
    email: EmailStr
    superieur_code: str | None = None


class PieceIn(BaseModel):
    numero: str = Field(min_length=1, max_length=60)
    type_piece: str = Field(max_length=20)
    regle: str | None = None

class ChangementMotDePasse(BaseModel):
    ancien: str
    nouveau: str


class DemandeIn(BaseModel):
    type: TypeDemande
    motif: str = Field(min_length=5, max_length=3000)
    nouvelle_echeance: date | None = None
    sujet: str | None = Field(default=None, max_length=200)  # utilisé seulement pour le type « Autre »
    info_nom: str | None = Field(default=None, max_length=120)
    info_email: EmailStr | None = None
    condition: str | None = Field(default=None, max_length=1000)
    pieces: list[PieceIn] = Field(default=[], max_length=200)


class Decision(BaseModel):
    approuve: bool
    commentaire: str = Field(default="", max_length=2000)
    definitive: bool = False 
    echeance: date | None = None


class AdminUtilisateur(BaseModel):
    actif: bool
    est_admin: bool
    est_dga: bool
    est_pdg: bool


class AdminService(BaseModel):
    responsable_code: str | None = None


class AdminRegle(BaseModel):
    service_code: str | None = None
    delai_jours: int = Field(ge=0, le=3650)
    actif: bool


def utilisateur(u) -> dict:
    return {"id": u.id, "code_x3": u.code_x3, "nom": u.nom_complet, "email": u.email,
            "telephone": u.telephone, "poste": u.poste, "service_code": u.service_code,
            "actif": u.actif, "est_admin": u.est_admin, "est_dga": u.est_dga, "est_pdg": u.est_pdg}

def image_signature(s) -> str | None:
    """Image de la signature telle qu'elle était au moment où la personne a signé."""
    if s.statut != "APPROUVEE" or not s.signe_le:
        return None
    from .db import ImageSignature
    from .routes.signature import en_data_uri
    img = object_session(s).scalar(select(ImageSignature).where(
        ImageSignature.utilisateur_id == s.signataire_id, ImageSignature.cree_le <= s.signe_le)
        .order_by(ImageSignature.id.desc()).limit(1))
    return en_data_uri(img.png) if img else None

class Soumettre(BaseModel):
    """Poste du responsable vacant : e-mail du supérieur saisi par le demandeur."""
    superieur_email: str | None = Field(default=None, max_length=200)

def demande(d, detail: bool = False) -> dict:
    attente = next((s for s in d.signatures if s.statut == "EN_ATTENTE"), None)
    r = {"id": d.id, "type": d.type, "statut": d.statut, "motif": d.motif,
         "cree_le": d.cree_le.isoformat(), "demandeur": d.demandeur.nom_complet,
         "nouvelle_echeance": d.nouvelle_echeance.isoformat() if d.nouvelle_echeance else None,
         "echeance_validee": d.echeance_validee.isoformat() if d.echeance_validee else None,
         "sujet": d.sujet,
         "etape": f"{attente.role} : {attente.signataire.nom_complet}" if attente else None}

    if detail:
        r["demandeur_id"] = d.demandeur_id
        r["contact"] = {"email": d.demandeur.email, "telephone": d.demandeur.telephone}
        r["x3"] = x3.etat(d)
        r["condition"] = d.condition_prolongation
        r["superieur_saisi"] = ({"email": d.resp_saisi_email, "nom": d.resp_saisi_nom, "postes": d.postes_vacants}
                                if d.resp_saisi_email else None)
        r["info"] = {"nom": d.info_nom, "email": d.info_email} if d.info_email else None
        r["pieces"] = [{"numero": p.numero, "type_piece": p.type_piece, "instantane": p.instantane}
                       for p in d.pieces]
        r["fichiers"] = [{"id": f.id, "nom": f.nom, "taille": f.taille} for f in d.fichiers]
        r["signatures"] = [{
            "cycle": s.cycle, "role": s.role, "nom": s.signataire.nom_complet,
            "statut": s.statut, "commentaire": s.commentaire, "canal": s.canal,
            "signe_le": s.signe_le.isoformat() if s.signe_le else None,
            "echeance_proposee": s.echeance_proposee.isoformat() if s.echeance_proposee else None,
            "signataire_id": s.signataire_id, "image": image_signature(s)} for s in d.signatures]
    return r



