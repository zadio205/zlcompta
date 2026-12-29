import unicodedata
import math
import os
from contextlib import contextmanager
from pathlib import Path
from sqlalchemy import Float, Text, create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.types import TypeDecorator

_env_data_dir = os.environ.get("ZLCOMPTA_DATA_DIR", "").strip()
if _env_data_dir:
    DATA_DIR = Path(_env_data_dir).expanduser().resolve()
else:
    DATA_DIR = Path(__file__).resolve().parent.parent / "data"

DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "zlcompta.db"
DOSSIERS_DIR = DATA_DIR / "dossiers"
DOSSIERS_DIR.mkdir(parents=True, exist_ok=True)
BACKUPS_DIR = DATA_DIR / "backups"
BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR = DATA_DIR / "logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 15},
    echo=False,
)


def fold_text(value) -> str:
    """Texte sans accents ni majuscules, pour les recherches (« Société » se trouve avec « societe »)."""
    text_value = unicodedata.normalize("NFD", str(value or "").lower())
    return "".join(ch for ch in text_value if not unicodedata.combining(ch))


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, _connection_record):
    dbapi_connection.create_function("fold_text", 1, fold_text, deterministic=True)
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA busy_timeout=15000;")
        cursor.execute("PRAGMA foreign_keys=ON;")
    finally:
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


class NotANumber(ValueError):
    """Montant illisible (« NaN » ou infini)."""


class FiniteFloat(TypeDecorator):
    """Nombre décimal de toutes les tables. SQLite rangerait NaN comme une valeur vide, qui bloque ensuite les écrans."""

    impl = Float
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and not math.isfinite(value):
            raise NotANumber("Montant illisible : un nombre est attendu.")
        return value


class EncryptedText(TypeDecorator):
    """
    Secret chiffré dans la base, en clair seulement en mémoire.

    Illisible (base copiée d'un autre poste sans sa clé), il se lit vide : l'écran redemande la saisie au lieu de planter.
    """

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        from .secret_store import encrypt_secret, is_encrypted

        return value if not value or is_encrypted(value) else encrypt_secret(value)

    def process_result_value(self, value, dialect):
        from .secret_store import UnreadableSecret, decrypt_secret

        try:
            return decrypt_secret(value or "")
        except UnreadableSecret:
            return ""


class LineAmount(FiniteFloat):
    """
    Débit ou crédit d'une ligne, toujours enregistré au centime exact (la base refuse le reste).

    Une valeur vide, laissée par un ancien NaN, se lit zéro.
    """

    cache_ok = True

    def process_bind_param(self, value, dialect):
        value = super().process_bind_param(value, dialect)
        return None if value is None else round(value, 2)

    def process_result_value(self, value, dialect):
        return 0.0 if value is None else value


def take_write_lock(db, company_id: int) -> None:
    """Réserve l'écriture jusqu'au commit, avant de lire une valeur dont la suivante dépend (numéro, dernier bloc).

    Mise à jour sans effet : sous SQLite elle prend le verrou d'écriture de la base, y compris face au
    serveur MCP qui tourne dans un autre processus.
    """
    db.execute(text("UPDATE companies SET id = id WHERE id = :id"), {"id": company_id})


# Pièces et opérations qui pointent vers une écriture, avec ce qu'elles redeviennent si l'écriture disparaît.
_ENTRY_LINKS = {
    "ged_documents": "status = CASE WHEN status IN ('COMPTABILISE', 'RATTACHEE') THEN 'A_TRAITER' ELSE status END",
    "bank_transactions": "reconciled = 0",
    "expense_reports": "status = 'SOUMIS'",
    "facturx_invoices": "",
    "commercial_docs": "",
}


def _release_link_sql(table: str, where: str) -> str:
    extra = _ENTRY_LINKS[table]
    return f"UPDATE {table} SET linked_entry_id = NULL{', ' + extra if extra else ''} WHERE {where}"


_VALIDATED = "écriture validée : passez une contre-passation"
_TRIGGERS = (
    # SQLite redonne l'identifiant de la dernière écriture supprimée : un lien conservé désignerait la suivante
    "CREATE TRIGGER IF NOT EXISTS trg_entry_deleted_links AFTER DELETE ON journal_entries BEGIN "
    + " ".join(_release_link_sql(t, "linked_entry_id = OLD.id") + ";" for t in _ENTRY_LINKS)
    + " END",
    # Même raison pour l'espace client : une demande ou un dépôt ne doit jamais désigner l'écriture ou la pièce suivante
    """CREATE TRIGGER IF NOT EXISTS trg_entry_deleted_requests AFTER DELETE ON journal_entries BEGIN
    UPDATE document_requests SET linked_entry_id = NULL WHERE linked_entry_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_entry_deleted_payments AFTER DELETE ON journal_entries BEGIN
    UPDATE payment_orders SET linked_entry_id = NULL WHERE linked_entry_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_entry_deleted_purchases AFTER DELETE ON journal_entries BEGIN
    UPDATE purchase_invoices SET linked_entry_id = NULL WHERE linked_entry_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_ged_deleted_purchases AFTER DELETE ON ged_documents BEGIN
    UPDATE purchase_invoices SET ged_document_id = NULL WHERE ged_document_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_ged_deleted_sendings AFTER DELETE ON ged_documents BEGIN
    UPDATE cabinet_sendings SET ged_document_id = NULL WHERE ged_document_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_facturx_deleted_sendings AFTER DELETE ON facturx_invoices BEGIN
    UPDATE cabinet_sendings SET facturx_invoice_id = NULL WHERE facturx_invoice_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_ged_deleted_e_invoices AFTER DELETE ON ged_documents BEGIN
    UPDATE electronic_invoices SET ged_document_id = NULL WHERE ged_document_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_facturx_deleted_e_invoices AFTER DELETE ON facturx_invoices BEGIN
    UPDATE electronic_invoices SET facturx_invoice_id = NULL WHERE facturx_invoice_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_purchase_deleted_e_invoices AFTER DELETE ON purchase_invoices BEGIN
    UPDATE electronic_invoices SET purchase_invoice_id = NULL, handled = 0 WHERE purchase_invoice_id = OLD.id; END""",
    """CREATE TRIGGER IF NOT EXISTS trg_ged_deleted_client_links AFTER DELETE ON ged_documents BEGIN
    UPDATE client_deposits SET ged_document_id = NULL WHERE ged_document_id = OLD.id;
    DELETE FROM shared_documents WHERE ged_document_id = OLD.id; END""",
    # Dernier rempart : une écriture validée ne change plus. Lettrage, pointage et numéro (corrigé avec trace) restent libres
    f"""CREATE TRIGGER IF NOT EXISTS trg_validated_entry_update
    BEFORE UPDATE OF company_id, fiscal_year_id, journal_code, ecriture_date, piece_ref, piece_date, label, status ON journal_entries
    WHEN OLD.status = 'VALIDE' AND (
        NEW.company_id IS NOT OLD.company_id OR NEW.fiscal_year_id IS NOT OLD.fiscal_year_id
        OR NEW.journal_code IS NOT OLD.journal_code OR NEW.ecriture_date IS NOT OLD.ecriture_date
        OR NEW.piece_ref IS NOT OLD.piece_ref OR NEW.piece_date IS NOT OLD.piece_date
        OR NEW.label IS NOT OLD.label OR NEW.status IS NOT OLD.status)
    BEGIN SELECT RAISE(ABORT, '{_VALIDATED}'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_validated_entry_delete BEFORE DELETE ON journal_entries
    WHEN OLD.status = 'VALIDE'
    BEGIN SELECT RAISE(ABORT, '{_VALIDATED}'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_validated_line_update
    BEFORE UPDATE OF entry_id, account_num, comp_aux_num, line_label, debit, credit, tva_rate ON entry_lines
    WHEN (NEW.entry_id IS NOT OLD.entry_id OR NEW.account_num IS NOT OLD.account_num
        OR COALESCE(NEW.comp_aux_num, '') IS NOT COALESCE(OLD.comp_aux_num, '')
        OR NEW.line_label IS NOT OLD.line_label OR NEW.debit IS NOT OLD.debit OR NEW.credit IS NOT OLD.credit
        OR NEW.tva_rate IS NOT OLD.tva_rate)
        AND EXISTS (SELECT 1 FROM journal_entries WHERE id = OLD.entry_id AND status = 'VALIDE')
    BEGIN SELECT RAISE(ABORT, '{_VALIDATED}'); END""",
    # Une écriture ne peut devenir définitive que si ses lignes enregistrées s'équilibrent au centime
    """CREATE TRIGGER IF NOT EXISTS trg_unbalanced_entry_validation BEFORE UPDATE OF status ON journal_entries
    WHEN NEW.status = 'VALIDE' AND OLD.status IS NOT 'VALIDE' AND (
        SELECT COUNT(*) < 2 OR COALESCE(SUM(CAST(ROUND(debit * 100) AS INTEGER)), 0)
            <> COALESCE(SUM(CAST(ROUND(credit * 100) AS INTEGER)), 0)
        FROM entry_lines WHERE entry_id = OLD.id)
    BEGIN SELECT RAISE(ABORT, 'écriture déséquilibrée : validation impossible'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_validated_line_delete BEFORE DELETE ON entry_lines
    WHEN EXISTS (SELECT 1 FROM journal_entries WHERE id = OLD.entry_id AND status = 'VALIDE')
    BEGIN SELECT RAISE(ABORT, '{_VALIDATED}'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_validated_line_insert BEFORE INSERT ON entry_lines
    WHEN EXISTS (SELECT 1 FROM journal_entries WHERE id = NEW.entry_id AND status = 'VALIDE' AND paf_hash IS NOT NULL)
    BEGIN SELECT RAISE(ABORT, '{_VALIDATED}'); END""",
    # Des montants au centime exact : leur somme arrondie est toujours juste
    *(
        f"""CREATE TRIGGER IF NOT EXISTS trg_line_cents_{name} BEFORE {when} ON entry_lines
    WHEN ROUND(NEW.debit, 2) <> NEW.debit OR ROUND(NEW.credit, 2) <> NEW.credit
    BEGIN SELECT RAISE(ABORT, 'montant plus précis que le centime'); END"""
        for name, when in (("insert", "INSERT"), ("update", "UPDATE OF debit, credit"))
    ),
    # Piste d'audit : on y ajoute, on n'y change et n'y retire rien
    *(
        f"""CREATE TRIGGER IF NOT EXISTS trg_audit_block_{when.lower()} BEFORE {when} ON audit_chain_blocks
    BEGIN SELECT RAISE(ABORT, 'piste d''audit : un bloc ne se modifie ni ne se supprime'); END"""
        for when in ("UPDATE", "DELETE")
    ),
)


@event.listens_for(Base.metadata, "after_create")
def create_triggers(_metadata, conn, **_kw):
    """À chaque `create_all` : base neuve, existante, restaurée ou remise à zéro."""
    for sql in _TRIGGERS:
        conn.exec_driver_sql(sql)


def drop_triggers(conn) -> None:
    for (name,) in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'trg_%'").fetchall():
        conn.exec_driver_sql(f"DROP TRIGGER {name}")


@contextmanager
def guards_lifted(db):
    """
    Suspend les protections le temps de remplacer un dossier entier par sa sauvegarde.

    Tout se passe dans la transaction en cours : les autres connexions gardent les protections, et une erreur les remet.
    """
    take_write_lock(db, 0)  # ouvre la transaction : sans elle, la suppression des déclencheurs serait immédiate
    conn = db.connection()
    drop_triggers(conn)
    yield
    db.flush()
    create_triggers(Base.metadata, conn)


def create_unique_index(conn, name: str, table: str, columns: str, where: str = "") -> bool:
    """Ajoute un index unique à une base existante. Renvoie False si des doublons l'empêchent."""
    try:
        conn.exec_driver_sql(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON {table} ({columns}){' WHERE ' + where if where else ''}")
        return True
    except IntegrityError:
        return False


def create_validated_num_index(conn) -> bool:
    """
    Ajoute aux bases existantes l'interdiction de deux écritures validées de même numéro.

    Impossible tant qu'une ancienne version a laissé des doublons : le contrôle des données les signale et
    les corrige, puis rappelle cette fonction.
    """
    return create_unique_index(
        conn, "uq_journal_entries_num_valide", "journal_entries", "fiscal_year_id, journal_code, ecriture_num", "status = 'VALIDE'"
    )


@contextmanager
def upkeep(db):
    """
    Entretien fait par le logiciel, permis même dans un dossier archivé, qui doit rester lisible : réglages par défaut créés
    à l'ouverture d'un écran, emplacement des pièces, fiches en double vides, trace d'une déclaration
    déjà partie. Jamais pour une demande de l'utilisateur ou d'une IA.

    Ce qui attendait déjà d'être enregistré passe d'abord par les contrôles habituels.
    """
    db.flush()
    db.info["upkeep"] = True
    try:
        yield
        db.flush()
    finally:
        db.info.pop("upkeep", None)


def get_or_create(db, company_id: int, query, build):
    """Première ligne de `query`, sinon celle de `build()`, sans doublon si deux demandes arrivent ensemble."""
    row = query.first()
    if row is None:
        take_write_lock(db, company_id)
        row = query.first()
        if row is None:
            row = build()
            with upkeep(db):
                db.add(row)
        db.commit()
    return row


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
