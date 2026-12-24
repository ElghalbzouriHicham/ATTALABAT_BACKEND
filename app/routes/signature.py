"""Signature scannée de l'utilisateur connecté."""
import base64
import binascii

import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select

from ..db import ImageSignature, get_db
from ..extraction_signature import extraire
from ..securite import courant

router = APIRouter(prefix="/moi/signature", tags=["signature"])
MAX_ENVOI = 8 * 1024 * 1024
MAX_PNG = 400 * 1024
PREFIXE = "data:image/png;base64,"


def en_data_uri(png: bytes) -> str:
    return PREFIXE + base64.b64encode(png).decode()


def derniere(db, utilisateur_id: int) -> ImageSignature | None:
    return db.scalar(select(ImageSignature).where(ImageSignature.utilisateur_id == utilisateur_id)
                     .order_by(ImageSignature.id.desc()).limit(1))


class Enregistrement(BaseModel):
    image: str


@router.get("")
def ma_signature(u=Depends(courant), db=Depends(get_db)):
    s = derniere(db, u.id)
    return {"image": en_data_uri(s.png) if s else None}


@router.post("/apercu")
def apercu(fichier: UploadFile, u=Depends(courant)):
    """Extrait la signature sans rien enregistrer : l'utilisateur vérifie avant de confirmer."""
    contenu = fichier.file.read(MAX_ENVOI + 1)
    if len(contenu) > MAX_ENVOI:
        raise HTTPException(413, "Fichier trop volumineux (8 Mo maximum)")
    try:
        png, methode = extraire(contenu)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"image": en_data_uri(png), "methode": methode}


@router.put("")
def enregistrer(corps: Enregistrement, u=Depends(courant), db=Depends(get_db)):
    if not corps.image.startswith(PREFIXE):
        raise HTTPException(422, "Image invalide")
    try:
        png = base64.b64decode(corps.image[len(PREFIXE):], validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "Image invalide")
    if len(png) > MAX_PNG:
        raise HTTPException(422, "Image trop lourde")
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None or img.ndim != 3 or img.shape[2] != 4 or png[:8] != b"\x89PNG\r\n\x1a\n":
        raise HTTPException(422, "Image invalide : PNG à fond transparent attendu")
    if not (40 <= img.shape[1] <= 1000 and 20 <= img.shape[0] <= 1000) or (img[:, :, 3] > 20).sum() < 50:
        raise HTTPException(422, "Signature vide ou aux dimensions inattendues")
    db.add(ImageSignature(utilisateur_id=u.id, png=png))
    db.commit()
    return {"image": corps.image}