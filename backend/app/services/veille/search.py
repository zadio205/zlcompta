"""Recherche plein texte locale dans la base de veille (sans dépendance externe)."""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import timedelta
from typing import List, Optional

from sqlalchemy.orm import Session

from .models import utcnow
from .models import VeilleArticle
from .sources import DOMAINES, normalize

_STOPWORDS = set(
    """
    a au aux avec ce ces dans de des du elle en et eux il je la le les leur lui ma mais me meme mes moi mon ne nos
    notre nous on ou par pas pour qu que qui sa se ses son sur ta te tes toi ton tu un une vos votre vous c d j l
    m n s t y est sont ete etre avoir fait faire comment quel quelle quels quelles quoi doit dois peut peux
    combien quand ou est-ce cela ca cet cette plus moins tres bien aussi selon entre sans sous vers chez si
    nouveau nouvelle nouveaux nouvelles actualite actualites regle regles
    """.split()
)

MAX_CANDIDATES = 6000


def tokenize(text: str) -> List[str]:
    toks = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalize(text))
    out = []
    for t in toks:
        if t in _STOPWORDS or (len(t) < 2 and not t.isdigit()):
            continue
        # racinisation légère : pluriels
        if len(t) > 4 and t.endswith(("s", "x")) and not t.endswith("ss"):
            t = t[:-1]
        out.append(t)
    return out


def _excerpt(text: str, terms: List[str], width: int = 420) -> str:
    if not text:
        return ""
    low = normalize(text)
    pos = -1
    for t in terms:
        pos = low.find(t)
        if pos >= 0:
            break
    start = max(0, pos - width // 3) if pos >= 0 else 0
    snippet = text[start:start + width].strip()
    return ("… " if start > 0 else "") + snippet + ("…" if start + width < len(text) else "")


def serialize_article(a: VeilleArticle, excerpt: str = "") -> dict:
    return {
        "id": a.id,
        "titre": a.title,
        "url": a.url,
        "source": a.source_name,
        "date_publication": a.published_at.date().isoformat() if a.published_at else None,
        "domaines": [d for d in (a.domaines or "").split(",") if d],
        "extrait": excerpt or (a.summary or a.content or "")[:420],
    }


def search_articles(
    db: Session,
    query: str = "",
    domaine: Optional[str] = None,
    depuis_jours: Optional[int] = None,
    limite: int = 8,
) -> dict:
    """Articles de veille les plus pertinents (score type BM25 sur titre/résumé/texte + fraîcheur)."""
    q = db.query(VeilleArticle)
    dom = normalize(domaine or "")
    if dom and dom in DOMAINES:
        q = q.filter(VeilleArticle.domaines.like(f"%{dom}%"))
    if depuis_jours:
        q = q.filter(VeilleArticle.fetched_at >= utcnow() - timedelta(days=int(depuis_jours)))
    rows: List[VeilleArticle] = q.order_by(VeilleArticle.published_at.desc().nullslast(), VeilleArticle.id.desc()).limit(MAX_CANDIDATES).all()
    limite = max(1, min(int(limite or 8), 25))
    terms = tokenize(query)
    total_in_base = db.query(VeilleArticle).count()
    if not terms:
        return {
            "requete": query,
            "domaine": dom or None,
            "nb_resultats": min(len(rows), limite),
            "articles_en_base": total_in_base,
            "resultats": [serialize_article(a) for a in rows[:limite]],
        }

    docs = []
    df: Counter = Counter()
    for a in rows:
        title_t = tokenize(a.title)
        body_t = tokenize(f"{a.summary or ''} {a.content or ''}")
        tf = Counter()
        for t in title_t:
            tf[t] += 3.0
        for t in body_t:
            tf[t] += 1.0
        docs.append((a, tf, len(title_t) * 3 + len(body_t)))
        for t in set(title_t) | set(body_t):
            df[t] += 1
    n = max(len(docs), 1)
    avg_len = sum(d[2] for d in docs) / n if docs else 1.0
    k1, b = 1.4, 0.7
    now = utcnow()
    scored = []
    for a, tf, dl in docs:
        score, matched = 0.0, 0
        for t in terms:
            f = tf.get(t, 0.0)
            if not f:
                # correspondance par préfixe (ex. « amortis » ↔ « amortissement »)
                f = sum(v for k, v in tf.items() if len(t) >= 5 and k.startswith(t)) * 0.6
            if not f:
                continue
            matched += 1
            idf = math.log(1 + (n - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))
            score += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / max(avg_len, 1.0)))
        if not matched:
            continue
        score *= 0.5 + 0.5 * matched / len(terms)  # favorise les articles couvrant toute la question
        ref_date = a.published_at or a.fetched_at
        if ref_date:
            age_days = max((now - ref_date).days, 0)
            score *= 1.0 + 0.25 * math.exp(-age_days / 120.0)
        scored.append((score, a))
    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:limite]
    return {
        "requete": query,
        "domaine": dom or None,
        "nb_resultats": len(top),
        "articles_en_base": total_in_base,
        "resultats": [
            {**serialize_article(a, _excerpt(a.content or a.summary or "", terms)), "score": round(s, 2)}
            for s, a in top
        ],
    }


def latest_articles(db: Session, domaine: Optional[str] = None, jours: int = 30, limite: int = 10) -> dict:
    q = db.query(VeilleArticle)
    dom = normalize(domaine or "")
    if dom and dom in DOMAINES:
        q = q.filter(VeilleArticle.domaines.like(f"%{dom}%"))
    since = utcnow() - timedelta(days=max(int(jours or 30), 1))
    rows = (
        q.filter((VeilleArticle.published_at >= since) | ((VeilleArticle.published_at.is_(None)) & (VeilleArticle.fetched_at >= since)))
        .order_by(VeilleArticle.published_at.desc().nullslast(), VeilleArticle.id.desc())
        .limit(max(1, min(int(limite or 10), 30)))
        .all()
    )
    return {
        "domaine": dom or None,
        "periode_jours": jours,
        "nb_resultats": len(rows),
        "resultats": [serialize_article(a) for a in rows],
    }
