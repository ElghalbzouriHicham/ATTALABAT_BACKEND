import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select

from .. import blocages, config, schemas, workflow,x3
from ..db import Demande, Fichier, Piece, Signature, get_db
from ..securite import courant

router = APIRouter(tags=["demandes"])
MODIFIABLES = ("BROUILLON", "REJETEE")


def lire(db, id: int, u) -> Demande:
    d = db.get(Demande, id)
    # un signataire ne voit la demande qu'à partir du moment où son tour est arrivé
    autorise = d and (u.est_admin or d.demandeur_id == u.id or any(
        s.signataire_id == u.id and s.statut in ("EN_ATTENTE", "APPROUVEE", "REJETEE")
        for s in d.signatures))
    if not autorise:
        raise HTTPException(404, "Demande introuvable")
    return d


def a_moi(db, id: int, u) -> Demande:
    d = db.get(Demande, id)
    if not d or d.demandeur_id != u.id:
        raise HTTPException(404, "Demande introuvable")
    if d.statut not in MODIFIABLES:
        raise HTTPException(409, "Demande non modifiable")
    return d


def construire_pieces(db, u, corps: schemas.DemandeIn) -> list[Piece]:
    if corps.type in ("PROLONGATION", "SOLDE", "MODIFICATION", "ANNULATION") and not corps.pieces:
        raise HTTPException(422, "Sélectionnez au moins une pièce")
    if corps.type == "PROLONGATION":
        from datetime import date
        if not corps.nouvelle_echeance or corps.nouvelle_echeance <= date.today():
            raise HTTPException(422, "La nouvelle échéance doit être une date future")
    if corps.type not in ("PROLONGATION", "SOLDE"):
        return [Piece(type_piece=p.type_piece, numero=p.numero.strip()) for p in corps.pieces]
    # on relit les blocages : le serveur ne fait pas confiance aux données du navigateur
    connus = {(g["regle"], p["numero"]): (g, p)
              for g in blocages.blocages(db, u.service_code, corps.type) for p in g["pieces"]}
    resultat = []
    for p in corps.pieces:
        if (p.regle, p.numero) not in connus:
            raise HTTPException(422, f"La pièce {p.numero} n'est pas un blocage de votre service")
        groupe, ligne = connus[(p.regle, p.numero)]
        resultat.append(Piece(type_piece=groupe["type_piece"], numero=p.numero,
                              regle_code=p.regle, instantane=ligne))
    return resultat


@router.get("/blocages")
def liste_blocages(type: schemas.TypeDemande, u=Depends(courant), db=Depends(get_db)):
    return blocages.blocages(db, u.service_code, type)


@router.post("/demandes", status_code=201)
def creer(corps: schemas.DemandeIn, u=Depends(courant), db=Depends(get_db)):
    pieces = construire_pieces(db, u, corps)
    d = Demande(type=corps.type, demandeur_id=u.id, service_code=u.service_code, motif=corps.motif,
                sujet=x3.sujet(corps.type, [(p.type_piece, p.numero) for p in pieces], corps.sujet),
                nouvelle_echeance=corps.nouvelle_echeance if corps.type == "PROLONGATION" else None,
                info_nom=(corps.info_nom or "").strip() or None if corps.type == "PROLONGATION" else None,
                info_email=str(corps.info_email) if corps.info_email and corps.type == "PROLONGATION" else None,
                condition_prolongation=(corps.condition or "").strip() or None if corps.type == "PROLONGATION" else None,
                pieces=pieces)
    db.add(d)
    db.commit()
    db.refresh(d)
    return schemas.demande(d, True)


@router.get("/demandes")
def mes_demandes(u=Depends(courant), db=Depends(get_db)):
    q = select(Demande).where(Demande.demandeur_id == u.id).order_by(Demande.id.desc())
    return [schemas.demande(d) for d in db.scalars(q)]


@router.get("/a-signer")
def a_signer(u=Depends(courant), db=Depends(get_db)):
    q = (select(Demande).join(Signature).where(
        Signature.signataire_id == u.id, Signature.statut == "EN_ATTENTE").order_by(Demande.id))
    return [schemas.demande(d) for d in db.scalars(q).unique()]


@router.get("/demandes/{id}")
def detail(id: int, u=Depends(courant), db=Depends(get_db)):
    return schemas.demande(lire(db, id, u), True)


@router.delete("/demandes/{id}", status_code=204)
def annuler(id: int, u=Depends(courant), db=Depends(get_db)):
    a_moi(db, id, u).statut = "ANNULEE"
    db.commit()


@router.post("/demandes/{id}/soumettre")
def soumettre(id: int, taches: BackgroundTasks, corps: schemas.Soumettre | None = None,
              u=Depends(courant), db=Depends(get_db)):
    d = a_moi(db, id, u)
    workflow.soumettre(db, d, taches, corps.superieur_email if corps else None)
    return schemas.demande(d, True)


@router.post("/demandes/{id}/decision")
def decision(id: int, corps: schemas.Decision, taches: BackgroundTasks,
             u=Depends(courant), db=Depends(get_db)):
    d = lire(db, id, u)
    etape = next((s for s in d.signatures
                  if s.statut == "EN_ATTENTE" and s.signataire_id == u.id), None)
    if not etape:
        raise HTTPException(403, "Ce n'est pas votre tour de signer")
    return schemas.demande(
        workflow.decider(db, etape, corps.approuve, corps.commentaire, "web", taches,
                         corps.definitive, corps.echeance), True)


@router.post("/demandes/{id}/fichiers", status_code=201)
def joindre(id: int, fichier: UploadFile, u=Depends(courant), db=Depends(get_db)):
    d = a_moi(db, id, u)
    nom = Path(fichier.filename or "").name[:200]
    ext = Path(nom).suffix.lower()
    if ext not in config.EXTENSIONS:
        raise HTTPException(422, "Format non accepté (PDF, image, Word, Excel)")
    contenu = fichier.file.read(config.MAX_FICHIER + 1)
    if len(contenu) > config.MAX_FICHIER:
        raise HTTPException(413, "Fichier trop volumineux")
    if len(d.fichiers) >= 10:
        raise HTTPException(409, "10 fichiers maximum par demande")
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    chemin = uuid.uuid4().hex + ext
    (config.UPLOAD_DIR / chemin).write_bytes(contenu)
    d.fichiers.append(Fichier(nom=nom, chemin=chemin, taille=len(contenu)))
    db.commit()
    return schemas.demande(d, True)


def envoyer_fichier(d: Demande, fichier_id: int) -> FileResponse:
    f = next((f for f in d.fichiers if f.id == fichier_id), None)
    if not f:
        raise HTTPException(404, "Fichier introuvable")
    chemin = (config.UPLOAD_DIR / f.chemin).resolve()
    if not chemin.is_file():
        # cause fréquente : UPLOAD_DIR relatif et backend lancé depuis un autre dossier
        logging.getLogger("uvicorn.error").error("Pièce jointe %s introuvable : %s", f.id, chemin)
        raise HTTPException(404, "Le fichier n'est plus sur le serveur (dossier des pièces jointes différent ?)")
    return FileResponse(chemin, filename=f.nom)


@router.get("/demandes/{id}/fichiers/{fichier_id}")
def telecharger(id: int, fichier_id: int, u=Depends(courant), db=Depends(get_db)):
    return envoyer_fichier(lire(db, id, u), fichier_id)
