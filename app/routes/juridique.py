"""Intervention du service juridique : saisie par le PDG, enquête, puis avertissements éventuels."""
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from .. import config, schemas
from ..db import Averti, Demande, Intervention, Utilisateur, get_db
from ..mail import notifier
from ..securite import courant
from .demandes import envoyer_fichier
from .email import etape_du_jeton

router = APIRouter(tags=["juridique"])


class Saisine(BaseModel):
    motif: str = Field(min_length=5, max_length=3000)


class Cloture(BaseModel):
    rapport: str = Field(min_length=5, max_length=5000)
    avertis: list[int] = []  # vide = enquête sans avertissement
    message: str = Field(default="", max_length=3000)


def matricules() -> set[str]:
    return {m.strip() for m in config.env("JURIDIQUE_MATRICULES").split(",") if m.strip()}


def juriste(u=Depends(courant)) -> Utilisateur:
    if u.code_x3 not in matricules():
        raise HTTPException(403, "Réservé au service juridique")
    return u


def lecteur(u=Depends(courant)) -> Utilisateur:
    """Le dossier est confidentiel : service juridique et PDG seulement."""
    if u.code_x3 not in matricules() and not u.est_pdg:
        raise HTTPException(403, "Accès réservé")
    return u


def saisir(db, d: Demande, pdg: Utilisateur, motif: str, taches: BackgroundTasks) -> dict:
    juristes = db.scalars(select(Utilisateur).where(
        Utilisateur.code_x3.in_(matricules()), Utilisateur.actif)).all()
    if not juristes:
        raise HTTPException(409, "Aucun compte du service juridique n'est configuré")
    if db.scalar(select(Intervention).where(
            Intervention.demande_id == d.id, Intervention.statut == "OUVERTE")):
        raise HTTPException(409, "Une intervention juridique est déjà en cours sur cette demande")
    i = Intervention(demande_id=d.id, pdg_id=pdg.id, motif=motif.strip())
    db.add(i)
    db.commit()
    for j in juristes:
        taches.add_task(
            notifier, j.email, f"Intervention juridique demandée : demande n°{d.id}",
            f"Le PDG ({pdg.nom_complet}) demande votre intervention.\n\n"
            f"Demande n°{d.id} ({d.type}) de {d.demandeur.nom_complet}\n"
            f"Objet de l'intervention :\n{i.motif}\n\n"
            f"Ouvrir le dossier : {config.FRONTEND_URL}/juridique/{i.id}")
    return {"id": i.id}


@router.post("/demandes/{id}/intervention", status_code=201)
def saisir_application(id: int, corps: Saisine, taches: BackgroundTasks,
                       u=Depends(courant), db=Depends(get_db)):
    d = db.get(Demande, id)
    arrivee = d and any(s.signataire_id == u.id and s.role == "PDG"
                        and s.statut in ("EN_ATTENTE", "APPROUVEE", "REJETEE") for s in d.signatures)
    if not u.est_pdg or not arrivee:
        raise HTTPException(403, "Seul le PDG peut saisir le service juridique")
    return saisir(db, d, u, corps.motif, taches)


@router.post("/email/{jeton}/intervention", status_code=201)
def saisir_par_email(jeton: str, corps: Saisine, taches: BackgroundTasks, db=Depends(get_db)):
    etape = etape_du_jeton(db, jeton)  # le lien reste valable pour signer ensuite
    if not etape.role.startswith("PDG"):
        raise HTTPException(403, "Seul le PDG peut saisir le service juridique")
    return saisir(db, etape.demande, etape.signataire, corps.motif, taches)


def personnes(db, d: Demande) -> list[dict]:
    """Ceux qui peuvent être avertis : demandeur, son responsable, les signataires sollicités."""
    trouvees: dict[int, dict] = {}

    def ajouter(u: Utilisateur, role: str, groupe: str):
        if u.est_pdg:
            return
        p = trouvees.setdefault(u.id, {"id": u.id, "nom": u.nom_complet, "role": role, "groupes": []})
        if groupe not in p["groupes"]:
            p["groupes"].append(groupe)

    ajouter(d.demandeur, "Demandeur", "demandeur")
    ajouter(d.demandeur, "Demandeur", "circuit")
    for s in d.signatures:
        if s.role != "Demandeur" and s.statut in ("EN_ATTENTE", "APPROUVEE", "REJETEE"):
            ajouter(s.signataire, s.role, "circuit")
    if d.demandeur.superieur_code:
        chef = db.scalar(select(Utilisateur).where(Utilisateur.code_x3 == d.demandeur.superieur_code))
        if chef:
            ajouter(chef, "Responsable du demandeur", "responsable")
    return list(trouvees.values())


def resume(i: Intervention) -> dict:
    return {"id": i.id, "demande_id": i.demande_id, "type": i.demande.type,
            "demandeur": i.demande.demandeur.nom_complet, "motif": i.motif, "statut": i.statut,
            "cree_le": i.cree_le.isoformat(), "pdg": i.pdg.nom_complet,
            "nb_avertis": len(i.avertis)}


def trouver(db, id: int) -> Intervention:
    i = db.get(Intervention, id)
    if not i:
        raise HTTPException(404, "Dossier introuvable")
    return i


@router.get("/juridique/droits")
def droits(u=Depends(courant)):
    est_juriste = u.code_x3 in matricules()
    return {"acces": est_juriste or u.est_pdg, "juriste": est_juriste}


@router.get("/juridique/interventions")
def liste(u=Depends(lecteur), db=Depends(get_db)):
    q = select(Intervention).order_by(Intervention.statut.desc(), Intervention.id.desc())
    return [resume(i) for i in db.scalars(q)]


@router.get("/juridique/interventions/{id}")
def dossier(id: int, u=Depends(lecteur), db=Depends(get_db)):
    i = trouver(db, id)
    return {**resume(i), "rapport": i.rapport, "message": i.message,
            "juriste": i.juriste.nom_complet if i.juriste else None,
            "cloturee_le": i.cloturee_le.isoformat() if i.cloturee_le else None,
            "avertis": [a.utilisateur_id for a in i.avertis],
            "personnes": personnes(db, i.demande),
            "demande": schemas.demande(i.demande, True)}


@router.get("/juridique/interventions/{id}/fichiers/{fichier_id}")
def fichier(id: int, fichier_id: int, u=Depends(lecteur), db=Depends(get_db)):
    return envoyer_fichier(trouver(db, id).demande, fichier_id)


@router.post("/juridique/interventions/{id}/cloturer")
def cloturer(id: int, corps: Cloture, taches: BackgroundTasks,
             u=Depends(juriste), db=Depends(get_db)):
    i = trouver(db, id)
    d = i.demande
    choisis = set(corps.avertis)
    if not choisis <= {p["id"] for p in personnes(db, d)}:
        raise HTTPException(422, "Une personne choisie n'est pas concernée par cette demande")
    if u.id in choisis:
        raise HTTPException(422, "Vous ne pouvez pas vous avertir vous-même")
    message = corps.message.strip()
    if choisis and not message:
        raise HTTPException(422, "Rédigez le texte de l'avertissement")
    # mise à jour conditionnelle : un dossier ne se clôture qu'une fois
    pris = db.execute(update(Intervention).where(
        Intervention.id == i.id, Intervention.statut == "OUVERTE").values(
        statut="CLOTUREE", juriste_id=u.id, rapport=corps.rapport.strip(),
        message=message if choisis else None, cloturee_le=datetime.now())).rowcount
    if not pris:
        raise HTTPException(409, "Ce dossier est déjà clôturé")
    db.refresh(i)
    i.avertis = [Averti(utilisateur_id=uid) for uid in choisis]
    db.commit()
    for a in i.avertis:
        personne = db.get(Utilisateur, a.utilisateur_id)
        taches.add_task(
            notifier, personne.email, f"Avertissement : demande n°{d.id}",
            f"Bonjour {personne.nom_complet},\n\nSuite à l'examen de la demande n°{d.id}, "
            f"le service juridique vous adresse l'avertissement suivant :\n\n{message}")
    noms = ", ".join(db.get(Utilisateur, x).nom_complet for x in choisis) or "aucun"
    taches.add_task(
        notifier, i.pdg.email, f"Intervention juridique clôturée : demande n°{d.id}",
        f"Conclusion de {u.nom_complet} :\n{i.rapport}\n\nPersonnes averties : {noms}\n\n"
        f"Dossier : {config.FRONTEND_URL}/juridique/{i.id}")
    return {"statut": "CLOTUREE"}