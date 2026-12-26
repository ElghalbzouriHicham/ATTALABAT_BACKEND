"""Circuit : demandeur -> supérieur (YSUP_0) -> responsable de service -> DGA -> PDG."""
import secrets
from datetime import date, datetime, timedelta

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import func, select, update

from . import config, sage, vacances, x3
from .db import Demande, Service, Signature, Utilisateur, ImageSignature
from .mail import notifier
from .securite import empreinte

ROLE_FINAL = "PDG (définitive)"

def etapes_circuit(db, demandeur: Utilisateur) -> list[dict]:
    """Circuit DYNAMIQUE du demandeur, avec les anomalies éventuelles (utilisé pour envoyer ET pour l'aperçu).

    - salarié : responsable du poste -> responsable de service -> DGA -> PDG
    - responsable hiérarchique : responsable de service -> DGA -> PDG
    - responsable de service : DGA -> PDG
    Chaque entrée : role, user (ou None), nom, poste, interim, anomalie (None si tout va bien), vacant (poste).
    """
    fiche = sage.employe(demandeur.code_x3)
    if not fiche:
        raise HTTPException(409, "Votre fiche n'est plus active dans Sage")
    demandeur.service_code = fiche["service_code"]

    service = db.get(Service, demandeur.service_code) if demandeur.service_code else None
    dga = db.scalar(select(Utilisateur).where(Utilisateur.est_dga, Utilisateur.actif))
    pdg = db.scalar(select(Utilisateur).where(Utilisateur.est_pdg, Utilisateur.actif))
    if not pdg or not dga:
        raise HTTPException(409, "L'administrateur doit d'abord désigner le DGA et le PDG")

    def entree(role, u, anomalie=None, interim=False, vacant=None, poste=""):
        return {"role": role, "user": u, "nom": u.nom_complet if u else None, "interim": interim,
                "poste": poste or (u.poste if u else ""), "anomalie": anomalie, "vacant": vacant}

    def compte(code, role, libelle):
        u = db.scalar(select(Utilisateur).where(Utilisateur.code_x3 == code, Utilisateur.actif))
        if u:
            return entree(role, u)
        return entree(role, None, f"{libelle} n'a pas encore de compte Attalabat actif", poste=code)

    etapes = []
    if demandeur.id not in (pdg.id, dga.id):
        resp_code = service.responsable_code if service else None
        if not resp_code:
            raise HTTPException(409, "Aucun responsable désigné pour votre service")
        # le responsable de service passe directement au DGA ; un responsable hiérarchique saute son propre niveau
        if demandeur.code_x3 != resp_code:
            if not sage.est_responsable(demandeur.code_x3):
                etapes.append(responsable_du_poste(db, demandeur))
            etapes.append(compte(resp_code, "Responsable de service", "Le responsable de service"))
        etapes.append(entree("DGA", dga))
    etapes.append(entree("PDG", pdg))
    return [e for e in etapes if e]


def responsable_du_poste(db, demandeur: Utilisateur) -> dict | None:
    """Titulaire (ou intérimaire) actif du poste supérieur, calculé dans Sage à chaque envoi."""
    r = sage.responsable(demandeur.code_x3)
    demandeur.superieur_code = r["codes"][0] if r["codes"] else None
    if r["statut"] == "AUCUN":
        return None
    role = "Responsable hiérarchique"
    if r["statut"] == "VACANT":
        return {"role": role, "user": None, "nom": None, "interim": False, "poste": r["poste"], "vacant": r["poste_code"],
                "anomalie": f"Le poste « {r['poste']} » est vacant : aucun titulaire ni intérimaire actif dans Sage"}
    comptes = {u.code_x3: u for u in db.scalars(
        select(Utilisateur).where(Utilisateur.code_x3.in_(r["codes"]), Utilisateur.actif))}
    for code in r["codes"]:  # plusieurs titulaires : le premier qui a un compte Attalabat
        if code in comptes:
            demandeur.superieur_code = code
            u = comptes[code]
            return {"role": role, "user": u, "nom": u.nom_complet, "interim": r["interim"],
                    "poste": r["poste"] or u.poste, "anomalie": None, "vacant": None}
    return {"role": role, "user": None, "nom": None, "interim": r["interim"], "poste": r["poste"], "vacant": None,
            "anomalie": "Le responsable de votre poste n'a pas encore de compte Attalabat actif"}


def chaine(db, demandeur: Utilisateur, suppleant: str | None = None) -> tuple[list[tuple[str, Utilisateur]], dict | None]:
    """Circuit réel. Poste du responsable vacant : le demandeur saisit l'e-mail de son supérieur (aucun blocage),
    le RH est prévenu ; la saisie est renvoyée pour être mémorisée et mentionnée dans les e-mails."""
    etapes = etapes_circuit(db, demandeur)
    for e in etapes:
        if e["anomalie"] and not e["vacant"]:
            raise HTTPException(409, e["anomalie"])

    saisie = None
    for e in etapes:
        if not e["vacant"]:
            continue
        email = (suppleant or "").strip().lower()
        if not email:
            raise HTTPException(409, f"Le poste de votre responsable « {e['poste']} » est vacant : saisissez l'adresse "
                                     "e-mail de votre supérieur pour envoyer la demande.")
        u = db.scalar(select(Utilisateur).where(func.lower(Utilisateur.email) == email, Utilisateur.actif))
        if not u:
            raise HTTPException(409, f"Aucun compte Attalabat actif n'existe avec l'adresse {email} : "
                                     "votre supérieur doit d'abord s'inscrire.")
        if u.id == demandeur.id:
            raise HTTPException(409, "Vous ne pouvez pas être votre propre responsable")
        e.update(user=u, nom=u.nom_complet, anomalie=None)
        saisie = {"email": u.email, "nom": u.nom_complet, "poste": e["poste"], "poste_code": e["vacant"]}

    # une même personne signe une seule fois, à son niveau le plus élevé
    resultat, vus = [], {demandeur.id}
    for e in reversed(etapes):
        if e["user"].id not in vus:
            vus.add(e["user"].id)
            resultat.append((e["role"], e["user"]))
    if saisie:  # le RH est prévenu (un seul e-mail par poste vacant), puis l'escalade DGA / PDG suit son cours
        vacances.signaler(db, saisie["poste_code"], saisie["poste"], demandeur, saisie["nom"], saisie["email"])
    return list(reversed(resultat)), saisie


def note_vacance(d: Demande, destinataire: str = "") -> str:
    """Mention à ajouter dans les e-mails et la demande quand l'adresse du supérieur a été saisie par le demandeur."""
    if not d.resp_saisi_email:
        return ""
    texte = (f"Remarque : le poste « {d.postes_vacants} » est vacant. L'adresse e-mail du responsable hiérarchique "
             f"({d.resp_saisi_nom or ''} <{d.resp_saisi_email}>) a été saisie par le demandeur "
             f"{d.demandeur.nom_complet}, elle ne provient pas de Sage.\n")
    if destinataire.lower() == d.resp_saisi_email.lower():
        texte += (f"Vous recevez cette demande parce que {d.demandeur.nom_complet} vous a désigné comme son responsable "
                  f"hiérarchique, le poste « {d.postes_vacants} » n'ayant aucun titulaire dans Sage.\n")
    return texte


def activer(db, etape: Signature, taches: BackgroundTasks) -> None:
    jeton = secrets.token_urlsafe(32)
    finale = etape.role == ROLE_FINAL
    etape.statut = "EN_ATTENTE"
    etape.jeton_hash = empreinte(jeton)
    # la validation définitive vient après l'exécution : le lien reste valable plus longtemps
    etape.jeton_expire = datetime.now() + (timedelta(days=30) if finale else timedelta(hours=72))
    d = etape.demande
    action = ("Après exécution, donner la validation définitive (lien personnel, valable 30 jours)"
              if finale else "Consulter, approuver ou refuser (lien personnel, valable 72 h)")
    taches.add_task(
        notifier, etape.signataire.email,
        f"Demande n°{d.id} {'à valider définitivement' if finale else 'à signer'} : {d.sujet or d.type}",
        f"Sujet : {d.sujet or d.type}\nDemandeur : {d.demandeur.nom_complet}\nMotif : {d.motif}\n"
        f"{('N° de la demande dans X3 : ' + d.x3_numero + chr(10)) if d.x3_numero else ''}"
        f"{resume_pieces(d)}\n"
        f"{resume_echeances(d)}\n"
        f"{note_vacance(d, etape.signataire.email)}"
        f"{action} :\n{config.FRONTEND_URL}/email/{jeton}",
        joints(d))


MAX_JOINTS = 20 * 1024 * 1024


def joints(d: Demande) -> list[tuple[str, bytes]]:
    """Pièces jointes des e-mails : d'abord le PDF de la demande X3, puis les autres fichiers (plafond de taille)."""
    resultat, total = [], 0
    for f in sorted(d.fichiers, key=lambda f: f.id != d.x3_fichier_id):
        chemin = config.UPLOAD_DIR / f.chemin
        if chemin.is_file() and total + f.taille <= MAX_JOINTS:
            total += f.taille
            resultat.append((f.nom, chemin.read_bytes()))
    return resultat


def resume_pieces(d: Demande) -> str:
    """Les pièces concernées, avec ce que la règle de blocage a trouvé (retard, information)."""
    lignes = []
    for p in d.pieces:
        i = p.instantane or {}
        morceaux = [f"{p.numero} ({p.type_piece})"]
        if i.get("nb_jours") is not None:
            morceaux.append(f"retard de {i['nb_jours']} jours")
        if i.get("info"):
            morceaux.append(str(i["info"]))
        lignes.append("  - " + " · ".join(morceaux))
    return "Pièces :\n" + "\n".join(lignes) if lignes else "Pièces : aucune"

def resume_echeances(d: Demande) -> str:
    """Prolongation : échéance demandée, condition et propositions déjà faites par le circuit."""
    if d.type != "PROLONGATION":
        return ""
    lignes = [f"Échéance demandée : {d.nouvelle_echeance:%d/%m/%Y}"]
    if d.condition_prolongation:
        lignes.append(f"Condition : {d.condition_prolongation}")
    for s in d.signatures:
        if s.cycle == d.cycle and s.echeance_proposee:
            lignes.append(f"Proposition de {s.signataire.nom_complet} ({s.role}) : {s.echeance_proposee:%d/%m/%Y}")
    return "\n".join(lignes) + "\n"


def prevenir_concerne(taches, d: Demande, retenue: date, note: str) -> None:
    """Informe le réel demandeur / consommateur que la demande est prolongée (avec la condition éventuelle)."""
    if not d.info_email:
        return
    condition = f"\nCondition : {d.condition_prolongation}" if d.condition_prolongation else ""
    taches.add_task(
        notifier, d.info_email, f"Prolongation accordée : demande n°{d.id}",
        f"Bonjour {d.info_nom or ''},\n\nLa demande n°{d.id} (pièces : "
        f"{', '.join(p.numero for p in d.pieces) or 'aucune'}), déposée par {d.demandeur.nom_complet}, "
        f"est prolongée jusqu'au {retenue:%d/%m/%Y}.{condition}{note}\n\n"
        "Ce message est envoyé pour information ; merci de tenir compte de cette échéance.")

def soumettre(db, d: Demande, taches: BackgroundTasks, superieur_email: str | None = None) -> None:
    if d.statut not in ("BROUILLON", "REJETEE"):
        raise HTTPException(409, "Cette demande est déjà soumise ou clôturée")
    if not d.demandeur.actif:
        raise HTTPException(409, "Compte inactif")
    if x3.actif() and d.x3_statut != "CREEE":
        raise HTTPException(409, "Créez d'abord la demande dans Sage X3 : le PDF doit être récupéré avant l'envoi")
    exiger_signature(db, d.demandeur)
    etapes, saisie = chaine(db, d.demandeur, superieur_email or d.resp_saisi_email)
    d.resp_saisi_email, d.resp_saisi_nom, d.postes_vacants = (
        (saisie["email"], saisie["nom"], saisie["poste"]) if saisie else (None, None, None))
    d.service_code = d.demandeur.service_code
    d.cycle += 1
    d.statut = "EN_SIGNATURE" if etapes else "APPROUVEE"
    d.signatures.append(Signature(cycle=d.cycle, ordre=0, role="Demandeur", signataire=d.demandeur,
                                  statut="APPROUVEE", signe_le=datetime.now(), canal="web"))
    for ordre, (role, u) in enumerate(etapes, 1):
        d.signatures.append(Signature(cycle=d.cycle, ordre=ordre, role=role, signataire=u,
                                      statut="A_VENIR"))
    db.flush()
    if etapes:
        activer(db, next(s for s in d.signatures if s.cycle == d.cycle and s.ordre == 1), taches)
    db.commit()


def informer(taches, personnes, sujet: str, corps: str) -> None:
    for email in {u.email for u in personnes}:
        taches.add_task(notifier, email, sujet, corps)

def exiger_signature(db, u: Utilisateur) -> None:
    """Avec SIGNATURE_OBLIGATOIRE=1, personne ne signe sans avoir déposé sa signature scannée."""
    if config.env("SIGNATURE_OBLIGATOIRE").lower() in ("1", "true", "oui") and not db.scalar(
            select(ImageSignature.id).where(ImageSignature.utilisateur_id == u.id).limit(1)):
        raise HTTPException(409, f"{u.nom_complet} doit d'abord ajouter sa signature (menu Mon profil)")

def decider(db, etape: Signature, approuve: bool, commentaire: str, canal: str,
            taches: BackgroundTasks, definitive: bool = False, echeance: date | None = None) -> Demande:
    commentaire = (commentaire or "").strip()
    if not approuve and etape.role == ROLE_FINAL:
        raise HTTPException(422, "Le visa est déjà donné : seule la validation définitive est possible")
    if not approuve and not commentaire:
        raise HTTPException(422, "Le motif du refus est obligatoire")
    if approuve:
        exiger_signature(db, etape.signataire)
    proposition, retenue = None, None
    d0 = etape.demande
    if approuve and d0.type == "PROLONGATION" and etape.role != ROLE_FINAL:
        if etape.role == "PDG":
            # le PDG valide l'une des échéances : celle du demandeur ou l'une des propositions (par défaut : celle du demandeur)
            possibles = {d0.nouvelle_echeance} | {x.echeance_proposee for x in d0.signatures
                                                  if x.cycle == d0.cycle and x.echeance_proposee}
            retenue = echeance or d0.nouvelle_echeance
            if retenue not in possibles:
                raise HTTPException(422, "Choisissez l'une des échéances proposées")
        elif echeance:
            if echeance <= date.today():
                raise HTTPException(422, "L'échéance proposée doit être une date future")
            proposition = echeance
    # mise à jour conditionnelle : un double clic ne signe pas deux fois
    pris = db.execute(
        update(Signature).where(Signature.id == etape.id, Signature.statut == "EN_ATTENTE")
        .values(statut="APPROUVEE" if approuve else "REJETEE", commentaire=commentaire or None,
                signe_le=datetime.now(), canal=canal, jeton_hash=None, echeance_proposee=proposition)).rowcount
    if not pris:
        raise HTTPException(409, "Cette étape a déjà été traitée")
    db.refresh(etape)
    d = etape.demande
    if retenue:
        d.echeance_validee = retenue
    suite = [s for s in d.signatures if s.cycle == d.cycle and s.ordre > etape.ordre]
    circuit = [s.signataire for s in d.signatures
               if s.cycle == d.cycle and s.statut == "APPROUVEE" and s.role not in ("PDG", ROLE_FINAL)]
    lien = f"{config.FRONTEND_URL}/demandes/{d.id}"
    note = f"\nCommentaire du PDG : {commentaire}" if commentaire else ""

    if not approuve:
        d.statut = "REJETEE"
        for s in suite:
            s.statut = "ANNULEE"
        informer(taches, [d.demandeur], f"Demande n°{d.id} refusée",
                 f"Refusée par {etape.signataire.nom_complet} : {commentaire}\n{lien}")
    elif suite:
        activer(db, suite[0], taches)
    elif etape.role == "PDG" and not definitive:
        d.statut = "VISEE"
        finale = Signature(cycle=d.cycle, ordre=etape.ordre + 1, role=ROLE_FINAL,
                           signataire=etape.signataire, statut="A_VENIR")
        d.signatures.append(finale)
        db.flush()
        activer(db, finale, taches)
        quand = f"\nÉchéance retenue : {retenue:%d/%m/%Y}" if retenue else ""
        informer(taches, circuit, f"Demande n°{d.id} visée : exécution autorisée",
                 f"Le PDG a donné son visa : l'exécution de la demande est autorisée.{quand}{note}\n{lien}")
        if retenue:
            prevenir_concerne(taches, d, retenue, note)
    else:
        d.statut = "ARCHIVEE"
        if retenue:
            prevenir_concerne(taches, d, retenue, note)
        informer(taches, circuit, f"Demande n°{d.id} validée définitivement",
                 f"La demande est validée définitivement et archivée.{note}\n{lien}")
        codes = {c.strip() for c in config.env("ARCHIVE_MATRICULES").split(",") if c.strip()}
        archivistes = db.scalars(select(Utilisateur).where(
            Utilisateur.code_x3.in_(codes), Utilisateur.actif)).all()
        informer(taches, archivistes, f"Nouveau dossier archivé : demande n°{d.id}",
                 f"Demande n°{d.id} ({d.type}) de {d.demandeur.nom_complet}.\n"
                 f"{config.FRONTEND_URL}/archive/{d.id}")
    db.commit()
    return d