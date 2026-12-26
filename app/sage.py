"""Accès en LECTURE SEULE à Sage (RH et X3). En mode démo : données fictives."""
from datetime import date, timedelta

import httpx
from typing import Optional
from . import config

# Normalisation des titres (espaces insécables, apostrophe typographique, accents/casse ignorés)
_NORM = "LTRIM(RTRIM(REPLACE(REPLACE(CAST({} AS NVARCHAR(300)), NCHAR(160), N' '), NCHAR(8217), N'''')))"
_INTERIM = """CROSS APPLY (SELECT NI = {ni}, NP = {np}) N
OUTER APPLY (
    SELECT TOP 1 Z2.YNUM_0 FROM jbelrh.JBELRH.ZPOSTE Z2
    WHERE {z2} COLLATE Latin1_General_CI_AI = N.NI COLLATE Latin1_General_CI_AI
    ORDER BY Z2.YNUM_0
) PI""".format(ni=_NORM.format("SAL.YPOSTINTER_0"), np=_NORM.format("ZP.YTIT_0"), z2=_NORM.format("Z2.YTIT_0"))
_EST_INTERIM = """NULLIF(N.NI, N'') IS NOT NULL AND PI.YNUM_0 IS NOT NULL
  AND N.NI COLLATE Latin1_General_CI_AI <> ISNULL(N.NP, N'') COLLATE Latin1_General_CI_AI"""


# Fiche d'un salarié actif + poste supérieur (fiche de poste YFICHEPOSTE ; plusieurs fiches : la plus petite)
SQL_EMPLOYE = """
SELECT RTRIM(SAL.XSAL_0) AS code_x3, SAL.XNAMSAL_0 AS nom, SAL.XPRENOM_0 AS prenom,
       RTRIM(SAL.ZPOSTE_0) AS poste_code, RTRIM(F.YPOSTRE_0) AS poste_sup_code,
       Z.YTIT_0 AS poste, B.YTIT_0 AS poste_sup, RTRIM(Z.YSRV_0) AS service_code
FROM jbelrh.JBELRH.XSAL SAL
LEFT JOIN jbelrh.JBELRH.ZPOSTE Z ON Z.YNUM_0 = SAL.ZPOSTE_0
OUTER APPLY (
    SELECT TOP 1 E.YPOSTRE_0
    FROM jbelrh.JBELRH.YFICHEPOSTE E
    WHERE E.ZPOSTE_0 = SAL.ZPOSTE_0
    ORDER BY E.YPOSTRE_0
) F
LEFT JOIN jbelrh.JBELRH.ZPOSTE B ON B.YNUM_0 = F.YPOSTRE_0
WHERE SAL.XFLG_0 = 2 AND SAL.XSAL_0 = ?
"""

# salariés actifs qui occupent un poste (poste propre)
SQL_TITULAIRES = """
SELECT RTRIM(XSAL_0) AS code_x3 FROM jbelrh.JBELRH.XSAL
WHERE XFLG_0 = 2 AND ZPOSTE_0 = ? ORDER BY XSAL_0
"""
# salariés actifs qui assurent l'INTÉRIM d'un poste (poste saisi dans YPOSTINTER_0, retrouvé par son titre)
SQL_INTERIMAIRES = f"""
SELECT RTRIM(SAL.XSAL_0) AS code_x3
FROM jbelrh.JBELRH.XSAL SAL
LEFT JOIN jbelrh.JBELRH.ZPOSTE ZP ON ZP.YNUM_0 = SAL.ZPOSTE_0
{_INTERIM}
WHERE SAL.XFLG_0 = 2 AND {_EST_INTERIM} AND PI.YNUM_0 = ?
ORDER BY SAL.XSAL_0
"""
# postes (propre + intérim) d'un salarié : deux paramètres, le code du salarié deux fois
SQL_POSTES_DE = f"""
SELECT RTRIM(SAL.ZPOSTE_0) AS poste_code FROM jbelrh.JBELRH.XSAL SAL
WHERE SAL.XFLG_0 = 2 AND SAL.XSAL_0 = ? AND SAL.ZPOSTE_0 IS NOT NULL
UNION
SELECT RTRIM(PI.YNUM_0)
FROM jbelrh.JBELRH.XSAL SAL
LEFT JOIN jbelrh.JBELRH.ZPOSTE ZP ON ZP.YNUM_0 = SAL.ZPOSTE_0
{_INTERIM}
WHERE SAL.XFLG_0 = 2 AND SAL.XSAL_0 = ? AND {_EST_INTERIM}
"""
SQL_RECHERCHE = """
SELECT TOP {limite} RTRIM(SAL.XSAL_0) AS code_x3, SAL.XNAMSAL_0 AS nom, SAL.XPRENOM_0 AS prenom, Z.YTIT_0 AS poste
FROM jbelrh.JBELRH.XSAL SAL
LEFT JOIN jbelrh.JBELRH.ZPOSTE Z ON Z.YNUM_0 = SAL.ZPOSTE_0
WHERE SAL.XFLG_0 = 2 AND (SAL.XSAL_0 LIKE ? OR SAL.XNAMSAL_0 LIKE ? OR SAL.XPRENOM_0 LIKE ?
      OR SAL.XPRENOM_0 + ' ' + SAL.XNAMSAL_0 LIKE ? OR SAL.XNAMSAL_0 + ' ' + SAL.XPRENOM_0 LIKE ?)
ORDER BY SAL.XNAMSAL_0, SAL.XPRENOM_0
"""

# un poste est-il le « poste supérieur » d'au moins un autre poste ?
SQL_EST_SUPERIEUR = "SELECT TOP 1 1 AS x FROM jbelrh.JBELRH.YFICHEPOSTE WHERE YPOSTRE_0 = ?"
# salariés actifs dont le poste supérieur n'a AUCUN titulaire actif (ni propre, ni intérim) : « responsable vacant »
SQL_VACANTS = f"""
WITH Interim AS (
    SELECT PI.YNUM_0 AS CodePoste
    FROM jbelrh.JBELRH.XSAL SAL
    LEFT JOIN jbelrh.JBELRH.ZPOSTE ZP ON ZP.YNUM_0 = SAL.ZPOSTE_0
    {_INTERIM}
    WHERE SAL.XFLG_0 = 2 AND {_EST_INTERIM}
), Occupes AS (
    SELECT ZPOSTE_0 AS CodePoste FROM jbelrh.JBELRH.XSAL WHERE XFLG_0 = 2 AND ZPOSTE_0 IS NOT NULL
    UNION
    SELECT CodePoste FROM Interim
)
SELECT RTRIM(SAL.XSAL_0) AS code_x3, SAL.XNAMSAL_0 AS nom, SAL.XPRENOM_0 AS prenom, Z.YTIT_0 AS poste,
       RTRIM(F.YPOSTRE_0) AS poste_sup_code, B.YTIT_0 AS poste_sup, S.YTIT_0 AS service
FROM jbelrh.JBELRH.XSAL SAL
LEFT JOIN jbelrh.JBELRH.ZPOSTE Z ON Z.YNUM_0 = SAL.ZPOSTE_0
LEFT JOIN jbelrh.JBELRH.ZSERVICES S ON S.YNUM_0 = Z.YSRV_0
OUTER APPLY (
    SELECT TOP 1 E.YPOSTRE_0 FROM jbelrh.JBELRH.YFICHEPOSTE E
    WHERE E.ZPOSTE_0 = SAL.ZPOSTE_0 ORDER BY E.YPOSTRE_0
) F
LEFT JOIN jbelrh.JBELRH.ZPOSTE B ON B.YNUM_0 = F.YPOSTRE_0
WHERE SAL.XFLG_0 = 2 AND F.YPOSTRE_0 IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM Occupes O WHERE O.CodePoste = F.YPOSTRE_0)
ORDER BY F.YPOSTRE_0, SAL.XSAL_0
"""
SQL_SERVICES = "SELECT RTRIM(YNUM_0) AS code, YTIT_0 AS intitule FROM jbelrh.JBELRH.ZSERVICES"


def executer(chaine: str, sql: str, *params) -> list[dict]:
    import pyodbc  # importé ici : le mode démo n'a pas besoin du pilote ODBC

    cnx = pyodbc.connect(chaine, timeout=10, readonly=True)
    try:
        cnx.timeout = 60
        cur = cnx.cursor().execute(sql, *params)
        colonnes = [c[0] for c in cur.description]
        return [dict(zip(colonnes, ligne)) for ligne in cur.fetchall()]
    finally:
        cnx.close()


# (code, nom, prénom, supérieur, poste, service)
DEMO = [
    ("S001", "Demandeur", "Amine", "S002", "Acheteur", "ACH"),
    ("S002", "Hierarchique", "Badr", "S003", "Chef d'équipe achats", "ACH"),
    ("S003", "Service", "Chadia", "S004", "Responsable achats", "ACH"),
    ("S004", "Adjoint", "Driss", "S005", "DGA", "DIR"),
    ("S005", "Directeur", "Essam", None, "PDG", "DIR"),
]


def employe(code: str) -> Optional[dict]:
    if config.SAGE_MODE == "demo":
        for c, nom, prenom, sup, poste, service in DEMO:
            if c == code:
                return dict(code_x3=c, nom=nom, prenom=prenom, superieur_code=sup,
                            poste=poste, service_code=service)
        return None
    lignes = executer(config.SAGE_RH_ODBC, SQL_EMPLOYE, code)
    if not lignes:
        return None
    r = responsable(code)
    return {**lignes[0], "superieur_code": r["codes"][0] if r["codes"] else None}


def rechercher_employes(q: str, limite: int = 20) -> list[dict]:
    """Salariés actifs (XFLG_0 = 2) dont le code, le nom ou le prénom contient q."""
    q = q.strip()
    if config.SAGE_MODE == "demo":
        mots = q.lower()
        return [dict(code_x3=c, nom=nom, prenom=prenom, poste=poste)
                for c, nom, prenom, _sup, poste, _srv in DEMO
                if mots in f"{c} {prenom} {nom} {nom} {prenom}".lower()][:limite]
    motif = f"%{q}%"
    return executer(config.SAGE_RH_ODBC, SQL_RECHERCHE.format(limite=int(limite)),
                    motif, motif, motif, motif, motif)


def services() -> list[dict]:
    if config.SAGE_MODE == "demo":
        return [{"code": "ACH", "intitule": "Achats"}, {"code": "DIR", "intitule": "Direction"}]
    return executer(config.SAGE_RH_ODBC, SQL_SERVICES)


def requete_x3(sql: str) -> list[dict]:
    return executer(config.SAGE_X3_ODBC, sql)


def lignes_demo(code_regle: str) -> list[dict]:
    jours = date.today() - timedelta(days=45)
    return [{"piece": f"{code_regle[:6]}-DEMO-{i}", "date": jours, "nb_jours": 45,
             "info": "Donnée fictive"} for i in (1, 2)]


def controle_montant() -> list[dict]:
    reponse = httpx.get(config.API_CONTROLE_MONTANT, timeout=30)
    reponse.raise_for_status()
    donnees = reponse.json()
    if isinstance(donnees, dict):
        donnees = donnees.get("data", [])
    return donnees


def titulaires(poste_code: str, exclu: str = "") -> tuple[list[str], bool]:
    """(codes, intérim) : titulaires actifs du poste ; à défaut, les salariés qui en assurent l'intérim."""
    propres = [t["code_x3"] for t in executer(config.SAGE_RH_ODBC, SQL_TITULAIRES, poste_code)
               if t["code_x3"] != exclu]
    if propres:
        return propres, False
    interim = [t["code_x3"] for t in executer(config.SAGE_RH_ODBC, SQL_INTERIMAIRES, poste_code)
               if t["code_x3"] != exclu]
    return interim, bool(interim)


def responsable(code: str) -> dict:
    """Responsable hiérarchique d'un salarié, déduit de son POSTE dans Sage (jamais choisi à la main).

    statut : OK (titulaire ou intérimaire actif trouvé), VACANT (poste supérieur sans personne),
             AUCUN (aucun poste supérieur défini : sommet de la hiérarchie).
    Si le responsable démissionne, son remplaçant (même poste, actif) ou l'intérimaire prend le relais.
    """
    if config.SAGE_MODE == "demo":
        for c, _, _, sup, _, _ in DEMO:
            if c == code and sup:
                return {"statut": "OK", "codes": [sup], "interim": False, "poste_code": "P_" + sup, "poste": ""}
        return {"statut": "AUCUN", "codes": [], "interim": False, "poste_code": None, "poste": ""}
    fiche = executer(config.SAGE_RH_ODBC, SQL_EMPLOYE, code)
    if not fiche or not fiche[0]["poste_sup_code"]:
        return {"statut": "AUCUN", "codes": [], "interim": False, "poste_code": None, "poste": ""}
    poste_code = fiche[0]["poste_sup_code"]
    codes, interim = titulaires(poste_code, exclu=code)
    return {"statut": "OK" if codes else "VACANT", "codes": codes, "interim": interim,
            "poste_code": poste_code, "poste": fiche[0]["poste_sup"] or poste_code}


def est_responsable(code: str) -> bool:
    """Vrai si le salarié occupe (en propre ou en intérim) un poste qui est le supérieur d'autres postes."""
    if config.SAGE_MODE == "demo":
        return any(sup == code for _, _, _, sup, _, _ in DEMO)
    for ligne in executer(config.SAGE_RH_ODBC, SQL_POSTES_DE, code, code):
        if executer(config.SAGE_RH_ODBC, SQL_EST_SUPERIEUR, ligne["poste_code"]):
            return True
    return False


def poste_occupe(poste_code: str) -> bool:
    """Le poste a-t-il (de nouveau) un titulaire ou un intérimaire actif ?"""
    if config.SAGE_MODE == "demo":
        return False
    return bool(titulaires(poste_code)[0])


def vacants() -> list[dict]:
    """Salariés actifs dont le responsable hiérarchique est vacant (requête d'escalade)."""
    if config.SAGE_MODE == "demo":
        return []
    return executer(config.SAGE_RH_ODBC, SQL_VACANTS)