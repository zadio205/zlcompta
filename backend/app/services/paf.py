import hashlib
import json
from datetime import datetime
from sqlalchemy.orm import Session
from ..auth.context import current_user
from ..database import take_write_lock
from ..models import AuditChainBlock


def append_audit_block(
    db: Session,
    company_id: int,
    event_type: str,
    reference: str,
    payload: dict,
    actor_name: str = "Claire Moreau (EC)",
    actor_role: str = "EXPERT_COMPTABLE",
) -> AuditChainBlock:
    user = current_user()
    if user is not None:
        actor_name, actor_role = user.full_name, user.role
    # Deux blocs simultanés liraient le même dernier bloc et casseraient le chaînage.
    take_write_lock(db, company_id)
    last_block = (
        db.query(AuditChainBlock)
        .filter(AuditChainBlock.company_id == company_id)
        .order_by(AuditChainBlock.block_index.desc())
        .first()
    )
    next_index = (last_block.block_index + 1) if last_block else 1
    prev_hash = last_block.block_hash if last_block else ("0" * 64)
    now = datetime.utcnow()
    summary_str = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)

    raw = f"{company_id}|{next_index}|{now.isoformat()}|{actor_name}|{actor_role}|{event_type}|{reference}|{summary_str}|{prev_hash}"
    block_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()

    block = AuditChainBlock(
        company_id=company_id,
        block_index=next_index,
        timestamp=now,
        actor_name=actor_name,
        actor_role=actor_role,
        event_type=event_type,
        reference=reference,
        payload_summary=summary_str,
        previous_hash=prev_hash,
        block_hash=block_hash,
    )
    db.add(block)
    db.flush()
    return block


def verify_audit_chain(db: Session, company_id: int) -> dict:
    blocks = (
        db.query(AuditChainBlock)
        .filter(AuditChainBlock.company_id == company_id)
        .order_by(AuditChainBlock.block_index.asc())
        .all()
    )
    expected_prev = "0" * 64
    anomalies = []
    for b in blocks:
        if b.previous_hash != expected_prev:
            anomalies.append(f"Rupture de chaînage au bloc #{b.block_index} ({b.reference})")
        raw = (
            f"{b.company_id}|{b.block_index}|{b.timestamp.isoformat()}|"
            f"{b.actor_name}|{b.actor_role}|{b.event_type}|{b.reference}|{b.payload_summary}|{b.previous_hash}"
        )
        recomputed = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if recomputed != b.block_hash:
            anomalies.append(f"Empreinte SHA-256 altérée au bloc #{b.block_index} ({b.reference})")
        expected_prev = b.block_hash

    return {
        "company_id": company_id,
        "total_blocks": len(blocks),
        "is_intact": len(anomalies) == 0,
        "latest_hash": blocks[-1].block_hash if blocks else None,
        "anomalies": anomalies,
        "blocks": [
            {
                "id": b.id,
                "block_index": b.block_index,
                "timestamp": b.timestamp.isoformat(),
                "actor_name": b.actor_name,
                "actor_role": b.actor_role,
                "event_type": b.event_type,
                "reference": b.reference,
                "payload_summary": b.payload_summary,
                "previous_hash": b.previous_hash,
                "block_hash": b.block_hash,
            }
            for b in reversed(blocks[-50:])
        ],
    }
