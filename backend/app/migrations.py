"""
Évolution du schéma : chaque base porte le numéro de sa dernière mise à jour (`PRAGMA user_version`).

Une base plus ancienne est d'abord sauvegardée, puis mise à jour en une seule transaction : une erreur ne laisse rien à
moitié fait. Une base venue d'une version plus récente est refusée, au lieu d'être abîmée par un logiciel qui l'ignore.

Pour faire évoluer le schéma : ajouter une fonction à la fin de `_STEPS`, sans jamais modifier les précédentes.
"""
import json
import logging
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from . import database as _db_mod
from .database import (
    _ENTRY_LINKS,
    Base,
    _release_link_sql,
    create_triggers,
    create_unique_index,
    create_validated_num_index,
    drop_triggers,
)
from . import models  # noqa: F401  (déclare les tables)
from .models import OLD_ZONE_PREFIX

logger = logging.getLogger("zlcompta.base")


class NewerDatabase(RuntimeError):
    """La base a été ouverte par une version plus récente de l'application."""


def _columns(conn, table: str) -> set:
    return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}


def _add_columns(conn, table: str, *definitions: tuple) -> None:
    existing = _columns(conn, table)
    for name, definition in definitions:
        if existing and name not in existing:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))


def _v1_former_updates(conn) -> None:
    """Colonnes et nettoyages ajoutés avant la numérotation des mises à jour."""
    _add_columns(conn, "local_users", ("avatar_url", "TEXT DEFAULT ''"))
    # Les comptes créés avant les droits par dossier voyaient tout : ils gardent cet accès
    _add_columns(conn, "user_credentials", ("all_dossiers", "BOOLEAN NOT NULL DEFAULT 1"))
    for col in ("ecriture_let", "comp_aux_num", "comp_aux_lib", "idevise"):
        conn.execute(text(f"UPDATE entry_lines SET {col} = '' WHERE {col} IS NULL"))
    _add_columns(conn, "journal_entries", ("origin_num", "VARCHAR(60) DEFAULT ''"), ("origin_valid_date", "DATE"))
    _add_columns(conn, "bank_transactions", ("bank_account", "VARCHAR(20) DEFAULT '512000'"))
    _add_columns(
        conn, "loans",
        ("account_bank", "VARCHAR(20) DEFAULT '512000'"),
        ("account_icne", "VARCHAR(20) DEFAULT '168840'"),
        ("journal_code", "VARCHAR(10) DEFAULT 'BQ'"),
        ("icne_journal_code", "VARCHAR(10) DEFAULT 'OD'"),
        ("custom_schedule_json", "TEXT DEFAULT ''"),
    )
    _add_columns(
        conn, "leasing_contracts",
        ("account_tva", "VARCHAR(20) DEFAULT '445660'"),
        ("account_counterparty", "VARCHAR(20) DEFAULT '401000'"),
        ("account_deposit", "VARCHAR(20) DEFAULT '275000'"),
        ("account_option_asset", "VARCHAR(20) DEFAULT '218200'"),
        ("tva_rate", "FLOAT DEFAULT 20.0"),
        ("journal_code", "VARCHAR(10) DEFAULT 'AC'"),
        ("custom_schedule_json", "TEXT DEFAULT ''"),
    )
    _add_columns(
        conn, "bank_connections",
        ("account_num", "VARCHAR(20) DEFAULT '512000'"),
        ("config_client_secret", "VARCHAR(200) DEFAULT ''"),
        ("access_token", "TEXT DEFAULT ''"),
        ("powens_account_id", "VARCHAR(80) DEFAULT ''"),
        ("redirect_uri", "VARCHAR(300) DEFAULT ''"),
    )
    # L'ancien secret par défaut est public (dépôt ouvert) : chaque connexion reçoit le sien
    conn.execute(
        text(
            "UPDATE bank_connections SET webhook_secret = lower(hex(randomblob(32))) "
            "WHERE webhook_secret IS NULL OR webhook_secret IN ('', 'zlcompta-local-hmac-secret')"
        )
    )
    # Pièces et opérations dont l'écriture a été supprimée par une ancienne version
    for table in _ENTRY_LINKS:
        conn.exec_driver_sql(
            _release_link_sql(
                table, "linked_entry_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM journal_entries e WHERE e.id = linked_entry_id)"
            )
        )
    # Montants illisibles des brouillards remis à zéro : l'écriture, déséquilibrée, reste à corriger
    for col in ("debit", "credit"):
        conn.exec_driver_sql(
            f"UPDATE entry_lines SET {col} = 0 WHERE ({col} IS NULL OR abs({col}) = 9e999) "
            "AND entry_id IN (SELECT id FROM journal_entries WHERE status != 'VALIDE')"
        )


def _v2_unique_references(conn) -> None:
    """Un seul compte, journal ou tiers par code dans un dossier ; montants au centime ; extournes reliées."""
    for table, col in (("accounts", "number"), ("journals", "code")):
        # Les écritures désignent un compte ou un journal par son numéro : retirer la fiche en double ne leur change rien
        conn.exec_driver_sql(f"DELETE FROM {table} WHERE id NOT IN (SELECT MIN(id) FROM {table} GROUP BY company_id, {col})")
    doubles = conn.exec_driver_sql(
        "SELECT id, company_id, party_type, code_aux FROM third_parties t WHERE EXISTS (SELECT 1 FROM third_parties o "
        "WHERE o.company_id = t.company_id AND o.party_type = t.party_type AND o.code_aux = t.code_aux AND o.id < t.id) ORDER BY id"
    ).fetchall()
    for party_id, company_id, party_type, code in doubles:
        # Deux fiches peuvent avoir des coordonnées et des factures différentes : la seconde est renommée, pas effacée
        number = 2
        while conn.exec_driver_sql(
            "SELECT 1 FROM third_parties WHERE company_id = ? AND party_type = ? AND code_aux = ?", (company_id, party_type, f"{code[:26]}-{number}")
        ).first():
            number += 1
        conn.exec_driver_sql("UPDATE third_parties SET code_aux = ? WHERE id = ?", (f"{code[:26]}-{number}", party_id))
        logger.warning("Dossier %s : tiers en double %s renommé %s-%s", company_id, code, code[:26], number)
    create_unique_index(conn, "uq_accounts_number", "accounts", "company_id, number")
    create_unique_index(conn, "uq_journals_code", "journals", "company_id, code")
    create_unique_index(conn, "uq_third_parties_code", "third_parties", "company_id, party_type, code_aux")

    for col in ("debit", "credit"):
        conn.exec_driver_sql(f"UPDATE entry_lines SET {col} = ROUND({col}, 2) WHERE {col} <> ROUND({col}, 2)")

    _add_columns(conn, "journal_entries", ("reversal_of_id", "INTEGER"))
    # Anciennes extournes : leur libellé cite le numéro d'origine. La première trouvée est retenue
    conn.exec_driver_sql(
        """UPDATE journal_entries AS ext SET reversal_of_id = (
            SELECT MIN(orig.id) FROM journal_entries orig
            WHERE orig.company_id = ext.company_id AND orig.status = 'VALIDE' AND orig.id < ext.id
              AND instr(ext.label, 'Extourne ' || orig.ecriture_num || ' ') = 1
        ) WHERE ext.source = 'EXTOURNE' AND ext.reversal_of_id IS NULL"""
    )
    conn.exec_driver_sql(
        "UPDATE journal_entries SET reversal_of_id = NULL WHERE reversal_of_id IS NOT NULL "
        "AND id NOT IN (SELECT MIN(id) FROM journal_entries WHERE reversal_of_id IS NOT NULL GROUP BY reversal_of_id)"
    )
    create_unique_index(conn, "uq_journal_entries_reversal", "journal_entries", "reversal_of_id", "reversal_of_id IS NOT NULL")


def _v3_signed_audit_trail(conn) -> None:
    """Un repère signé pour chaque piste d'audit existante."""
    from sqlalchemy.orm import Session

    from .services.paf import sign_existing_chain

    db = Session(bind=conn, autoflush=False, join_transaction_mode="create_savepoint")
    for (company_id,) in conn.exec_driver_sql("SELECT id FROM companies").fetchall():
        sign_existing_chain(db, company_id)
    db.commit()
    db.close()


def _v4_encrypted_bank_secrets(conn) -> None:
    """Identifiants bancaires chiffrés, comme ceux des partenaires EDI."""
    from .secret_store import encrypt_secret, is_encrypted

    columns = ("config_client_secret", "access_token", "webhook_secret")
    for row in conn.exec_driver_sql(f"SELECT id, {', '.join(columns)} FROM bank_connections").fetchall():
        for name, value in zip(columns, row[1:]):
            if value and not is_encrypted(value):
                conn.exec_driver_sql(f"UPDATE bank_connections SET {name} = ? WHERE id = ?", (encrypt_secret(value), row[0]))


def _v5_archives_and_ai_consent(conn) -> None:
    """Archivage des dossiers, et accord demandé avant d'envoyer des données à une IA en ligne."""
    _add_columns(conn, "companies", ("archived_at", "DATETIME"))
    _add_columns(conn, "ai_provider_configs", ("consent_host", "VARCHAR(200) DEFAULT ''"), ("consent_at", "DATETIME"))


def _v6_rights_and_reduced_rate(conn) -> None:
    """Droit de valider donné compte par compte, et condition de capital du taux réduit d'IS."""
    _add_columns(conn, "user_credentials", ("can_validate", "BOOLEAN NOT NULL DEFAULT 0"))
    _add_columns(conn, "companies", ("reduced_rate_capital", "BOOLEAN NOT NULL DEFAULT 1"))


# Cases de la liasse dont le sens n'a pas changé avec le passage aux formulaires officiels (toutes : "*")
_SAME_LIASSE_ZONES = {
    "2033-A-SD": "028 030 040 042 044 068 070 084 096 098 120 134 136 142 154 156 166 176 180",
    "2033-B-SD": "210 222 224 226 230 232 242 244 250 252 262 264 270 280 290 294 300 306 310 330 350 352 360 370",
    "2033-D-SD": "982 983 984",
    "2033-E-SD": "108 117 376",
    "2033-F-SD": "*",
    "2033-G-SD": "*",
    "2050-SD": "BJ BK BJ_NET BX BY BX_NET BZ CA BZ_NET CF CF_NET CJ CK CJ_NET 1A",
    "2051-SD": "DA DH DI DL DR DX EC EE",
    "2052-SD": "FL FM FN FO FR FW FX GF GG GP GU GV",
    "2053-SD": "HD HH HI HK HN",
    "2058-A-SD": "WA WS WQ XG XI XL XN XO",
    "2059-F-SD": "*",
    "2065-SD": "*",
    "2065-bis-SD": "*",
    "2035-SD": "*",
    "2035-A-SD": "AA AB AC AD AE AF AG BA",
    "2035-B-SD": "CH CP CR",
    "2072-S-SD": "DENOM SIREN R1",
    "2072-S-A1-SD": "AR1 AR2 AR3 AR5 AR6 AR7 AR8 AR9 AR10 AR16",
    "2072-S-A2-SD": "*",
    "2072-C-SD": "C1 C2 C3",
}
_LIASSE_FORMS = ("2033-", "2035-", "205", "2072-")


def _v7_official_liasse_zones(conn) -> None:
    """
    Les cases de la liasse suivent désormais les formulaires officiels. Une correction manuelle saisie sur une case qui
    désigne maintenant autre chose est mise de côté (« ANCIEN: » devant son code) : la liasse l'ignore, l'écran la signale.
    """
    rows = conn.exec_driver_sql("SELECT id, form_code, zone_code FROM liasse_zone_overrides").fetchall()
    for row_id, form, zone in rows:
        same = _SAME_LIASSE_ZONES.get(form, "").split()
        if form.startswith(_LIASSE_FORMS) and "*" not in same and zone not in same:
            conn.exec_driver_sql("UPDATE liasse_zone_overrides SET zone_code = ? WHERE id = ?", (f"{OLD_ZONE_PREFIX}{zone}", row_id))


def _v8_tax_office(conn) -> None:
    """Service des impôts choisi dans l'annuaire de la DGFiP, et numéro du dossier dans ce service."""
    _add_columns(
        conn, "companies",
        ("sie_id", "VARCHAR(10) NOT NULL DEFAULT ''"),
        ("tax_file_number", "VARCHAR(15) NOT NULL DEFAULT ''"),
        ("tax_file_key", "VARCHAR(3) NOT NULL DEFAULT ''"),
    )


def _v9_shared_views(conn) -> None:
    """États comptables que le cabinet ouvre à un client : aucun pour les comptes existants."""
    _add_columns(conn, "user_credentials", ("shared_views", "VARCHAR(200) NOT NULL DEFAULT ''"))


_STEPS = (_v1_former_updates, _v2_unique_references, _v3_signed_audit_trail, _v4_encrypted_bank_secrets, _v5_archives_and_ai_consent, _v6_rights_and_reduced_rate, _v7_official_liasse_zones, _v8_tax_office, _v9_shared_views)
SCHEMA_VERSION = len(_STEPS)


def database_version(path: Path | str) -> int:
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _backup_before_update(version: int) -> Path:
    """Copie de la base seule : la mise à jour ne touche pas aux pièces."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = Path(_db_mod.BACKUPS_DIR) / f"zlcompta-avant-mise-a-jour-v{version}-{stamp}.zip"
    with tempfile.TemporaryDirectory(prefix="zlcompta_maj_") as tmp:
        copy = Path(tmp) / "zlcompta.db"
        source, dest = sqlite3.connect(str(_db_mod.DB_PATH)), sqlite3.connect(str(copy))
        try:
            source.backup(dest)
        finally:
            dest.close()
            source.close()
        partial = target.with_suffix(".partiel")
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(copy, arcname="zlcompta.db")
            zf.writestr("manifest.json", json.dumps({"app": "ZLCompta", "scope": "cabinet", "schema_version": version, "database_only": True}))
        partial.replace(target)
    logger.info("Base sauvegardée avant mise à jour : %s", target.name)
    return target


def open_database() -> None:
    """Prépare la base au démarrage, après une restauration ou une remise à zéro."""
    engine = _db_mod.engine
    with engine.connect() as conn:
        version = conn.exec_driver_sql("PRAGMA user_version").scalar()
        existing = bool(conn.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'companies'").first())
        filled = existing and bool(conn.exec_driver_sql("SELECT 1 FROM companies LIMIT 1").first())
    if version > SCHEMA_VERSION:
        raise NewerDatabase(
            f"Cette base vient d'une version plus récente de ZLCompta (schéma {version}, cette application lit jusqu'au {SCHEMA_VERSION}). "
            "Installez la dernière version : rien n'a été modifié."
        )
    if filled and version < SCHEMA_VERSION:
        _backup_before_update(version)
    Base.metadata.create_all(bind=engine)
    if version < SCHEMA_VERSION:
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")  # le serveur MCP peut démarrer au même moment
            version = conn.exec_driver_sql("PRAGMA user_version").scalar()
            drop_triggers(conn)  # recréés plus bas dans leur dernière version
            for number, step in enumerate(_STEPS[version:], start=version + 1):
                step(conn)
                conn.exec_driver_sql(f"PRAGMA user_version = {number}")
            create_triggers(Base.metadata, conn)
            conn.commit()

    # Doublons laissés par une ancienne version : l'index manque tant que le contrôle des données ne les a pas corrigés
    with engine.connect() as conn:
        if not create_validated_num_index(conn):
            logger.error("Des écritures validées portent le même numéro : lancez le contrôle des données (Paramètres).")
        conn.commit()
    from .millesimes import refresh_shipped_millesimes
    from .services.data_checkup import remove_empty_duplicates

    refresh_shipped_millesimes()  # une restauration peut ramener les paramètres fiscaux d'une ancienne version
    with _db_mod.SessionLocal() as db:
        remove_empty_duplicates(db)
