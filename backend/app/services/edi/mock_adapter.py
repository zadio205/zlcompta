"""
Adaptateur EDI simulé en local (`MockEdiAdapter`) pour tester toute la chaîne EDI-TDFC
sans compte partenaire externe :
- Vérifie SIREN (9 chiffres), SIRET éventuel (14 chiffres), ROF, période et formulaires.
- Génère un `external_tracking_id` fictif.
- Simule le cycle de vie asynchrone `SUBMITTED` -> `ACCEPTED` ou `REJECTED` via le flag
  `payload.metadata["simulate_outcome"]` ("ACCEPTED" par défaut, "REJECTED", ou "SUBMITTED").
- Génère un accusé de réception PDF authentique (ReportLab) téléchargeable via `download_receipt()`.
"""
import hashlib
import io
import re
import uuid
from datetime import datetime, timezone
from typing import Dict, List
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from .base import EdiProvider
from .schemas import EdiDeclarationPivot, EdiStatusResponse, EdiSubmissionResult


class MockEdiAdapter(EdiProvider):
    provider_name = "mock"
    _store: Dict[str, dict] = {}

    @classmethod
    def reset(cls) -> None:
        cls._store.clear()

    def validate(self, payload: EdiDeclarationPivot) -> List[dict]:
        issues: List[dict] = []
        siren = re.sub(r"\s+", "", payload.declarant.siren or "")
        if not re.fullmatch(r"\d{9}", siren):
            issues.append({
                "code": "MOCK-SIREN-INVALID",
                "severity": "ERROR",
                "field": "declarant.siren",
                "message": f"SIREN invalide ('{payload.declarant.siren}') : 9 chiffres obligatoires.",
            })

        if payload.declarant.siret:
            siret = re.sub(r"\s+", "", payload.declarant.siret)
            if not re.fullmatch(r"\d{14}", siret):
                issues.append({
                    "code": "MOCK-SIRET-INVALID",
                    "severity": "ERROR",
                    "field": "declarant.siret",
                    "message": f"SIRET invalide ('{payload.declarant.siret}') : 14 chiffres attendus.",
                })

        rof = (payload.declarant.rof or "").strip()
        if not rof:
            issues.append({
                "code": "MOCK-ROF-MISSING",
                "severity": "ERROR",
                "field": "declarant.rof",
                "message": "La Référence d'Obligation Fiscale (ROF) est obligatoire (ex. IS1, BIC1, BNC1, RF1).",
            })

        if payload.period_end <= payload.period_start:
            issues.append({
                "code": "MOCK-PERIOD-INVALID",
                "severity": "ERROR",
                "field": "period_end",
                "message": "La date de clôture doit être strictement postérieure à la date d'ouverture.",
            })

        if not payload.forms:
            issues.append({
                "code": "MOCK-FORMS-EMPTY",
                "severity": "ERROR",
                "field": "forms",
                "message": "Aucun formulaire fiscal présent dans le payload pivot.",
            })

        if payload.millesime < 2024:
            issues.append({
                "code": "MOCK-MILLESIME-OLD",
                "severity": "WARNING",
                "field": "millesime",
                "message": f"Le millésime {payload.millesime} est antérieur à la campagne 2024.",
            })

        return issues

    def submit(self, payload: EdiDeclarationPivot) -> EdiSubmissionResult:
        issues = self.validate(payload)
        blocking = [i for i in issues if i.get("severity") == "ERROR"]
        if blocking:
            msgs = "; ".join(f"[{i['code']}] {i['message']}" for i in blocking)
            raise ValueError(f"Validation EDI-TDFC échouée : {msgs}")

        now = datetime.now(timezone.utc)
        simulate_outcome = str(payload.metadata.get("simulate_outcome", "ACCEPTED")).upper()
        if simulate_outcome not in ("ACCEPTED", "REJECTED", "SUBMITTED"):
            simulate_outcome = "ACCEPTED"

        suffix = "REJ" if simulate_outcome == "REJECTED" else "OK"
        tracking_id = f"MOCK-TDFC-{payload.millesime}-{suffix}-{uuid.uuid4().hex[:8].upper()}"

        self._store[tracking_id] = {
            "payload": payload.model_dump(mode="json"),
            "submitted_at": now,
            "current_status": "SUBMITTED",
            "target_outcome": simulate_outcome,
            "dgfip_ack_ref": f"DGFIP-ACK-{payload.millesime}-{uuid.uuid4().hex[:6].upper()}",
            "rejection_reasons": (
                payload.metadata.get("mock_rejection_reasons")
                or [
                    {
                        "code": "DGFIP-VOL4-901",
                        "message": "Rejet simulé (flag simulate_outcome=REJECTED) : anomalie de contrôle DGFiP.",
                    }
                ]
                if simulate_outcome == "REJECTED"
                else []
            ),
        }

        return EdiSubmissionResult(
            provider=self.provider_name,
            external_tracking_id=tracking_id,
            status="SUBMITTED",
            submitted_at=now,
            message=f"Télétransmission simulée acceptée pour dépôt DGFiP ({len(payload.forms)} formulaires).",
            raw_response={"tracking_id": tracking_id, "simulate_outcome": simulate_outcome},
        )

    def get_status(self, external_tracking_id: str) -> EdiStatusResponse:
        now = datetime.now(timezone.utc)
        record = self._store.get(external_tracking_id)
        if record is None:
            # Fallback déterministe si le serveur a redémarré entre submit et get_status
            is_rej = "-REJ-" in external_tracking_id.upper() or "REJECT" in external_tracking_id.upper()
            status = "REJECTED" if is_rej else "ACCEPTED"
            return EdiStatusResponse(
                provider=self.provider_name,
                external_tracking_id=external_tracking_id,
                status=status,
                updated_at=now,
                rejection_reasons=(
                    [{"code": "DGFIP-VOL4-901", "message": "Rejet simulé DGFiP (mode test)."}] if is_rej else []
                ),
                dgfip_ack_ref=None if is_rej else f"DGFIP-ACK-{external_tracking_id[-8:]}",
                receipt_available=not is_rej,
                raw_response={"source": "mock_stateless_fallback"},
            )

        target = record["target_outcome"]
        record["current_status"] = target
        is_accepted = target == "ACCEPTED"
        return EdiStatusResponse(
            provider=self.provider_name,
            external_tracking_id=external_tracking_id,
            status=target,
            updated_at=now,
            rejection_reasons=record["rejection_reasons"] if target == "REJECTED" else [],
            dgfip_ack_ref=record["dgfip_ack_ref"] if is_accepted else None,
            receipt_available=is_accepted,
            raw_response={"source": "mock_memory_store", "target_outcome": target},
        )

    def download_receipt(self, external_tracking_id: str) -> bytes:
        st = self.get_status(external_tracking_id)
        record = self._store.get(external_tracking_id, {})
        payload = record.get("payload", {})
        declarant = payload.get("declarant", {})
        digest = hashlib.sha256(f"{external_tracking_id}:{st.status}".encode("utf-8")).hexdigest()[:32].upper()

        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=A4,
            leftMargin=16 * mm,
            rightMargin=16 * mm,
            topMargin=16 * mm,
            bottomMargin=16 * mm,
            title=f"Accusé de Réception EDI-TDFC - {external_tracking_id}",
        )
        styles = getSampleStyleSheet()
        title_s = ParagraphStyle("t", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=13, textColor=colors.white)
        sub_s = ParagraphStyle("s", parent=styles["Normal"], fontName="Helvetica", fontSize=9, leading=13, textColor=colors.HexColor("#1f2937"))
        bold_s = ParagraphStyle("b", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=9, leading=13, textColor=colors.HexColor("#14291a"))

        story = []
        hdr = Table(
            [[Paragraph("<b>ACCUSÉ DE RÉCEPTION EDI-TDFC (SIMULATEUR LOCAL ZLCOMPTA)</b>", title_s)]],
            colWidths=[178 * mm],
        )
        hdr.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#14291a")),
            ("TOPPADDING", (0, 0), (-1, -1), 10),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ]))
        story.append(hdr)
        story.append(Spacer(1, 6 * mm))

        rows = [
            [Paragraph("<b>Identifiant de suivi partenaire</b>", bold_s), Paragraph(external_tracking_id, sub_s)],
            [Paragraph("<b>Statut DGFiP</b>", bold_s), Paragraph(f"<b>{st.status}</b>", bold_s)],
            [Paragraph("<b>Référence Accusé DGFiP</b>", bold_s), Paragraph(st.dgfip_ack_ref or "N/A", sub_s)],
            [Paragraph("<b>Déclarant</b>", bold_s), Paragraph(str(declarant.get("name", "Dossier ZLCompta")), sub_s)],
            [Paragraph("<b>SIREN / ROF</b>", bold_s), Paragraph(f"{declarant.get('siren', '—')} / {declarant.get('rof', '—')}", sub_s)],
            [Paragraph("<b>Millésime / Famille</b>", bold_s), Paragraph(f"{payload.get('millesime', '—')} / {payload.get('form_type', '—')}", sub_s)],
            [Paragraph("<b>Formulaires transmis</b>", bold_s), Paragraph(", ".join(sorted((payload.get("forms") or {}).keys())) or "—", sub_s)],
            [Paragraph("<b>Horodatage UTC</b>", bold_s), Paragraph(st.updated_at.strftime("%d/%m/%Y %H:%M:%S UTC"), sub_s)],
            [Paragraph("<b>Empreinte SHA-256 (AUTACK simulé)</b>", bold_s), Paragraph(digest, sub_s)],
        ]
        tbl = Table(rows, colWidths=[66 * mm, 112 * mm])
        tbl.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9ca3af")),
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f3f7ee")),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(tbl)
        doc.build(story)
        return buf.getvalue()
