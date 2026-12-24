import logging
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from .. import config, sage, schemas
from ..db import Utilisateur, Verification, get_db
from ..mail import envoyer
from ..securite import courant, creer_jeton, empreinte, hacher, verifier

router = APIRouter(tags=["comptes"])
log = logging.getLogger(__name__)
ECHECS: dict[str, list[float]] = defaultdict(list)  # par processus ; suffisant sur intranet


def envoyer_code(db, email: str, donnees: dict) -> None:
    if config.DOMAINES_EMAIL and email.split("@")[1] not in config.DOMAINES_EMAIL:
        raise HTTPException(422, "Utilisez une adresse e-mail de l'entreprise")
    ancienne = db.get(Verification, email)
    if ancienne and ancienne.expire_le - datetime.now() > timedelta(minutes=14):
        raise HTTPException(429, "Attendez une minute avant de demander un nouveau code")
    code = f"{secrets.randbelow(10**6):06d}"
    try:
        envoyer(email, "Attalabat : code de vérification", f"Votre code : {code} (15 minutes)")
    except Exception as e:
        log.exception("Échec envoi code d'inscription à %s", email)  # affiche la traceback
        raise HTTPException(status_code=502, detail=f"Envoi e-mail impossible : {type(e).__name__}") from e
    db.merge(Verification(email=email, code_hash=empreinte(code), donnees=donnees, essais=0,
                          expire_le=datetime.now() + timedelta(minutes=15)))
    db.commit()


def consommer_code(db, email: str, code: str) -> dict:
    v = db.get(Verification, email)
    if not v or v.expire_le < datetime.now() or v.essais >= 5:
        raise HTTPException(400, "Code expiré, recommencez")
    if not secrets.compare_digest(v.code_hash, empreinte(code)):
        v.essais += 1
        db.commit()
        raise HTTPException(400, "Code incorrect")
    donnees = v.donnees
    db.delete(v)
    return donnees


def verifier_sage(db, u: Utilisateur) -> None:
    """Refuse la connexion et désactive le compte MySQL si le salarié n'est plus actif dans Sage."""
    try:
        fiche = sage.employe(u.code_x3)
    except Exception:
        # Sage RH injoignable : on ne bloque pas tout le monde à cause d'une panne réseau
        log.warning("Vérification Sage impossible pour %s", u.code_x3, exc_info=True)
        return
    if not fiche:
        u.actif = False
        db.commit()
        raise HTTPException(403, "Votre compte n'est plus actif dans Sage. Contactez l'administrateur")


@router.post("/inscription/demander-code", status_code=202)
def demander_code(i: schemas.Inscription, db=Depends(get_db)):
    email, code_x3 = i.email.lower(), i.code_x3.strip()
    if not sage.employe(code_x3):
        raise HTTPException(404, "Code salarié introuvable ou inactif")
    if db.scalar(select(Utilisateur).where(
            (Utilisateur.email == email) | (Utilisateur.code_x3 == code_x3))):
        raise HTTPException(409, "Un compte existe déjà pour ce code ou cet e-mail")
    envoyer_code(db, email, {"code_x3": code_x3, "telephone": i.telephone,
                             "mot_de_passe": hacher(i.mot_de_passe)})
    return {"message": "Code envoyé"}


@router.post("/inscription/confirmer", status_code=201)
def confirmer(c: schemas.Code, db=Depends(get_db)):
    email = c.email.lower()
    donnees = consommer_code(db, email, c.code)
    if "code_x3" not in donnees:
        raise HTTPException(400, "Code invalide pour une inscription")
    fiche = sage.employe(donnees["code_x3"])
    if not fiche or db.scalar(select(Utilisateur).where(Utilisateur.code_x3 == donnees["code_x3"])):
        raise HTTPException(409, "Inscription impossible pour ce code salarié")
    db.add(Utilisateur(
        code_x3=fiche["code_x3"], nom=fiche["nom"] or "", prenom=fiche["prenom"] or "",
        poste=fiche["poste"] or "", service_code=fiche["service_code"],
        superieur_code=fiche["superieur_code"], email=email,
        telephone=donnees["telephone"], mot_de_passe=donnees["mot_de_passe"], actif=True))
    db.commit()
    return {"message": "Compte créé. Vous pouvez maintenant vous connecter."}


@router.post("/connexion")
def connexion(c: schemas.Connexion, db=Depends(get_db)):
    email = c.email.lower()
    ECHECS[email] = [t for t in ECHECS[email] if time.time() - t < 900]
    if len(ECHECS[email]) >= 8:
        raise HTTPException(429, "Trop d'essais, réessayez dans 15 minutes")
    u = db.scalar(select(Utilisateur).where(Utilisateur.email == email))
    if not u or not verifier(c.mot_de_passe, u.mot_de_passe):
        ECHECS[email].append(time.time())
        raise HTTPException(401, "E-mail ou mot de passe incorrect")
    if not u.actif:
        raise HTTPException(403, "Compte désactivé. Contactez l'administrateur")
    verifier_sage(db, u)
    ECHECS.pop(email, None)
    return {"jeton": creer_jeton(u), "utilisateur": schemas.utilisateur(u)}


@router.get("/moi")
def moi(u=Depends(courant)):
    return schemas.utilisateur(u)


@router.get("/moi/superieur")
def mon_superieur(u=Depends(courant), db=Depends(get_db)):
    if not u.superieur_code:
        return None
    code = u.superieur_code
    compte = db.scalar(select(Utilisateur).where(Utilisateur.code_x3 == code, Utilisateur.actif))
    try:
        fiche = sage.employe(code)  # actif dans Sage RH ?
        actif = fiche is not None
    except Exception:
        log.warning("Vérification Sage impossible pour %s", code, exc_info=True)
        fiche, actif = None, True  # état inconnu : pas d'alerte affichée
    if fiche:
        nom = f"{fiche['prenom'] or ''} {fiche['nom'] or ''}".strip()
        poste = fiche["poste"] or ""
    else:
        ancien = db.scalar(select(Utilisateur).where(Utilisateur.code_x3 == code))
        nom, poste = (ancien.nom_complet, ancien.poste) if ancien else (code, "")
    return {"code_x3": code, "nom": nom, "poste": poste, "actif": actif,
            "a_compte": compte is not None}


@router.get("/utilisateurs/recherche")
def rechercher(q: str, u=Depends(courant), db=Depends(get_db)):
    """Salariés actifs dans Sage RH que l'on peut désigner comme supérieur."""
    q = q.strip()
    if len(q) < 2:
        return []
    try:
        employes = sage.rechercher_employes(q)
    except Exception:
        log.warning("Recherche Sage impossible", exc_info=True)
        raise HTTPException(502, "Sage RH est injoignable, réessayez plus tard")
    employes = [e for e in employes if e["code_x3"] != u.code_x3]
    codes = [e["code_x3"] for e in employes]
    avec_compte = set(db.scalars(select(Utilisateur.code_x3).where(
        Utilisateur.code_x3.in_(codes), Utilisateur.actif)).all()) if codes else set()
    return [{"code_x3": e["code_x3"],
             "nom": f"{e['prenom'] or ''} {e['nom'] or ''}".strip(),
             "poste": e["poste"] or "", "actif": True,
             "a_compte": e["code_x3"] in avec_compte}
            for e in employes]


@router.put("/moi")
def modifier(p: schemas.Profil, u=Depends(courant), db=Depends(get_db)):
    u = db.get(Utilisateur, u.id)
    # superieur_code : absent/None = inchangé ; "" = aucun supérieur
    if p.superieur_code is not None:
        code = p.superieur_code.strip()
        if code:
            if code == u.code_x3:
                raise HTTPException(422, "Vous ne pouvez pas être votre propre supérieur")
            try:
                fiche = sage.employe(code)
            except Exception:
                log.warning("Vérification Sage impossible pour %s", code, exc_info=True)
                raise HTTPException(502, "Sage RH est injoignable, réessayez plus tard")
            if not fiche:
                raise HTTPException(422, "Ce salarié n'est pas actif dans Sage")
        u.superieur_code = code or None
    u.telephone = p.telephone
    email, a_verifier = p.email.lower(), False
    if email != u.email:
        if db.scalar(select(Utilisateur).where(Utilisateur.email == email)):
            raise HTTPException(409, "Adresse déjà utilisée")
        envoyer_code(db, email, {"utilisateur_id": u.id})
        a_verifier = True
    db.commit()
    return {"a_verifier": a_verifier, "utilisateur": schemas.utilisateur(u)}


@router.put("/moi/mot-de-passe")
def changer_mot_de_passe(p: schemas.ChangementMotDePasse, u=Depends(courant),
                         db=Depends(get_db)):
    cle = f"mdp:{u.id}"
    ECHECS[cle] = [t for t in ECHECS[cle] if time.time() - t < 900]
    if len(ECHECS[cle]) >= 5:
        raise HTTPException(429, "Trop d'essais, réessayez dans 15 minutes")
    u = db.get(Utilisateur, u.id)
    if not verifier(p.ancien, u.mot_de_passe):
        ECHECS[cle].append(time.time())
        raise HTTPException(400, "Mot de passe actuel incorrect")
    ECHECS.pop(cle, None)
    if len(p.nouveau) < 8:
        raise HTTPException(422, "Le nouveau mot de passe doit avoir 8 caractères minimum")
    if p.nouveau == p.ancien:
        raise HTTPException(422, "Le nouveau mot de passe doit être différent de l'ancien")
    u.mot_de_passe = hacher(p.nouveau)
    db.commit()
    return {"message": "Mot de passe modifié"}


@router.post("/moi/confirmer-email")
def confirmer_email(c: schemas.Code, u=Depends(courant), db=Depends(get_db)):
    email = c.email.lower()
    v = db.get(Verification, email)
    if not v or v.donnees.get("utilisateur_id") != u.id:
        raise HTTPException(400, "Aucune vérification en cours")
    consommer_code(db, email, c.code)
    u = db.get(Utilisateur, u.id)
    u.email = email
    db.commit()
    return schemas.utilisateur(u)