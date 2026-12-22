"""Collecte des actualités officielles (flux RSS/Atom et pages d'actualités) et extraction de texte."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable, List, Optional
from urllib.parse import urljoin

import httpx
from lxml import etree, html as lxml_html
from sqlalchemy.orm import Session

from .models import utcnow
from .models import VeilleArticle, VeilleSourceState
from .sources import SOURCES, classify_domaines, get_source, is_official_url

logger = logging.getLogger("zlcompta.veille")

USER_AGENT = "Mozilla/5.0 (compatible; ZLCompta-Veille/1.0; veille reglementaire comptable)"
MAX_ITEMS_PER_SOURCE = 250
MAX_CONTENT_FETCH_PER_SOURCE = 12
MAX_CONTENT_CHARS = 8000

_ATOM = "{http://www.w3.org/2005/Atom}"
_DC = "{http://purl.org/dc/elements/1.1/}"
_CONTENT = "{http://purl.org/rss/1.0/modules/content/}"


def http_client(timeout: float = 20.0) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(timeout, connect=10.0),
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"},
    )


# ------------------------------------------------------------------------------
# Analyse des documents
# ------------------------------------------------------------------------------

def parse_date(raw: Optional[str]) -> Optional[datetime]:
    """Date RSS (RFC 822), ISO 8601 ou JJ/MM/AAAA → datetime naïf UTC."""
    raw = (raw or "").strip()
    if not raw:
        return None
    dt: Optional[datetime] = None
    try:
        dt = parsedate_to_datetime(raw)
    except Exception:
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except Exception:
            dt = None
    if dt is None:
        m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw)
        if m:
            try:
                dt = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            except ValueError:
                dt = None
    if dt is not None and dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def html_to_text(fragment: str) -> str:
    """Texte brut d'un fragment HTML (résumés RSS)."""
    if not fragment:
        return ""
    try:
        doc = lxml_html.fromstring(f"<div>{fragment}</div>")
        text = doc.text_content()
    except Exception:
        text = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", text).strip()


def parse_feed(xml_bytes: bytes) -> List[dict]:
    """Articles d'un flux RSS 2.0 ou Atom : [{title, url, published_at, summary}]."""
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(xml_bytes, parser=parser)
    if root is None:
        return []
    items: List[dict] = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or it.findtext("guid") or "").strip()
        date_raw = it.findtext("pubDate") or it.findtext(f"{_DC}date") or ""
        summary = it.findtext("description") or it.findtext(f"{_CONTENT}encoded") or ""
        if title and link:
            items.append({"title": title, "url": link, "published_at": parse_date(date_raw), "summary": html_to_text(summary)[:1500]})
    for it in root.iter(f"{_ATOM}entry"):
        title = (it.findtext(f"{_ATOM}title") or "").strip()
        link_el = it.find(f"{_ATOM}link[@rel='alternate']")
        if link_el is None:  # un élément lxml sans enfant est « faux » : jamais de `or` ici
            link_el = it.find(f"{_ATOM}link")
        link = (link_el.get("href") if link_el is not None else "") or ""
        date_raw = it.findtext(f"{_ATOM}updated") or it.findtext(f"{_ATOM}published") or ""
        summary = it.findtext(f"{_ATOM}summary") or it.findtext(f"{_ATOM}content") or ""
        if title and link:
            items.append({"title": title, "url": link.strip(), "published_at": parse_date(date_raw), "summary": html_to_text(summary)[:1500]})
    return items


def parse_html_links(page_html: str, base_url: str, link_pattern: str) -> List[dict]:
    """Articles listés sur une page d'actualités : liens dont le href correspond au motif."""
    doc = lxml_html.fromstring(page_html)
    rx = re.compile(link_pattern)
    seen, items = set(), []
    for a in doc.iter("a"):
        href = (a.get("href") or "").strip()
        if not rx.search(href):
            continue
        url = urljoin(base_url, href)
        title = re.sub(r"\s+", " ", a.text_content() or "").strip()
        if not title or url in seen:
            continue
        seen.add(url)
        items.append({"title": title, "url": url, "published_at": None, "summary": ""})
    return items


_NOISE_TAGS = ("script", "style", "noscript", "nav", "header", "footer", "aside", "form", "button", "svg", "dialog")


def extract_main_text(page_html: str, max_chars: int = MAX_CONTENT_CHARS) -> tuple[str, str]:
    """(titre, texte principal) d'une page web : <main>/<article> sans navigation ni scripts."""
    try:
        doc = lxml_html.fromstring(page_html)
    except Exception:
        return "", ""
    title = re.sub(r"\s+", " ", (doc.findtext(".//title") or "")).strip()
    for bad in doc.xpath("|".join(f"//{t}" for t in _NOISE_TAGS)):
        bad.drop_tree()
    main = None
    for xp in ("//main", "//article", "//*[@role='main']", "//body"):
        found = doc.xpath(xp)
        if found:
            main = found[0]
            break
    if main is None:
        main = doc
    chunks: List[str] = []
    for el in main.iter("h1", "h2", "h3", "h4", "p", "li", "td", "th", "dt", "dd", "blockquote"):
        txt = re.sub(r"\s+", " ", el.text_content() or "").strip()
        if len(txt) >= 3 and (not chunks or chunks[-1] != txt):
            chunks.append(txt)
    text = "\n".join(chunks) if chunks else re.sub(r"\s+", " ", main.text_content() or "").strip()
    return title, text[:max_chars]


def _guess_date_from_text(text: str) -> Optional[datetime]:
    m = re.search(r"(?:publi\w*|mise? en ligne|date)\D{0,40}(\d{1,2}/\d{1,2}/\d{4})", text, flags=re.IGNORECASE)
    if m:
        return parse_date(m.group(1))
    m = re.search(r"\b(\d{1,2}/\d{1,2}/20\d{2})\b", text)
    return parse_date(m.group(1)) if m else None


# ------------------------------------------------------------------------------
# Collecte
# ------------------------------------------------------------------------------

def _state(db: Session, source_id: str) -> VeilleSourceState:
    st = db.query(VeilleSourceState).filter(VeilleSourceState.source_id == source_id).first()
    if st is None:
        src = get_source(source_id) or {}
        st = VeilleSourceState(source_id=source_id, enabled=bool(src.get("enabled", True)))
        db.add(st)
        db.flush()
    return st


def source_enabled(db: Session, source: dict) -> bool:
    return bool(_state(db, source["id"]).enabled)


def set_source_enabled(db: Session, source_id: str, enabled: bool) -> bool:
    if not get_source(source_id):
        return False
    _state(db, source_id).enabled = bool(enabled)
    db.commit()
    return True


def fetch_source_items(client: httpx.Client, source: dict) -> List[dict]:
    resp = client.get(source["url"])
    resp.raise_for_status()
    if source["kind"] == "rss":
        items = parse_feed(resp.content)
    elif source["kind"] == "html_links":
        items = parse_html_links(resp.text, str(resp.url), source["link_pattern"])
    else:
        raise ValueError(f"type de source inconnu : {source['kind']}")
    return items[:MAX_ITEMS_PER_SOURCE]


def fetch_page_text(client: httpx.Client, url: str) -> tuple[str, str]:
    resp = client.get(url)
    resp.raise_for_status()
    ctype = resp.headers.get("content-type", "")
    if "html" not in ctype and "xml" not in ctype and ctype:
        return "", ""
    return extract_main_text(resp.text)


def refresh_source(db: Session, source: dict, client: httpx.Client) -> dict:
    st = _state(db, source["id"])
    st.last_run_at = utcnow()
    try:
        items = fetch_source_items(client, source)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        st.last_status = "BLOQUEE" if code in (401, 403, 429) else "ERREUR"
        st.last_error = f"HTTP {code}"
        st.last_new_items = 0
        db.commit()
        return {"source": source["id"], "status": st.last_status, "error": st.last_error, "new": 0}
    except Exception as exc:  # réseau coupé, connexion refusée, XML illisible...
        st.last_status = "ERREUR"
        st.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
        st.last_new_items = 0
        db.commit()
        return {"source": source["id"], "status": "ERREUR", "error": st.last_error, "new": 0}

    existing = {
        u for (u,) in db.query(VeilleArticle.url).filter(VeilleArticle.url.in_([i["url"] for i in items])).all()
    } if items else set()
    new_count, content_fetches = 0, 0
    for it in items:
        if it["url"] in existing:
            continue
        content, published = "", it.get("published_at")
        fetched = False
        if source.get("fetch_content") and content_fetches < MAX_CONTENT_FETCH_PER_SOURCE and is_official_url(it["url"]):
            content_fetches += 1
            try:
                _t, content = fetch_page_text(client, it["url"])
                fetched = bool(content)
                if published is None and content:
                    published = _guess_date_from_text(content)
            except Exception as exc:
                logger.info("Veille : page illisible %s (%s)", it["url"], exc)
        text_for_class = f"{it['title']} {it.get('summary', '')} {content[:1500]}"
        art = VeilleArticle(
            source_id=source["id"],
            source_name=source["name"],
            domaines=",".join(classify_domaines(text_for_class, source.get("domaines"))),
            title=it["title"][:500],
            url=it["url"][:800],
            published_at=published,
            summary=(it.get("summary") or "")[:1500],
            content=content,
            content_fetched=fetched,
            fetched_at=utcnow(),
        )
        db.add(art)
        existing.add(it["url"])
        new_count += 1
    st.last_status = "OK"
    st.last_error = ""
    st.last_new_items = new_count
    db.commit()
    return {"source": source["id"], "status": "OK", "found": len(items), "new": new_count}


def refresh_veille(db: Session, source_ids: Optional[Iterable[str]] = None, client: Optional[httpx.Client] = None) -> dict:
    """Collecte toutes les sources actives (ou celles demandées) et renvoie le rapport par source."""
    wanted = set(source_ids or [])
    own_client = client is None
    client = client or http_client()
    report: List[dict] = []
    try:
        for src in SOURCES:
            if wanted and src["id"] not in wanted:
                continue
            if not wanted and not source_enabled(db, src):
                continue
            report.append(refresh_source(db, src, client))
    finally:
        if own_client:
            client.close()
    return {
        "ran_at": utcnow().isoformat(timespec="seconds"),
        "new_total": sum(r.get("new", 0) for r in report),
        "sources": report,
    }
