import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import config
from .db import Utilisateur, get_db

bearer = HTTPBearer(auto_error=False)


def hacher(mot_de_passe: str) -> str:
    sel = secrets.token_bytes(16)
    cle = hashlib.scrypt(mot_de_passe.encode(), salt=sel, n=2**14, r=8, p=1)
    return f"{sel.hex()}:{cle.hex()}"


def verifier(mot_de_passe: str, stocke: str) -> bool:
    sel, cle = stocke.split(":")
    essai = hashlib.scrypt(mot_de_passe.encode(), salt=bytes.fromhex(sel), n=2**14, r=8, p=1)
    return hmac.compare_digest(essai.hex(), cle)


def empreinte(valeur: str) -> str:
    return hashlib.sha256(valeur.encode()).hexdigest()


def creer_jeton(u: Utilisateur) -> str:
    fin = datetime.now(timezone.utc) + timedelta(hours=9)
    return jwt.encode({"sub": str(u.id), "exp": fin}, config.JWT_SECRET, algorithm="HS256")


def courant(cred: HTTPAuthorizationCredentials = Depends(bearer), db=Depends(get_db)) -> Utilisateur:
    try:
        uid = int(jwt.decode(cred.credentials, config.JWT_SECRET, algorithms=["HS256"])["sub"])
    except Exception:
        raise HTTPException(401, "Session expirée, reconnectez-vous")
    u = db.get(Utilisateur, uid)
    if not u or not u.actif:
        raise HTTPException(401, "Compte inactif")
    return u


def admin(u: Utilisateur = Depends(courant)) -> Utilisateur:
    if not u.est_admin:
        raise HTTPException(403, "Réservé à l'administrateur")
    return u
