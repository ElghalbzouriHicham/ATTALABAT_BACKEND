"""Une règle = une requête (code, non modifiable par l'utilisateur) + service et délai (en base)."""
import logging
from datetime import date, datetime

from sqlalchemy import select

from . import config, sage
from .db import Demande, Piece, RegleBlocage

log = logging.getLogger("attalabat")

SQL = {
    "FOURNISSEUR_SANS_PJ": """
        SELECT BPSNUM_0 AS piece, XDTCPJ_0 AS date_ref,
               DATEDIFF(DAY, XDTCPJ_0, GETDATE()) AS nb_jours, BPSNAM_0 AS info
        FROM BASE1.BPSUPPLIER
        WHERE CREDAT_0 >= '20241104'
          AND BPSNUM_0 NOT IN (SELECT IDENT1_0 FROM BASE1.AOBJTXT WHERE ABREV_0 IN ('BPS','BPR'))
    """,
    # « NBJ < 2 » porte sur NBPJ_0 ; le délai porte sur NBJ_0
    "BC_SOLDE_NON_ATTACHE": """
        SELECT X.POHNUM_0 AS piece, X.XDATC_0 AS date_ref, X.NBJ_0 AS nb_jours, P.BUY_0 AS info
        FROM BASE1.XPJPOHS X
        LEFT JOIN BASE1.PORDER P ON X.POHNUM_0 = P.POHNUM_0
        WHERE X.NBPJ_0 < 2
    """,
    "DA_EN_RETARD": """
        SELECT PSHNUM_0 AS piece, XDATC_0 AS date_ref,
               DATEDIFF(DAY, XDATC_0, GETDATE()) AS nb_jours, XACH_0 AS info
        FROM BASE1.XDARETC
        ORDER BY PSHNUM_0
    """,
    "BC_SANS_PJ": """
        SELECT NUM_0 AS piece, XDATEC_0 AS date_ref,
               DATEDIFF(DAY, XDATEC_0, GETDATE()) AS nb_jours, BPRNAM_0 AS info
        FROM BASE1.XPOHCSSPJ
        WHERE BPR_0 NOT IN ('T1821','T1833','T2406','T2515','T2517','T2618','T2694','T2708','T3000',
                            'T3048','T3207','T3402','T3544','T3663','T3830','T3851','T4375','T4388',
                            'T6448')
        ORDER BY XDATE_0, XCODE_0
    """,
    "COMPARATIF_NON_RATTACHE": """
        SELECT C.XNUM_0 AS piece, C.XDATC_0 AS date_ref,
               DATEDIFF(DAY, C.XDATC_0, GETDATE()) AS nb_jours, C.XOBS_0 AS info
        FROM BASE1.XCOMFH C
        LEFT JOIN BASE1.AOBJTXT A ON C.XNUM_0 = A.IDENT1_0
        WHERE A.IDENT1_0 IS NULL AND C.XDATC_0 > '20220518'
        ORDER BY C.XNUM_0
    """,
    "BC_SANS_FACTURE": """
        SELECT XCMD_0 AS piece, XDATCMD_0 AS date_ref,
               DATEDIFF(DAY, XDATCMD_0, GETDATE()) AS nb_jours,
               (SELECT TOP 1 XACH_0 FROM BASE1.PORDERQ WHERE POHNUM_0 = XCMD_0) AS info
        FROM BASE1.XDEPFACT
        WHERE XFACT_0 = ''
          AND XCMD_0 NOT IN (SELECT XCMD_0 FROM BASE1.XDEPFACT WHERE XFACT_0 <> '')
          AND XCMD_0 NOT IN (SELECT POHNUM_0 FROM BASE1.PORDERQ
                             WHERE LINCLEFLG_0 = 2 AND RCPQTYSTU_0 < QTYSTU_0)
          AND LEFT(XCMD_0, 3) <> 'CBC'
          AND XFLGANN_0 <> 2
        ORDER BY XDATCMD_0
    """,
}

# code, libellé, type de pièce, délai, types de demande
REGLES = [
    ("FOURNISSEUR_SANS_PJ", "Fournisseurs sans pièces jointes", "FOURNISSEUR", 15, ["PROLONGATION"]),
    ("BC_SOLDE_NON_ATTACHE", "BC soldés non attachés", "BC", 15, ["PROLONGATION", "SOLDE"]),
    ("DA_EN_RETARD", "Demandes d'achat en retard", "DA", 15, ["PROLONGATION", "SOLDE"]),
    ("BC_SANS_PJ", "BC sans pièce jointe", "BC", 15, ["PROLONGATION"]),
    ("COMPARATIF_NON_RATTACHE", "Comparatifs non rattachés", "COMPARATIF", 24, ["PROLONGATION"]),
    ("BC_SANS_FACTURE", "BC sans facture fournisseur", "BC", 30, ["PROLONGATION", "SOLDE"]),
    ("CONTROLE_MONTANT", "Contrôle montant BC / DFF", "BC", 0, ["PROLONGATION"]),
]


def initialiser_regles(db):
    for code, libelle, type_piece, delai, types in REGLES:
        if not db.get(RegleBlocage, code):
            db.add(RegleBlocage(code=code, libelle=libelle, type_piece=type_piece, delai_jours=delai,
                                types_demande=types,
                                service_code="ACH" if config.SAGE_MODE == "demo" else None))
    db.commit()


def en_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def lignes(code: str) -> list[dict]:
    if config.SAGE_MODE == "demo":
        return sage.lignes_demo(code)
    if code == "CONTROLE_MONTANT":
        resultat = []
        for r in sage.controle_montant():
            d = en_date(r.get(config.API_CHAMP_DATE))
            resultat.append({"piece": r.get(config.API_CHAMP_PIECE), "date": d,
                             "nb_jours": (date.today() - d).days if d else None, "info": ""})
        return resultat
    return [{"piece": r["piece"], "date": en_date(r["date_ref"]), "nb_jours": r["nb_jours"],
             "info": r["info"]} for r in sage.requete_x3(SQL[code])]


def prolongations_en_cours(db) -> set[tuple[str, str]]:
    """Pièces masquées : prolongation approuvée dont la nouvelle échéance n'est pas passée."""
    q = (select(Piece.regle_code, Piece.numero).join(Demande, Demande.id == Piece.demande_id)
         .where(Demande.type == "PROLONGATION", Demande.statut.in_(("APPROUVEE", "VISEE", "ARCHIVEE")),
                Demande.nouvelle_echeance >= date.today()))
    return {(r, n) for r, n in db.execute(q)}


def blocages(db, service_code: str | None, type_demande: str) -> list[dict]:
    if not service_code:
        return []
    regles = db.scalars(select(RegleBlocage).where(
        RegleBlocage.service_code == service_code, RegleBlocage.actif)).all()
    masquees = prolongations_en_cours(db)
    groupes = []
    for regle in regles:
        if type_demande not in regle.types_demande:
            continue
        groupe = {"regle": regle.code, "libelle": regle.libelle, "type_piece": regle.type_piece,
                  "delai_jours": regle.delai_jours, "pieces": [], "erreur": None}
        try:
            vues = set()
            for ligne in lignes(regle.code):
                numero = str(ligne["piece"] or "").strip()
                nb = ligne["nb_jours"]
                if (not numero or numero in vues or (regle.code, numero) in masquees
                        or (nb is not None and nb <= regle.delai_jours)):
                    continue
                vues.add(numero)
                groupe["pieces"].append({
                    "numero": numero, "date": ligne["date"].isoformat() if ligne["date"] else None,
                    "nb_jours": nb, "info": str(ligne["info"] or "").strip()})
        except Exception:
            # une source en panne ne doit pas cacher les autres blocages
            log.exception("Règle %s en échec", regle.code)
            groupe["erreur"] = "Source indisponible, réessayez plus tard"
        groupes.append(groupe)
    return groupes
