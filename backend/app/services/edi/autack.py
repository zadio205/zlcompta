"""
Module officiel de sécurisation EDI DGFiP / EDIFICAS (AUTACK v1.1 RSA-2048 + SHA-256)
et parseur de comptes-rendus retour (`CONTRL` & `INFENT CR` TR2701) :

Implémente exactement l'algorithme de référence DGFiP (`signer_donnees.c` & `verif_signature_dgfip.c`) :
1. Empreinte SHA-256 (32 octets) du groupe fonctionnel `UNG...UNE` signé (tel que transmis)
2. Concaténation de l'horodatage ASCII sur 12 octets `AAAAMMJJhhmm` -> bloc de 44 octets
3. Signature RSA PKCS#1 v1.5 type 1 (`RSA_private_encrypt` / `RSA_public_decrypt`), encodée en hexadécimal majuscule dans `USY+1+1:<HEX>'`
4. Vérification complète sur les interchanges retour DGFiP (avec `Cle_publique_DGFiP_PEDI.pem` ou clé embarquée dans l'accréditation `USR`)
5. Décodage des retours `CONTRL` (UCI/UCF/UCM) et `INFENT CR` (ERC/FTX/RFF) pour mise à jour automatique ACS / ARS.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _resolve_dgfip_pubkey_path() -> Path:
    candidates = [
        Path(getattr(sys, "_MEIPASS", "")) / "data" / "edi" / "Cle_publique_DGFiP_PEDI.pem",
        Path(os.getenv("ZLCOMPTA_BUNDLED_DATA_DIR", "")) / "edi" / "Cle_publique_DGFiP_PEDI.pem",
        Path(__file__).resolve().parents[3] / "data" / "edi" / "Cle_publique_DGFiP_PEDI.pem",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return candidates[-1]


_DGFIP_PUBKEY_PATH = _resolve_dgfip_pubkey_path()


# ---------------------------------------------------------------------------
# Lecteur ASN.1 DER minimal (zéro dépendance externe) pour clés PEM RSA
# ---------------------------------------------------------------------------

def _der_read_tlv(data: bytes, offset: int) -> Tuple[int, bytes, int]:
    tag = data[offset]
    offset += 1
    first_len = data[offset]
    offset += 1
    if first_len & 0x80:
        nbytes = first_len & 0x7F
        length = int.from_bytes(data[offset : offset + nbytes], "big")
        offset += nbytes
    else:
        length = first_len
    return tag, data[offset : offset + length], offset + length


def _der_parse_integers(seq_body: bytes) -> List[int]:
    vals: List[int] = []
    pos = 0
    while pos < len(seq_body):
        tag, val, pos = _der_read_tlv(seq_body, pos)
        if tag == 0x02:  # INTEGER
            vals.append(int.from_bytes(val, "big"))
    return vals


def _pem_to_der(pem_text: str) -> bytes:
    lines: List[str] = []
    for raw in pem_text.strip().splitlines():
        s = raw.strip()
        if not s or s.startswith("-----"):
            continue
        if ":" in s:
            if "ENCRYPTED" in s.upper():
                raise ValueError("Clé privée PEM chiffrée par mot de passe : déchiffrez-la d'abord (openssl rsa -in key.pem -out key_plain.pem).")
            continue
        lines.append(s)
    return base64.b64decode("".join(lines))


def load_rsa_public_key_pem(pem_text: str) -> Tuple[int, int]:
    """Retourne (n, e) depuis un fichier PEM PUBLIC KEY (SPKI) ou RSA PUBLIC KEY."""
    der = _pem_to_der(pem_text)
    tag, body, _ = _der_read_tlv(der, 0)
    if tag != 0x30:
        raise ValueError("Format DER PEM public invalide.")
    # Vérifier si SubjectPublicKeyInfo (SEQUENCE { algId, BIT STRING }) ou RSAPublicKey direct (SEQUENCE { n, e })
    t0, v0, pos = _der_read_tlv(body, 0)
    if t0 == 0x30:
        t1, bit_str, _ = _der_read_tlv(body, pos)
        if t1 != 0x03:
            raise ValueError("BIT STRING absent dans SubjectPublicKeyInfo.")
        inner_der = bit_str[1:]  # skip unused-bits byte
        _, inner_body, _ = _der_read_tlv(inner_der, 0)
        ints = _der_parse_integers(inner_body)
    else:
        ints = _der_parse_integers(body)
    if len(ints) < 2:
        raise ValueError("Clé publique RSA incomplète (n, e introuvables).")
    return ints[0], ints[1]


def load_rsa_private_key_pem(pem_text: str) -> Tuple[int, int, int]:
    """Retourne (n, e, d) depuis un fichier PEM RSA PRIVATE KEY (PKCS#1) ou PRIVATE KEY (PKCS#8)."""
    der = _pem_to_der(pem_text)
    tag, body, _ = _der_read_tlv(der, 0)
    if tag != 0x30:
        raise ValueError("Format DER PEM privé invalide.")
    t0, _v0, pos = _der_read_tlv(body, 0)
    t1, v1, pos2 = _der_read_tlv(body, pos)
    if t1 == 0x30:
        # PKCS#8 PrivateKeyInfo : version, algId, OCTET STRING(PKCS#1)
        t2, oct_str, _ = _der_read_tlv(body, pos2)
        if t2 != 0x04:
            raise ValueError("OCTET STRING absent dans PKCS#8.")
        _, pkcs1_body, _ = _der_read_tlv(oct_str, 0)
        ints = _der_parse_integers(pkcs1_body)
    else:
        ints = _der_parse_integers(body)
    # PKCS#1 RSAPrivateKey : [version, n, e, d, p, q, ...]
    if len(ints) < 4:
        raise ValueError("Clé privée RSA incomplète.")
    return ints[1], ints[2], ints[3]


def rsa_pkcs1_v15_private_encrypt(payload: bytes, n: int, d: int) -> bytes:
    """Équivalent exact d'OpenSSL RSA_private_encrypt(len, payload, out, key, RSA_PKCS1_PADDING)."""
    k = (n.bit_length() + 7) // 8
    ps_len = k - len(payload) - 3
    if ps_len < 8:
        raise ValueError("Payload trop long pour la taille de clé RSA.")
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + payload
    m = int.from_bytes(em, "big")
    s = pow(m, d, n)
    return s.to_bytes(k, "big")


def rsa_pkcs1_v15_public_decrypt(signature: bytes, n: int, e: int) -> bytes:
    """Équivalent exact d'OpenSSL RSA_public_decrypt(len, sig, out, key, RSA_PKCS1_PADDING)."""
    k = (n.bit_length() + 7) // 8
    s = int.from_bytes(signature, "big")
    m = pow(s, e, n)
    em = m.to_bytes(k, "big")
    if not em.startswith(b"\x00\x01"):
        raise ValueError("Padding PKCS#1 v1.5 invalide (préfixe 0x0001 absent).")
    sep_idx = em.find(b"\x00", 2)
    if sep_idx < 10:
        raise ValueError("Séparateur 0x00 introuvable dans le bloc PKCS#1 v1.5.")
    if any(b != 0xFF for b in em[2:sep_idx]):
        raise ValueError("Octets de bourrage 0xFF corrompus dans la signature PKCS#1.")
    return em[sep_idx + 1 :]


# ---------------------------------------------------------------------------
# Signature & Vérification AUTACK DGFiP v1.1
# ---------------------------------------------------------------------------

def sign_ung_autack(
    ung_bytes: bytes,
    private_key_pem: str,
    sender_id: str,
    receiver_id: str,
    signed_group_ref: str = "1",
    autack_group_ref: str = "2",
    accreditation_hex: Optional[str] = None,
    dt: Optional[datetime] = None,
) -> dict:
    """Signe un groupe fonctionnel `UNG...UNE` selon le pack DGFiP v1.1 (SHA-256 + horodatage + RSA-2048)."""
    now = dt or datetime.now(timezone.utc)
    ts12 = now.strftime("%Y%m%d%H%M")
    digest = hashlib.sha256(ung_bytes).digest()
    payload44 = digest + ts12.encode("ascii")

    n, _e, d = load_rsa_private_key_pem(private_key_pem)
    sig_bytes = rsa_pkcs1_v15_private_encrypt(payload44, n, d)
    sig_hex = sig_bytes.hex().upper()

    msg_segs = [
        "UNH+00001+AUTACK:4:1:UN:PE1301'",
        "USH+1+1+3+1+2+2'",
        "USC++++5+2'",
    ]
    if accreditation_hex:
        msg_segs.append(f"USR+1:{accreditation_hex.strip().upper()}'")
    msg_segs.extend([
        f"USB+1++{sender_id}+{receiver_id}'",
        f"USX++++{signed_group_ref}'",
        f"USY+1+1:{sig_hex}'",
        "UST+1'",
    ])
    unt_cnt = len(msg_segs) + 1
    msg_segs.append(f"UNT+{unt_cnt}+00001'")

    autack_ung = "".join([
        f"UNG+AUTACK+{sender_id}+{receiver_id}+{now.strftime('%y%m%d')}:{now.strftime('%H%M')}+{autack_group_ref}+UN+4:1:PE1301'",
        *msg_segs,
        f"UNE+1+{autack_group_ref}'",
    ])
    return {
        "autack_group": autack_ung,
        "sha256_hex": digest.hex().upper(),
        "timestamp": ts12,
        "signature_hex": sig_hex,
    }


def _extract_ung_groups_raw(raw_bytes: bytes) -> List[Tuple[str, str, bytes]]:
    """Extrait tous les groupes `UNG...UNE+<cnt>+<ref>'` en préservant les octets exacts (indispensable pour SHA-256)."""
    groups: List[Tuple[str, str, bytes]] = []
    pattern = re.compile(rb"UNG\+([^+]+)\+.*?UNE\+\d+\+([^']+)'", re.DOTALL)
    for m in pattern.finditer(raw_bytes):
        gtype = m.group(1).decode("latin1", errors="ignore").strip()
        gref = m.group(2).decode("latin1", errors="ignore").strip()
        groups.append((gtype, gref, m.group(0)))
    return groups


def _extract_embedded_pubkey_from_usr_hex(usr_hex: str) -> Optional[str]:
    """Décode l'accréditation hexadécimale dans `USR+1:<HEX>` (format DGFiP v1.1 contenant la clé publique PEM)."""
    try:
        # L'accréditation DGFiP contient en tête des octets hex-encodés d'ASCII (dont MIIBIjANBg... base64 SPKI)
        # suivis d'une signature binaire DGFiP de 256 octets (512 hex chars).
        if len(usr_hex) > 512:
            ascii_part = bytes.fromhex(usr_hex[:-512]).decode("latin1", errors="ignore")
            m = re.search(r"(MII[A-Za-z0-9+/=]{200,})", ascii_part)
            if m:
                b64 = m.group(1)
                return f"-----BEGIN PUBLIC KEY-----\n{b64}\n-----END PUBLIC KEY-----\n"
    except Exception:
        return None
    return None


def verify_interchange_autack(raw_bytes: bytes, public_key_pem: Optional[str] = None) -> dict:
    """Vérifie la signature cryptographique AUTACK d'un interchange DGFiP / Partenaire EDI."""
    groups = _extract_ung_groups_raw(raw_bytes)
    autack_grp = next((g for g in groups if g[0] == "AUTACK"), None)
    if not autack_grp:
        return {
            "has_autack": False,
            "valid": False,
            "detail": "Aucun groupe fonctionnel AUTACK présent dans cet interchange.",
        }

    autack_text = autack_grp[2].decode("latin1", errors="ignore")
    m_usx = re.search(r"USX\+[^']*?\+([^+']+)'", autack_text)
    m_usy = re.search(r"USY\+[^+]+\+1:([0-9A-Fa-f]+)'", autack_text)
    m_usr = re.search(r"USR\+1:([0-9A-Fa-f]+)'", autack_text)

    if not m_usy:
        return {
            "has_autack": True,
            "valid": False,
            "detail": "Segment USY (signature hexadécimale) introuvable dans AUTACK.",
        }

    signed_ref = m_usx.group(1).strip() if m_usx else "1"
    sig_hex = m_usy.group(1).strip()
    target_grp = next((g for g in groups if g[0] != "AUTACK" and g[1] == signed_ref), None)
    if not target_grp:
        target_grp = next((g for g in groups if g[0] != "AUTACK"), None)
    if not target_grp:
        return {
            "has_autack": True,
            "valid": False,
            "detail": f"Groupe fonctionnel signé (réf. {signed_ref}) introuvable.",
        }

    expected_sha256 = hashlib.sha256(target_grp[2]).digest()

    # Résolution de la clé publique : explicite > embarquée dans USR > Cle_publique_DGFiP_PEDI.pem
    candidates: List[Tuple[str, str]] = []
    if public_key_pem:
        candidates.append(("Clé publique fournie", public_key_pem))
    if m_usr:
        emb = _extract_embedded_pubkey_from_usr_hex(m_usr.group(1))
        if emb:
            candidates.append(("Clé publique embarquée dans accréditation USR", emb))
    if _DGFIP_PUBKEY_PATH.exists():
        candidates.append(("Cle_publique_DGFiP_PEDI.pem", _DGFIP_PUBKEY_PATH.read_text(encoding="utf-8")))

    last_err = ""
    sig_bytes = bytes.fromhex(sig_hex)
    for key_source, pem in candidates:
        try:
            n, e = load_rsa_public_key_pem(pem)
            decrypted = rsa_pkcs1_v15_public_decrypt(sig_bytes, n, e)
            if len(decrypted) == 44:
                dec_hash = decrypted[:32]
                ts12 = decrypted[32:].decode("ascii", errors="ignore")
                if dec_hash == expected_sha256:
                    return {
                        "has_autack": True,
                        "valid": True,
                        "signed_group_type": target_grp[0],
                        "signed_group_ref": target_grp[1],
                        "key_source": key_source,
                        "signature_timestamp": ts12,
                        "sha256_hex": expected_sha256.hex().upper(),
                        "detail": f"Signature AUTACK RSA-SHA256 valide ({key_source}, horodatage {ts12}).",
                    }
                last_err = "Empreinte SHA-256 différente après déchiffrement RSA."
            else:
                last_err = f"Longueur déchiffrée inattendue ({len(decrypted)} octets, attendu 44)."
        except Exception as exc:
            last_err = str(exc)

    return {
        "has_autack": True,
        "valid": False,
        "signed_group_type": target_grp[0],
        "signed_group_ref": target_grp[1],
        "sha256_expected": expected_sha256.hex().upper(),
        "detail": f"Échec vérification signature AUTACK : {last_err}",
    }


# ---------------------------------------------------------------------------
# Parseur de fichiers retour DGFiP / Partenaire EDI (`CONTRL` & `INFENT CR`)
# ---------------------------------------------------------------------------

def parse_edi_return_interchange(raw_bytes: bytes, public_key_pem: Optional[str] = None) -> dict:
    """Décode un fichier retour `.edi` (CONTRL ou INFENT CR TR2701) et vérifie sa signature AUTACK."""
    text = raw_bytes.decode("iso-8859-15", errors="replace")
    flat = text.replace("\r", "").replace("\n", "")
    if flat.startswith("UNA"):
        flat = flat[9:]
    segs = [s.strip() for s in re.split(r"(?<!\?)'", flat) if s.strip()]

    return_type = "INCONNU"
    original_ref = ""
    errors: List[dict] = []
    notes: List[str] = []
    rejected = False
    accepted = False

    for s in segs:
        parts = s.split("+")
        tag = parts[0]
        if tag == "UNH" and len(parts) > 2:
            if parts[2].startswith("CONTRL"):
                return_type = "CONTRL"
            elif parts[2].startswith("INFENT"):
                return_type = "INFENT_CR"
        elif tag == "UCI":
            # UCI+<interchange_ref>+<sender>+<receiver>+<action_code: 7=accepté, 4=rejeté>
            if len(parts) > 1:
                original_ref = parts[1]
            action = parts[4] if len(parts) > 4 else ""
            if action == "4":
                rejected = True
                errors.append({"code": "CONTRL-UCI-4", "message": f"Interchange {original_ref} rejeté au contrôle syntaxique."})
            elif action == "7":
                accepted = True
        elif tag == "UCM":
            # UCM+<msg_ref>+<msg_id>+<action: 4=rejeté, 7=accepté>+<error_code>+<seg_tag>+<pos>
            action = parts[3] if len(parts) > 3 else ""
            err_code = parts[4] if len(parts) > 4 else ""
            seg_tag = parts[5] if len(parts) > 5 else ""
            if action == "4":
                rejected = True
                errors.append({
                    "code": f"CONTRL-{err_code or 'ERR'}",
                    "message": f"Message {parts[1] if len(parts) > 1 else ''} rejeté (code erreur {err_code}, segment {seg_tag}).",
                })
        elif tag == "ERC":
            # INFENT CR : ERC+<error_code>:<qual>
            code = parts[1].split(":")[0] if len(parts) > 1 else "ERC"
            if code and code not in ("000", "OK", "0"):
                rejected = True
                errors.append({"code": f"CR-{code}", "message": f"Anomalie signalée en compte-rendu ({code})."})
            else:
                accepted = True
        elif tag == "FTX" and len(parts) > 4:
            msg = ":".join(parts[4:]).replace("?:", ":").replace("?+", "+").replace("?'", "'").strip()
            if msg:
                notes.append(msg)
        elif tag == "RFF" and len(parts) > 1 and not original_ref:
            rparts = parts[1].split(":")
            if len(rparts) >= 2 and rparts[0] in ("ACE", "CR", "ACD", "CU", "ACW"):
                original_ref = rparts[1]

    autack_result = verify_interchange_autack(raw_bytes, public_key_pem=public_key_pem)

    if rejected:
        status = "REJETE_ARS"
        summary = f"Rejet détecté ({return_type}) — {len(errors)} anomalie(s)."
    elif accepted or return_type in ("CONTRL", "INFENT_CR"):
        status = "ACCEPTE_ACS"
        summary = f"Acceptation confirmée ({return_type}) — aucune erreur bloquante."
    else:
        status = "ENVOYE_ADS"
        summary = "Fichier analysé sans verdict explicite."

    return {
        "return_type": return_type,
        "status": status,
        "original_interchange_ref": original_ref,
        "summary": summary,
        "errors": errors,
        "notes": notes,
        "segment_count": len(segs),
        "autack": autack_result,
    }
