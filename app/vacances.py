"""Poste de responsable vacant : l'envoi est bloqué, le RH est prévenu, puis relance du DGA et du PDG."""
from datetime import datetime, timedelta

from sqlalchemy import select

from . import config, sage
from .db import Utilisateur, VacancePoste
from .mail import notifier


def delai() -> timedelta:
    return timedelta(days=int(config.env("VACANCE_DELAI_JOURS") or 3))


def signaler(db, poste_code: str, titre: str, demandeur: Utilisateur) -> None:
    """Appelée quand un envoi est bloqué. Un seul e-mail RH par poste vacant, même si 50 personnes réessaient."""
    v = db.scalar(select(VacancePoste).where(
        VacancePoste.poste_code == poste_code, VacancePoste.resolue_le.is_(None)))
    if not v:
        v = VacancePoste(poste_code=poste_code, titre=titre or poste_code)
        db.add(v)
    v.nb_blocages = (v.nb_blocages or 0) + 1
    envoyer_rh = v.rh_le is None and bool(config.env("RH_EMAIL"))
    if envoyer_rh:
        v.rh_le = datetime.now()
    db.commit()
    if envoyer_rh:
        notifier(config.env("RH_EMAIL"), f"Poste vacant à renseigner dans X3 : {v.titre}",
                 f"Le poste « {v.titre} » (code {poste_code}) n'a aucun titulaire ni intérimaire actif dans Sage.\n\n"
                 f"{demandeur.nom_complet} ({demandeur.poste}) n'a pas pu envoyer sa demande : son responsable "
                 f"hiérarchique est ce poste.\n\n"
                 "Merci de renseigner dans X3 le nouveau titulaire (poste) ou l'intérimaire (champ poste d'intérim). "
                 "Les envois reprendront automatiquement.")


def _liste(poste_code: str) -> str:
    concernes = [x for x in sage.vacants() if x["poste_sup_code"] == poste_code]
    return "\n".join(f"- {x['prenom']} {x['nom']} ({x['poste']}, {x['service']})" for x in concernes) or "-"


def verifier(db, maintenant: datetime | None = None) -> None:
    """Ferme les vacances comblées ; relance le DGA puis le PDG, `delai()` après l'étape précédente."""
    maintenant = maintenant or datetime.now()
    for v in db.scalars(select(VacancePoste).where(VacancePoste.resolue_le.is_(None))):
        if sage.poste_occupe(v.poste_code):
            v.resolue_le = maintenant
            continue
        etape = ("dga", "DGA", v.rh_le) if not v.dga_le else ("pdg", "PDG", v.dga_le) if not v.pdg_le else None
        if not v.rh_le or not etape or maintenant - etape[2] < delai():
            continue
        cle, role, _ = etape
        cible = db.scalar(select(Utilisateur).where(
            Utilisateur.est_dga if cle == "dga" else Utilisateur.est_pdg, Utilisateur.actif))
        if not cible:
            continue
        jours = (maintenant - v.rh_le).days
        notifier(cible.email, f"Retard de traitement : poste vacant « {v.titre} »",
                 f"Bonjour {cible.nom_complet},\n\nNous avons constaté un retard de traitement : le poste "
                 f"« {v.titre} » est vacant depuis {jours} jours (RH prévenu le {v.rh_le:%d/%m/%Y}).\n"
                 f"Salariés sans responsable hiérarchique :\n{_liste(v.poste_code)}\n\n"
                 "Leurs demandes sont bloquées tant que le poste n'est pas renseigné dans X3.")
        setattr(v, f"{cle}_le", maintenant)
    db.commit()