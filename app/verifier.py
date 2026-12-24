"""Teste toutes les connexions sans rien modifier : python -m app.verifier"""
from sqlalchemy import create_engine, text

from . import blocages, config, mail, sage


def essai(nom, fonction):
    try:
        print(f"[OK]     {nom} : {fonction()}")
    except Exception as e:
        print(f"[ERREUR] {nom} : {type(e).__name__} : {e}")


def mysql():
    with create_engine(config.DATABASE_URL).connect() as c:
        c.execute(text("SELECT 1"))
    return "connexion réussie"


def smtp():
    if not config.SMTP_HOST:
        return "non configuré (mode console)"
    with mail.connexion_smtp():
        return "connexion et authentification réussies (aucun e-mail envoyé)"


def api():
    lignes = sage.controle_montant()
    champs = list(lignes[0]) if lignes else []
    return f"{len(lignes)} lignes, champs reçus : {champs}"


if __name__ == "__main__":
    print(f"SAGE_MODE = {config.SAGE_MODE}")
    essai("MySQL", mysql)
    essai("E-mail", smtp)
    if config.SAGE_MODE != "demo":
        essai("RH (ZSERVICES)", lambda: f"{len(sage.services())} services")
        essai("RH (XSAL actifs)", lambda: sage.executer(
            config.SAGE_RH_ODBC,
            "SELECT COUNT(*) AS n FROM jbelrh.JBELRH.XSAL WHERE XFLG_0 = 2")[0]["n"])
        for code in blocages.SQL:
            essai(f"X3 {code}", lambda: f"{len(sage.requete_x3(blocages.SQL[code]))} lignes")
        essai("API contrôle montant", api)