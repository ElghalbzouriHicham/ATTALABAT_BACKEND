from datetime import date, datetime

from sqlalchemy import (JSON, Boolean, Date, DateTime, ForeignKey, Integer, LargeBinary, String,
                        Text, create_engine, func)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config



class Base(DeclarativeBase):
    pass


class TimestampMixin:
    create_date: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False)
    update_date: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

args = {"check_same_thread": False} if config.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(config.DATABASE_URL, pool_pre_ping=True, connect_args=args)
Session = sessionmaker(engine, expire_on_commit=False)


def get_db():
    with Session() as session:
        yield session




class Service(TimestampMixin,Base):
    __tablename__ = "services"
    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    intitule: Mapped[str] = mapped_column(String(150))
    responsable_code: Mapped[str | None] = mapped_column(String(30))


class Utilisateur(TimestampMixin,Base):
    __tablename__ = "utilisateurs"
    id: Mapped[int] = mapped_column(primary_key=True)
    code_x3: Mapped[str] = mapped_column(String(30), unique=True)
    nom: Mapped[str] = mapped_column(String(100))
    prenom: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(190), unique=True)
    telephone: Mapped[str] = mapped_column(String(30))
    poste: Mapped[str] = mapped_column(String(150), default="")
    service_code: Mapped[str | None] = mapped_column(String(30))
    superieur_code: Mapped[str | None] = mapped_column(String(30))
    mot_de_passe: Mapped[str] = mapped_column(String(255))
    actif: Mapped[bool] = mapped_column(Boolean, default=False)
    est_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    est_dga: Mapped[bool] = mapped_column(Boolean, default=False)
    est_pdg: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def nom_complet(self) -> str:
        return f"{self.prenom} {self.nom}".strip()


class Verification(TimestampMixin,Base):
    """Code envoyé par e-mail (inscription ou changement d'adresse)."""
    __tablename__ = "verifications"
    email: Mapped[str] = mapped_column(String(190), primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    donnees: Mapped[dict] = mapped_column(JSON)
    essais: Mapped[int] = mapped_column(Integer, default=0)
    expire_le: Mapped[datetime] = mapped_column(DateTime)


class RegleBlocage(TimestampMixin,Base):
    __tablename__ = "regles_blocage"
    code: Mapped[str] = mapped_column(String(50), primary_key=True)
    libelle: Mapped[str] = mapped_column(String(150))
    type_piece: Mapped[str] = mapped_column(String(20))
    service_code: Mapped[str | None] = mapped_column(String(30))
    types_demande: Mapped[list] = mapped_column(JSON)
    delai_jours: Mapped[int] = mapped_column(Integer)
    actif: Mapped[bool] = mapped_column(Boolean, default=True)


class Demande(TimestampMixin,Base):
    __tablename__ = "demandes"
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(20))
    demandeur_id: Mapped[int] = mapped_column(ForeignKey("utilisateurs.id"))
    service_code: Mapped[str | None] = mapped_column(String(30))
    motif: Mapped[str] = mapped_column(Text)
    nouvelle_echeance: Mapped[date | None] = mapped_column(Date)
        # création dans Sage X3 (robot) : sujet affiché + suivi
    sujet: Mapped[str | None] = mapped_column(String(300))
    x3_statut: Mapped[str | None] = mapped_column(String(20))   # EN_COURS | NUMERO_RECU | CREEE | ERREUR
    x3_numero: Mapped[str | None] = mapped_column(String(60))
    x3_erreur: Mapped[str | None] = mapped_column(Text)
    x3_envoye_le: Mapped[datetime | None] = mapped_column(DateTime)
    x3_fichier_id: Mapped[int | None] = mapped_column(Integer)  # PDF de la demande X3 (table pieces_jointes)
    info_nom: Mapped[str | None] = mapped_column(String(120))
    info_email: Mapped[str | None] = mapped_column(String(200))
    condition_prolongation: Mapped[str | None] = mapped_column(Text)
    echeance_validee: Mapped[date | None] = mapped_column(Date)
    statut: Mapped[str] = mapped_column(String(20), default="BROUILLON")
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # poste du responsable vacant : e-mail du supérieur saisi par le demandeur (mentionné partout)
    resp_saisi_email: Mapped[str | None] = mapped_column(String(200))
    resp_saisi_nom: Mapped[str | None] = mapped_column(String(120))
    postes_vacants: Mapped[str | None] = mapped_column(String(400))
    demandeur: Mapped[Utilisateur] = relationship()
    pieces: Mapped[list["Piece"]] = relationship(cascade="all, delete-orphan")
    signatures: Mapped[list["Signature"]] = relationship(
        cascade="all, delete-orphan", order_by="Signature.cycle, Signature.ordre",
        back_populates="demande")
    fichiers: Mapped[list["Fichier"]] = relationship(cascade="all, delete-orphan")
    cycle: Mapped[int] = mapped_column(Integer, default=0)


class Piece(TimestampMixin,Base):
    __tablename__ = "demande_pieces"
    id: Mapped[int] = mapped_column(primary_key=True)
    demande_id: Mapped[int] = mapped_column(ForeignKey("demandes.id"))
    type_piece: Mapped[str] = mapped_column(String(20))
    numero: Mapped[str] = mapped_column(String(60))
    regle_code: Mapped[str | None] = mapped_column(String(50))
    instantane: Mapped[dict | None] = mapped_column(JSON)


class Signature(TimestampMixin,Base):
    __tablename__ = "signatures"
    id: Mapped[int] = mapped_column(primary_key=True)
    demande_id: Mapped[int] = mapped_column(ForeignKey("demandes.id"))
    cycle: Mapped[int] = mapped_column(Integer)
    ordre: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(60))
    signataire_id: Mapped[int] = mapped_column(ForeignKey("utilisateurs.id"))
    statut: Mapped[str] = mapped_column(String(20), default="A_VENIR")
    commentaire: Mapped[str | None] = mapped_column(Text)
    signe_le: Mapped[datetime | None] = mapped_column(DateTime)
    canal: Mapped[str | None] = mapped_column(String(10))  # web | email
    jeton_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    jeton_expire: Mapped[datetime | None] = mapped_column(DateTime)
    echeance_proposee: Mapped[date | None] = mapped_column(Date)
    signataire: Mapped[Utilisateur] = relationship()
    demande: Mapped[Demande] = relationship(back_populates="signatures")

# --- journal de la création dans Sage X3 : chaque étape entre Attalabat et le robot est tracée ---
class JournalX3(Base):
    __tablename__ = "journal_x3"
    id: Mapped[int] = mapped_column(primary_key=True)
    demande_id: Mapped[int] = mapped_column(ForeignKey("demandes.id"), index=True)
    evenement: Mapped[str] = mapped_column(String(30))
    detail: Mapped[str | None] = mapped_column(Text)
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

class Fichier(TimestampMixin,Base):
    __tablename__ = "pieces_jointes"
    id: Mapped[int] = mapped_column(primary_key=True)
    demande_id: Mapped[int] = mapped_column(ForeignKey("demandes.id"))
    nom: Mapped[str] = mapped_column(String(200))
    chemin: Mapped[str] = mapped_column(String(100))
    taille: Mapped[int] = mapped_column(Integer)


# --- intervention du service juridique ---
class Intervention(TimestampMixin,Base):
    __tablename__ = "interventions"
    id: Mapped[int] = mapped_column(primary_key=True)
    demande_id: Mapped[int] = mapped_column(ForeignKey("demandes.id"))
    pdg_id: Mapped[int] = mapped_column(ForeignKey("utilisateurs.id"))
    motif: Mapped[str] = mapped_column(Text)
    statut: Mapped[str] = mapped_column(String(20), default="OUVERTE")  # OUVERTE | CLOTUREE
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    juriste_id: Mapped[int | None] = mapped_column(ForeignKey("utilisateurs.id"))
    rapport: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    cloturee_le: Mapped[datetime | None] = mapped_column(DateTime)

    demande: Mapped[Demande] = relationship()
    pdg: Mapped[Utilisateur] = relationship(foreign_keys=[pdg_id])
    juriste: Mapped[Utilisateur | None] = relationship(foreign_keys=[juriste_id])
    avertis: Mapped[list["Averti"]] = relationship(cascade="all, delete-orphan")


class Averti(TimestampMixin,Base):
    __tablename__ = "intervention_avertis"
    intervention_id: Mapped[int] = mapped_column(ForeignKey("interventions.id"), primary_key=True)
    utilisateur_id: Mapped[int] = mapped_column(ForeignKey("utilisateurs.id"), primary_key=True)

    utilisateur: Mapped[Utilisateur] = relationship()


# --- signature scannée des utilisateurs (PNG à fond transparent) ---
class ImageSignature(TimestampMixin, Base):
    """Historique : à chaque changement on ajoute une ligne, les anciens documents gardent la leur."""
    __tablename__ = "images_signature"
    id: Mapped[int] = mapped_column(primary_key=True)
    utilisateur_id: Mapped[int] = mapped_column(ForeignKey("utilisateurs.id"), index=True)
    png: Mapped[bytes] = mapped_column(LargeBinary(2**24))  # MEDIUMBLOB sous MySQL
    cree_le: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

# --- postes de responsable vacants (blocage + escalade RH -> DGA -> PDG) ---
class VacancePoste(TimestampMixin,Base):
    __tablename__ = "vacances_poste"
    id: Mapped[int] = mapped_column(primary_key=True)
    poste_code: Mapped[str] = mapped_column(String(30), index=True)
    titre: Mapped[str] = mapped_column(String(200), default="")
    ouverte_le: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    rh_le: Mapped[datetime | None] = mapped_column(DateTime)    # e-mail au responsable RH
    dga_le: Mapped[datetime | None] = mapped_column(DateTime)   # relance au DGA
    pdg_le: Mapped[datetime | None] = mapped_column(DateTime)   # relance au PDG
    resolue_le: Mapped[datetime | None] = mapped_column(DateTime)
    nb_blocages: Mapped[int] = mapped_column(Integer, default=0)