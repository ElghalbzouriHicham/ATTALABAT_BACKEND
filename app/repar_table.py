from sqlalchemy import inspect, text

from app.db import engine

COLONNES = {"resp_saisi_email": "VARCHAR(200)", "resp_saisi_nom": "VARCHAR(120)", "postes_vacants": "VARCHAR(400)"}
existantes = {c["name"] for c in inspect(engine).get_columns("demandes")}
with engine.begin() as cx:
    for nom, type_ in COLONNES.items():
        if nom not in existantes:
            cx.execute(text(f"ALTER TABLE demandes ADD COLUMN {nom} {type_} NULL"))
print("demandes :", ", ".join(c["name"] for c in inspect(engine).get_columns("demandes")))