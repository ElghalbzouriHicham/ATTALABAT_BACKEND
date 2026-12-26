from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .blocages import initialiser_regles
from .db import Base, Session, engine
from .routes import admin, comptes, demandes, email, evolutions, juridique, archives,signature,hierarchie,x3 as routes_x3
import asyncio
import logging 
from . import vacances, x3
def controle_vacances() -> None:
    with Session() as db:
        vacances.verifier(db)


async def surveiller_vacances():
    """Chaque heure : ferme les vacances comblées, relance le DGA puis le PDG après 3 jours."""
    while True:
        try:
            await asyncio.to_thread(controle_vacances)
        except Exception:
            logging.getLogger("attalabat").exception("Contrôle des postes vacants en échec")
        await asyncio.sleep(3600)

def controle_x3() -> None:
    with Session() as db:
        x3.surveiller(db)


async def surveiller_x3():
    """Toutes les 10 s : récupère les PDF de demandes X3 arrivés dans le dossier d'impression."""
    while True:
        try:
            if x3.actif():
                await asyncio.to_thread(controle_x3)
        except Exception:
            logging.getLogger("attalabat").exception("Surveillance du dossier X3 en échec")
        await asyncio.sleep(10)


@asynccontextmanager
async def demarrage(app: FastAPI):
    Base.metadata.create_all(engine)  # ensuite : utiliser Alembic pour les évolutions
    with Session() as db:
        initialiser_regles(db)
    taches = [asyncio.create_task(surveiller_vacances()), asyncio.create_task(surveiller_x3())]
    yield
    for t in taches:
        t.cancel()


app = FastAPI(title="Attalabat", lifespan=demarrage)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:4200",
        "http://192.168.1.211:4200"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for module in (comptes, demandes, email, admin, evolutions, juridique, archives,signature,hierarchie, routes_x3):
    app.include_router(module.router, prefix="/api")

