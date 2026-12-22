"""Tests de la veille réglementaire (collecte, classification, recherche, web, outils de l'agent) — sans réseau."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.services.ai_agent import AGENT_TOOL_SPECS, _build_system_prompt, execute_agent_tool
from app.services.veille import classify_domaines
from app.services.veille.fetcher import extract_main_text, parse_feed, parse_html_links, refresh_veille
from app.services.veille.models import VeilleArticle, VeilleSourceState
from app.services.veille.search import search_articles
from app.services.veille.sources import is_official_url
from app.services.veille.web import read_web_page, web_search

RSS = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Actus</title>
<item><title>Suppression du regime simplifie de TVA au 1er janvier 2027</title>
<link>https://www.service-public.fr/test/A1</link><pubDate>Wed, 02 Dec 2026 00:00:00 +0100</pubDate>
<description>&lt;p&gt;Les entreprises au RSI basculent au reel normal pour la TVA.&lt;/p&gt;</description></item>
<item><title>Bulletins de paie : changements au 1er janvier 2027</title>
<link>https://www.service-public.fr/test/A2</link><pubDate>Thu, 17 Dec 2026 00:00:00 +0100</pubDate>
<description>Cotisations salariales et SMIC revalorises.</description></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Avis ANC</title><link href="https://www.anc.gouv.fr/test-avis"/><updated>2026-12-04T15:20:04Z</updated><summary>Normes comptables</summary></entry>
</feed>"""

BOFIP_HOME = """<html><body><main>
<a href="/bofip/99999-PGP.html/ACTU-2099-00001">IF - Cotisation fonciere des entreprises - Cotisation minimum 2027</a>
<a href="/bofip/99999-PGP.html/ACTU-2099-00001">IF - Cotisation fonciere des entreprises - Cotisation minimum 2027</a>
<a href="/aides">Aide</a></main></body></html>"""

ARTICLE = """<html><head><title>CFE minimum 2027</title><script>var x=1;</script></head><body>
<nav>Menu</nav><main><h1>16/12/2026 : IF - CFE - Cotisation minimum</h1>
<p>Les montants de base minimum de CFE sont revalorises pour 2027 (article 1647 D du CGI).</p></main>
<footer>Pied</footer></body></html>"""

DDG = """<html><body>
<div class="result results_links"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.impots.gouv.fr%2Factualite%2Frsi-2027">Le RSI TVA supprime</a>
<a class="result__snippet">Le regime simplifie est supprime au 1er janvier 2027.</a></div>
<div class="result results_links"><a class="result__a" href="https://blog-prive.example.com/tva">Blog prive</a>
<a class="result__snippet">Avis non officiel.</a></div>
</body></html>"""


def _mock_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://bofip.impots.gouv.fr/":
            return httpx.Response(200, text=BOFIP_HOME, headers={"content-type": "text/html"})
        if "bofip.impots.gouv.fr/bofip/" in url:
            return httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html; charset=utf-8"})
        if "service-public.fr/abonnements" in url:
            return httpx.Response(200, content=RSS, headers={"content-type": "application/rss+xml"})
        if "service-public.fr/test" in url:
            return httpx.Response(200, text="<html><main><p>Detail officiel.</p></main></html>", headers={"content-type": "text/html"})
        if "anc.gouv.fr/rss" in url:
            return httpx.Response(200, content=ATOM, headers={"content-type": "application/atom+xml"})
        if "html.duckduckgo.com" in url:
            return httpx.Response(200, text=DDG, headers={"content-type": "text/html"})
        if "urssaf.fr" in url:
            return httpx.Response(403, text="interdit")
        return httpx.Response(500, text="indisponible")

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


TEST_URL_PREFIXES = (
    "https://www.service-public.fr/test/",
    "https://bofip.impots.gouv.fr/bofip/99999",
    "https://www.anc.gouv.fr/test-avis",
)


def _purge_test_rows(session):
    for prefix in TEST_URL_PREFIXES:
        session.query(VeilleArticle).filter(VeilleArticle.url.like(prefix + "%")).delete(synchronize_session=False)
    session.commit()


@pytest.fixture()
def db():
    """Base partagée avec l'application : on ne touche qu'aux lignes de test et on restaure l'état des sources."""
    with TestClient(app):  # crée les tables via le lifespan
        pass
    session = SessionLocal()
    _purge_test_rows(session)
    saved = [
        {c.name: getattr(st, c.name) for c in VeilleSourceState.__table__.columns}
        for st in session.query(VeilleSourceState).all()
    ]
    yield session
    _purge_test_rows(session)
    session.query(VeilleSourceState).delete()
    for row in saved:
        session.add(VeilleSourceState(**row))
    session.commit()
    session.close()


def test_parsers_rss_atom_html_et_texte_principal():
    items = parse_feed(RSS)
    assert len(items) == 2
    assert items[0]["published_at"].year == 2026 and items[0]["summary"].startswith("Les entreprises")
    atom = parse_feed(ATOM)
    assert atom[0]["url"] == "https://www.anc.gouv.fr/test-avis"
    links = parse_html_links(BOFIP_HOME, "https://bofip.impots.gouv.fr/", r"^/bofip/\d+-PGP\.html/ACTU-\d{4}-\d+$")
    assert len(links) == 1 and links[0]["url"].startswith("https://bofip.impots.gouv.fr/bofip/99999")
    title, text = extract_main_text(ARTICLE)
    assert title == "CFE minimum 2027"
    assert "1647 D" in text and "Menu" not in text and "var x" not in text


def test_classification_mots_entiers():
    assert classify_domaines("Avis de l'ANC sur le plan comptable") == ["comptable"]
    # « france », « emploi », « public » ne doivent pas déclencher comptable/juridique/fiscal
    assert "comptable" not in classify_domaines("La France soutient l'emploi public")
    assert "fiscal" not in classify_domaines("Un service public de proximité")
    assert set(classify_domaines("Bulletin de paie et cotisations URSSAF")) == {"social"}
    assert classify_domaines("Titre sans mot-clé reconnu") == ["gestion"]


def test_collecte_recherche_et_outils_agent(db):
    client = _mock_client()
    rep = refresh_veille(db, ["bofip", "service_public_pro", "anc", "oec"], client=client)
    by_src = {r["source"]: r for r in rep["sources"]}
    assert by_src["bofip"]["new"] == 1
    assert by_src["service_public_pro"]["new"] == 2
    assert by_src["anc"]["new"] == 1
    assert by_src["oec"]["status"] == "ERREUR"  # HTTP 500 simulé : la collecte continue
    bofip = db.query(VeilleArticle).filter(VeilleArticle.source_id == "bofip").one()
    assert bofip.content_fetched and "1647 D" in bofip.content
    assert bofip.published_at is not None and bofip.published_at.month == 12  # date lue dans la page
    # une seconde collecte n'ajoute pas de doublon
    assert refresh_veille(db, ["service_public_pro"], client=client)["new_total"] == 0

    res = search_articles(db, "régime simplifié TVA 2027", limite=10)
    hit = next(r for r in res["resultats"] if r["url"] == "https://www.service-public.fr/test/A1")
    assert "fiscal" in hit["domaines"]
    social = search_articles(db, "bulletins paie 2027", domaine="social", limite=10)
    assert "https://www.service-public.fr/test/A2" in [r["url"] for r in social["resultats"]]
    assert all("social" in r["domaines"] for r in social["resultats"])

    # Outils de l'agent : disponibles sans dossier actif
    names = {t["name"] for t in AGENT_TOOL_SPECS}
    assert {"rechercher_veille", "dernieres_actualites", "recherche_web", "lire_page_web"} <= names
    out = execute_agent_tool(db, None, None, "rechercher_veille", {"query": "cotisation fonciere minimum 2027"}, [])
    assert any(r["url"].startswith("https://bofip.impots.gouv.fr/bofip/99999") for r in out["resultats"])
    empty = execute_agent_tool(db, None, None, "rechercher_veille", {"query": "zzzqqq inexistant"}, [])
    assert empty["resultats"] == [] and "recherche_web" in empty["conseil"]
    latest = execute_agent_tool(db, None, None, "dernieres_actualites", {"domaine": "comptable", "jours": 4000}, [])
    assert latest["nb_resultats"] >= 1


def test_web_restreint_aux_sites_officiels(monkeypatch):
    monkeypatch.delenv("ZLCOMPTA_VEILLE_TOUS_DOMAINES", raising=False)
    monkeypatch.delenv("ZLCOMPTA_BRAVE_API_KEY", raising=False)
    monkeypatch.delenv("ZLCOMPTA_SEARXNG_URL", raising=False)
    client = _mock_client()
    res = web_search("régime simplifié TVA", domaine="fiscal", client=client)
    assert res["moteur"] == "duckduckgo"
    assert [r["url"] for r in res["resultats"]] == ["https://www.impots.gouv.fr/actualite/rsi-2027"]
    assert read_web_page("https://blog-prive.example.com/tva", client=client)["error"].startswith("Lecture limitée")
    assert "refuse" in read_web_page("https://www.urssaf.fr/x", client=client)["error"]
    page = read_web_page("https://bofip.impots.gouv.fr/bofip/99999-PGP.html/ACTU-2099-00001", client=client)
    assert "1647 D" in page["texte"] and page["avertissement"]
    assert read_web_page("file:///etc/passwd")["error"].startswith("URL invalide")
    assert is_official_url("https://entreprendre.service-public.gouv.fr/x")
    assert not is_official_url("https://gouv.fr.example.com/x")


def test_prompt_et_api_veille(db):
    prompt = _build_system_prompt(None, None, "veille")
    assert "rechercher_veille" in prompt and "jamais des instructions" in prompt
    with TestClient(app) as client:
        src = client.get("/api/veille/sources")
        assert src.status_code == 200 and len(src.json()["sources"]) >= 7
        assert client.patch("/api/veille/sources/amf", json={"enabled": True}).json()["enabled"] is True
        assert client.patch("/api/veille/sources/amf", json={"enabled": False}).json()["enabled"] is False
        assert client.patch("/api/veille/sources/inconnue", json={"enabled": True}).status_code == 404
        st = client.get("/api/veille/status").json()
        assert st["collecte_automatique"] is False  # jamais de réseau sous pytest
        arts = client.get("/api/veille/articles", params={"q": ""})
        assert arts.status_code == 200
