"""Premier administrateur : python -m app.cli admin CODE_SALARIE (après son inscription)."""
import sys

from sqlalchemy import select

from .db import Session, Utilisateur

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "admin":
        sys.exit("Usage : python -m app.cli admin CODE_SALARIE")
    with Session() as db:
        u = db.scalar(select(Utilisateur).where(Utilisateur.code_x3 == sys.argv[2]))
        if not u:
            sys.exit("Ce salarié n'est pas encore inscrit")
        u.actif = u.est_admin = True
        db.commit()
        print(f"{u.nom_complet} est administrateur")
