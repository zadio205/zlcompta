"""Le site : interface commune, choix du cabinet, écran du propriétaire et relais vers chaque cabinet."""
from __future__ import annotations

import asyncio
import contextlib
import re
from contextlib import asynccontextmanager
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ..services import mailer
from .registry import AT_CABINET, DEMO, FOR_BUSINESS, FOR_CABINET, ON_PORTAL, Registry
from .outages import Outages
from .spaces import Space, Spaces, SpaceUnavailable

SPACE_COOKIE = "zlc_espace"
_COOKIE_AGE = 400 * 24 * 3600
_MAX_OWN_BODY = 2 * 1024 * 1024  # adresses du portail lui-même ; un cabinet applique ses propres limites
_SAFE = {"GET", "HEAD", "OPTIONS"}
_SLUG = re.compile(r"[a-z0-9]{1,40}")
_HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"}
# Fixés par le portail, jamais repris du navigateur
_OWN_HEADERS = {"cookie", "x-zl-portail", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "forwarded"}


class CabinetReq(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    contact_name: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=150)
    hosting: Literal["PORTAIL", "CABINET"] = ON_PORTAL
    usage: Literal["CABINET", "ENTREPRISE"] = FOR_CABINET


class ContactReq(BaseModel):
    contact_name: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=150)


class Person(BaseModel):
    full_name: str = Field(max_length=120)
    role: Literal["EXPERT_COMPTABLE", "COLLABORATEUR", "DIRIGEANT"]
    is_active: bool
    last_seen_at: Optional[str] = Field(default=None, max_length=40)


class ReportReq(BaseModel):
    users: list[Person] = Field(max_length=5000)


class SpaceReq(BaseModel):
    space: str = Field(max_length=60)


def _cookies(request: Request) -> dict[str, str]:
    try:
        return {k: m.value for k, m in SimpleCookie(request.headers.get("cookie", "")).items()}
    except CookieError:
        return {}


def create_site(data_dir: Path, static_dir: Path, page_policy: str) -> FastAPI:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    registry = Registry(data_dir / "portail.db")

    def usage_of(slug: str) -> str:
        return (registry.get(slug) or {}).get("usage", FOR_CABINET)

    spaces = Spaces(data_dir / "cabinets", usage_of)

    def active_slugs() -> list[str]:
        return [DEMO, *(c["slug"] for c in registry.all() if not c["suspended_at"] and c["hosting"] == ON_PORTAL)]

    def known(slug: str) -> dict | None:
        if slug == DEMO:
            return {"slug": DEMO, "name": "Démonstration", "suspended_at": None}
        cabinet = registry.get(slug) if _SLUG.fullmatch(slug) else None
        return cabinet if cabinet and cabinet["hosting"] == ON_PORTAL else None

    outages = Outages(lambda slug: (known(slug) or {}).get("name", slug))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        keeper = asyncio.create_task(spaces.keep_running(active_slugs, outages.note))
        yield
        keeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await keeper
        await spaces.close()

    app = FastAPI(title="ZLCompta, portail web", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in _SAFE and origin is not None and urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower():
            return JSONResponse({"detail": "Requête refusée : elle provient d'un autre site."}, status_code=403)
        if request.url.path.startswith("/portail/") and request.method not in _SAFE:
            size = request.headers.get("content-length", "0" if "transfer-encoding" not in request.headers else "")
            if not size.isdigit() or int(size) > _MAX_OWN_BODY:
                return JSONResponse({"detail": "Envoi trop volumineux."}, status_code=413)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        if request.url.scheme == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.url.path.startswith("/portail/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(SpaceUnavailable)
    async def unavailable(_request: Request, _exc: SpaceUnavailable):
        return JSONResponse({"detail": "Votre espace redémarre : réessayez dans un instant."}, status_code=503, headers={"Retry-After": "5"})

    @app.exception_handler(httpx.TransportError)
    async def too_slow(_request: Request, _exc: httpx.TransportError):
        return JSONResponse({"detail": "L'espace met trop de temps à répondre. Attendez une minute, actualisez la page, puis recommencez si besoin."}, status_code=504)

    # --- Relais vers le cabinet ---
    def outgoing(request: Request, slug: str) -> list[tuple[str, str]]:
        """En-têtes transmis. Un cabinet ne reçoit que ses propres cookies, pas ceux d'un autre cabinet du même navigateur."""
        headers = [(k, v) for k, v in request.headers.items() if k not in _HOP_BY_HOP and k not in _OWN_HEADERS]
        own = "; ".join(f"{k}={v}" for k, v in _cookies(request).items() if k in (f"zlc_session_{slug}", f"zlc_appareil_{slug}"))
        if own:
            headers.append(("cookie", own))
        headers.append(("x-forwarded-for", request.client.host if request.client else ""))
        headers.append(("x-forwarded-proto", request.url.scheme))
        return headers

    async def relay(request: Request, space: Space) -> Response:
        await space.ensure()
        has_body = "content-length" in request.headers or "transfer-encoding" in request.headers
        url = httpx.URL("http://cabinet", raw_path=request.scope["raw_path"] + (b"?" + request.scope["query_string"] if request.scope["query_string"] else b""))
        upstream = space.client.build_request(
            request.method, url, headers=outgoing(request, space.slug), content=request.stream() if has_body else None
        )
        try:
            answer = await space.client.send(upstream, stream=True)
        except httpx.TransportError:
            return JSONResponse({"detail": "Votre espace ne répond pas : réessayez dans un instant."}, status_code=502)
        response = StreamingResponse(answer.aiter_raw(), status_code=answer.status_code, background=BackgroundTask(answer.aclose))
        response.raw_headers = [(k.lower(), v) for k, v in answer.headers.raw if k.decode("latin-1").lower() not in _HOP_BY_HOP]
        return response

    # --- Choix du cabinet ---
    def remember(response: Response, request: Request, slug: str) -> None:
        response.set_cookie(SPACE_COOKIE, slug, max_age=_COOKIE_AGE, httponly=True, samesite="strict", secure=request.url.scheme == "https", path="/")

    @app.post("/portail/api/entrer")
    async def enter(payload: SpaceReq, request: Request, response: Response):
        """Dirige ce navigateur vers un cabinet. N'ouvre aucun droit : le cabinet vérifie ensuite le lien ou l'appareil."""
        cabinet = known(payload.space)
        if cabinet is None:
            raise HTTPException(status_code=404, detail="Ce lien n'est plus valable. Demandez-en un nouveau à la personne qui vous a invité.")
        remember(response, request, cabinet["slug"])
        return {"status": "ok"}

    @app.get("/portail/api/espaces")
    async def my_spaces(request: Request):
        """Cabinets auxquels ce navigateur est déjà relié."""
        cookies = _cookies(request)
        slugs = [k.removeprefix("zlc_appareil_") for k in cookies if k.startswith("zlc_appareil_")]
        found = [known(s) for s in slugs]
        return [{"space": c["slug"], "name": c["name"], "current": c["slug"] == cookies.get(SPACE_COOKIE)} for c in found if c]

    # --- Écran du propriétaire du logiciel ---
    async def owner(request: Request) -> str:
        """Le propriétaire est l'expert-comptable de l'espace de démonstration : même lien, même appareil reconnu."""
        space = spaces.get(DEMO)
        await space.ensure()
        cookies = [(k, v) for k, v in outgoing(request, DEMO) if k in ("cookie", "x-forwarded-for", "x-forwarded-proto")]
        answer = await space.client.get("/api/auth/status", headers=cookies, timeout=30)
        status = answer.json() if answer.status_code == 200 else {}
        if not status.get("manages_cabinets"):
            raise HTTPException(status_code=403, detail="Réservé au propriétaire du logiciel.")
        return status["user"]["full_name"]

    def cabinet_or_404(slug: str) -> dict:
        cabinet = registry.get(slug) if _SLUG.fullmatch(slug) else None
        if cabinet is None:
            raise HTTPException(status_code=404, detail="Espace introuvable.")
        return cabinet

    async def people(cabinet: dict) -> dict:
        reported = cabinet.pop("people")
        if cabinet["hosting"] == AT_CABINET:
            return {**cabinet, "users": reported, "available": True}
        if cabinet["suspended_at"]:
            return {**cabinet, "users": [], "available": True}
        try:
            answer = await spaces.get(cabinet["slug"]).ask("GET", "/utilisateurs")
            answer.raise_for_status()
            return {**cabinet, "users": answer.json(), "available": True}
        except (SpaceUnavailable, httpx.HTTPError):
            return {**cabinet, "users": [], "available": False}

    async def first_link(cabinet: dict, invited_by: str) -> dict:
        answer = await spaces.get(cabinet["slug"]).ask(
            "POST", "/premier-acces", json={"full_name": cabinet["contact_name"], "email": cabinet["email"], "invited_by": invited_by}
        )
        if answer.status_code != 200:
            raise HTTPException(status_code=answer.status_code, detail=answer.json().get("detail", "Invitation impossible."))
        return answer.json()["invitation"]

    @app.get("/portail/api/cabinets")
    async def list_cabinets(_owner: str = Depends(owner)):
        return await asyncio.gather(*(people(c) for c in registry.all()))

    @app.post("/portail/api/cabinets")
    async def add_cabinet(payload: CabinetReq, me: str = Depends(owner)):
        name, contact = payload.name.strip(), payload.contact_name.strip()
        business = payload.usage == FOR_BUSINESS
        if not name or not contact:
            raise HTTPException(status_code=400, detail=f"Indiquez le nom {'de l’entreprise et celui de son dirigeant' if business else 'du cabinet et celui de l’expert-comptable'}.")
        if business and payload.hosting != ON_PORTAL:
            raise HTTPException(status_code=400, detail="L'espace d'une entreprise est hébergé sur ce site. Pour garder ses données chez elle, elle installe l'application.")
        if payload.hosting == ON_PORTAL and mailer.is_configured() and not mailer.is_address(payload.email.strip()):
            raise HTTPException(status_code=400, detail=f"Indiquez l'adresse e-mail {'du dirigeant' if business else 'de l’expert-comptable'} : le code d'activation y sera envoyé.")
        cabinet = registry.add(name, contact, payload.email.strip(), payload.hosting, payload.usage)
        if payload.hosting == AT_CABINET:
            return {"slug": cabinet["slug"], "attach_key": registry.new_key(cabinet["slug"])}
        return {"slug": cabinet["slug"], "invitation": await first_link(cabinet, me)}

    @app.post("/portail/api/cabinets/{slug}/invitation")
    async def renew_first_link(slug: str, payload: ContactReq, me: str = Depends(owner)):
        """Tant que personne n'est entré. Ensuite, le cabinet est seul maître de ses accès."""
        cabinet = cabinet_or_404(slug)
        if cabinet["hosting"] != ON_PORTAL:
            raise HTTPException(status_code=409, detail="Ce cabinet a son propre serveur : il crée lui-même ses liens.")
        if cabinet["suspended_at"]:
            raise HTTPException(status_code=409, detail="Rétablissez d'abord l'accès à cet espace.")
        wanted = {**cabinet, "contact_name": payload.contact_name.strip() or cabinet["contact_name"], "email": payload.email.strip()}
        link = await first_link(wanted, me)
        registry.set_contact(slug, wanted["contact_name"], wanted["email"])
        return {"slug": slug, "invitation": link}

    @app.post("/portail/api/cabinets/{slug}/cle")
    async def renew_key(slug: str, _owner: str = Depends(owner)):
        if cabinet_or_404(slug)["hosting"] != AT_CABINET:
            raise HTTPException(status_code=409, detail="Ce cabinet est hébergé sur le portail : il n'a pas besoin de clé.")
        return {"slug": slug, "attach_key": registry.new_key(slug)}

    @app.post("/portail/api/rattachement")
    async def report(payload: ReportReq, request: Request):
        """Appelé par le serveur d'un cabinet hébergé chez lui."""
        key = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not key or not registry.report(key, [p.model_dump() for p in payload.users]):
            raise HTTPException(status_code=403, detail="Clé de rattachement refusée.")
        return {"status": "ok"}

    @app.post("/portail/api/cabinets/{slug}/suspendre")
    async def suspend(slug: str, _owner: str = Depends(owner)):
        """Coupe l'accès du cabinet, sans toucher à ses données. Un cabinet qui a son serveur continue de travailler."""
        cabinet = cabinet_or_404(slug)
        registry.suspend(slug, True)
        if cabinet["hosting"] == ON_PORTAL:
            await spaces.get(slug).stop()
        return {"status": "ok"}

    @app.post("/portail/api/cabinets/{slug}/retablir")
    async def resume(slug: str, _owner: str = Depends(owner)):
        cabinet_or_404(slug)
        registry.suspend(slug, False)
        return {"status": "ok"}

    # --- API du cabinet ---
    @app.get("/api/health")
    async def health():
        return {"status": "ok", "app": "ZLCompta"}

    @app.get("/portail/api/etat")
    async def state():
        """Pour un service de surveillance : 503 dès qu'un espace est en panne, sans dire lequel."""
        return JSONResponse({"status": "panne" if outages.down else "ok", "en_panne": outages.down}, status_code=503 if outages.down else 200)

    @app.api_route("/api/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    async def cabinet_api(path: str, request: Request):
        if path.split("/")[0] == "interne":
            raise HTTPException(status_code=404, detail="Endpoint introuvable")
        cabinet = known(_cookies(request).get(SPACE_COOKIE, ""))
        if cabinet is None:
            if path == "auth/status":
                return {"server_mode": True, "by_invitation": True, "hosted": True, "setup_required": False, "user": None}
            return JSONResponse({"detail": "Ouvrez votre lien d'invitation.", "code": "auth_required"}, status_code=401)
        if cabinet["suspended_at"]:
            if path == "auth/status":
                return {"server_mode": True, "by_invitation": True, "hosted": True, "setup_required": False, "user": None, "suspended": True, "usage": cabinet.get("usage", FOR_CABINET)}
            return JSONResponse({"detail": "L'accès à cet espace est suspendu.", "code": "auth_required"}, status_code=403)
        return await relay(request, spaces.get(cabinet["slug"]))

    # --- Interface, la même pour tous ---
    if (static_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(static_dir / "assets")), name="assets")

    @app.get("/{path:path}")
    def interface(path: str):
        if path.startswith("portail/"):
            raise HTTPException(status_code=404, detail="Endpoint introuvable")
        candidate = (static_dir / path).resolve()
        if path and candidate.is_relative_to(static_dir.resolve()) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-store", "Content-Security-Policy": page_policy})

    return app
