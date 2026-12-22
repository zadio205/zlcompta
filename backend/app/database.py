import math
import os
from pathlib import Path
from sqlalchemy import Float, create_engine, event, text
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


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, _connection_record):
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


class LineAmount(FiniteFloat):
    """Débit ou crédit d'une ligne : une valeur vide, laissée par un ancien NaN, se lit zéro."""

    cache_ok = True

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
    f"""CREATE TRIGGER IF NOT EXISTS trg_validated_line_delete BEFORE DELETE ON entry_lines
    WHEN EXISTS (SELECT 1 FROM journal_entries WHERE id = OLD.entry_id AND status = 'VALIDE')
    BEGIN SELECT RAISE(ABORT, '{_VALIDATED}'); END""",
)


@event.listens_for(Base.metadata, "after_create")
def _create_triggers(_metadata, conn, **_kw):
    """À chaque `create_all` : base neuve, existante, restaurée ou remise à zéro."""
    for sql in _TRIGGERS:
        conn.exec_driver_sql(sql)


def clear_unreadable_amounts(conn) -> None:
    """Remet à zéro les montants illisibles des brouillards (ancien défaut) : l'écriture, déséquilibrée, reste à corriger."""
    for col in ("debit", "credit"):
        conn.exec_driver_sql(
            f"UPDATE entry_lines SET {col} = 0 WHERE ({col} IS NULL OR abs({col}) = 9e999) "
            "AND entry_id IN (SELECT id FROM journal_entries WHERE status != 'VALIDE')"
        )
    conn.commit()


def release_missing_entry_links(conn) -> None:
    """Libère les pièces et opérations dont l'écriture a été supprimée par une ancienne version."""
    for table in _ENTRY_LINKS:
        conn.exec_driver_sql(
            _release_link_sql(
                table,
                "linked_entry_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM journal_entries e WHERE e.id = linked_entry_id)",
            )
        )
    conn.commit()


def create_unique_index(conn, name: str, table: str, columns: str) -> bool:
    """Ajoute un index unique à une base existante. Renvoie False si des doublons l'empêchent."""
    try:
        conn.exec_driver_sql(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON {table} ({columns})")
        conn.commit()
        return True
    except IntegrityError:
        conn.rollback()
        return False


def create_validated_num_index(conn) -> bool:
    """
    Ajoute aux bases existantes l'interdiction de deux écritures validées de même numéro.

    Impossible tant qu'une ancienne version a laissé des doublons : le contrôle des données les signale et
    les corrige, puis rappelle cette fonction.
    """
    try:
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_journal_entries_num_valide "
                "ON journal_entries (fiscal_year_id, journal_code, ecriture_num) WHERE status = 'VALIDE'"
            )
        )
        conn.commit()
        return True
    except IntegrityError:
        conn.rollback()
        return False


def get_or_create(db, company_id: int, query, build):
    """Première ligne de `query`, sinon celle de `build()`, sans doublon si deux demandes arrivent ensemble."""
    row = query.first()
    if row is None:
        take_write_lock(db, company_id)
        row = query.first()
        if row is None:
            row = build()
            db.add(row)
        db.commit()
    return row


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
