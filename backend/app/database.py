import os
from pathlib import Path
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, sessionmaker

_env_data_dir = os.environ.get("ZLCOMPTA_DATA_DIR", "").strip()
if _env_data_dir:
    DATA_DIR = Path(_env_data_dir).expanduser().resolve()
else:
    DATA_DIR = Path(__file__).resolve().parent.parent / "data"

DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "zlcompta.db"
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


def take_write_lock(db, company_id: int) -> None:
    """Réserve l'écriture jusqu'au commit, avant de lire une valeur dont la suivante dépend (numéro, dernier bloc).

    Mise à jour sans effet : sous SQLite elle prend le verrou d'écriture de la base, y compris face au
    serveur MCP qui tourne dans un autre processus.
    """
    db.execute(text("UPDATE companies SET id = id WHERE id = :id"), {"id": company_id})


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


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
