import logging
import smtplib
import mimetypes
import ssl
from email.message import EmailMessage

from . import config

log = logging.getLogger("attalabat")
BOITE_DEMO: list[tuple[str, str, str]] = []  # utilisé par les tests
PJ_DEMO: list[list[str]] = []  # noms des pièces jointes, dans le même ordre que BOITE_DEMO


def envoyer(destinataire: str, sujet: str, corps: str, pieces: list[tuple[str, bytes]] | None = None) -> None:
    """pieces : liste de (nom du fichier, contenu) jointes au message."""
    if not config.SMTP_HOST:
        BOITE_DEMO.append((destinataire, sujet, corps))
        PJ_DEMO.append([nom for nom, _ in pieces or []])
        joints = f"\n[pièces jointes : {', '.join(PJ_DEMO[-1])}]" if pieces else ""
        print(f"\n--- E-mail (démo) à {destinataire} : {sujet}\n{corps}{joints}\n---", flush=True)
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.SMTP_FROM, destinataire, sujet
    msg.set_content(corps)
    for nom, contenu in pieces or []:
        type_mime, _ = mimetypes.guess_type(nom)
        principal, _, secondaire = (type_mime or "application/octet-stream").partition("/")
        msg.add_attachment(contenu, maintype=principal, subtype=secondaire, filename=nom)
    with connexion_smtp() as s:
        s.send_message(msg)

def connexion_smtp() -> smtplib.SMTP:
    contexte = ssl.create_default_context()  # vérifie le certificat du serveur
    if config.SMTP_SECURITE == "ssl":
        s = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=20, context=contexte)
    else:
        s = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20)
        if config.SMTP_SECURITE == "starttls":
            s.starttls(context=contexte)
    if config.SMTP_USER:
        s.login(config.SMTP_USER, config.SMTP_PASSWORD)
    return s


def notifier(destinataire: str, sujet: str, corps: str, pieces: list[tuple[str, bytes]] | None = None) -> None:
    """Notification non bloquante : la demande reste visible dans « À signer »."""
    try:
        envoyer(destinataire, sujet, corps, pieces)
    except Exception:
        log.exception("E-mail non envoyé à %s", destinataire)