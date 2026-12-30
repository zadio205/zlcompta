"""
Écran de secours de l'application installée (Mac et Windows).

La restauration se fait dans l'application : si la base est illisible, l'application ne démarre pas, et l'utilisateur serait
bloqué. Cet écran, servi à la même adresse, propose alors les sauvegardes du poste. La base illisible est mise de côté, jamais
effacée. Une fois la restauration faite, l'application démarre normalement.
"""
import html
import logging
import shutil
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy.exc import DatabaseError

from . import database as _db_mod
from .access import LocalAccessMiddleware
from .migrations import NewerDatabase, open_database

logger = logging.getLogger("zlcompta.secours")

_SUFFIXES = ("", "-wal", "-shm")
_STYLE = """body{font:15px/1.5 system-ui,"Segoe UI",sans-serif;background:#fafbf8;color:#14291a;margin:0;padding:40px 16px}
main{max-width:640px;margin:auto;background:#fff;border:1px solid #dfe8d5;border-radius:20px;padding:28px 32px}
h1{font-size:20px;margin:0 0 8px}h2{font-size:15px;margin:24px 0 8px}ul{list-style:none;padding:0;margin:0}
li{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-top:1px solid #edf2e6}
button{font:inherit;font-weight:600;border:0;border-radius:10px;padding:7px 14px;background:#4d7c0f;color:#fff;cursor:pointer}
button:disabled{opacity:.5;cursor:default}small{color:#5c7361}input{font:inherit;display:block;margin:8px 0;max-width:100%}
#message{margin-top:16px;padding:10px 14px;border-radius:10px;background:#fef3c7}#message:empty{display:none}"""
_SCRIPT = """
const message = document.getElementById('message'), buttons = () => document.querySelectorAll('button');
async function send(form) {
  buttons().forEach(b => b.disabled = true); message.textContent = 'Restauration en cours...';
  try {
    const answer = await fetch('/api/secours/restaurer', { method: 'POST', body: form });
    const body = await answer.json().catch(() => ({}));
    if (!answer.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'La restauration a échoué.');
    message.textContent = 'Sauvegarde restaurée. Ouverture de ZLCompta...';
    for (;;) {
      await new Promise(r => setTimeout(r, 500));
      const health = await fetch('/api/health').then(r => r.json()).catch(() => null);
      if (health && health.status === 'ok') { location.replace('/'); return; }
    }
  } catch (error) { message.textContent = error.message; buttons().forEach(b => b.disabled = false); }
}
document.querySelectorAll('[data-file]').forEach(b => b.addEventListener('click', () => {
  const form = new FormData(); form.append('name', b.dataset.file); send(form);
}));
document.getElementById('other').addEventListener('submit', e => { e.preventDefault(); send(new FormData(e.target)); });
"""


def database_problem() -> Exception | None:
    """Ouvre vraiment la base. Un fichier occupé ou un disque plein ne sont pas une base illisible."""
    try:
        open_database()
    except NewerDatabase as exc:
        return exc
    except DatabaseError as exc:
        if type(exc.orig) is sqlite3.DatabaseError:  # « file is not a database », « malformed »
            return exc
        raise
    return None


def _backups() -> list[Path]:
    """Sauvegardes complètes du poste, la plus récente d'abord."""
    found = []
    for path in Path(_db_mod.BACKUPS_DIR).glob("*.zip"):
        try:
            with zipfile.ZipFile(path) as zf:
                if "zlcompta.db" in zf.namelist():
                    found.append(path)
        except (OSError, zipfile.BadZipFile):
            continue
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def _set_aside() -> list[tuple[Path, Path]]:
    """Renomme la base illisible et ses fichiers annexes. Renvoie de quoi revenir en arrière."""
    _db_mod.engine.dispose()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    moved = []
    for suffix in _SUFFIXES:
        source = Path(f"{_db_mod.DB_PATH}{suffix}")
        if source.exists():
            target = source.with_name(f"zlcompta-illisible-{stamp}.db{suffix}")
            shutil.move(source, target)
            moved.append((source, target))
    return moved


def _put_back(moved: list[tuple[Path, Path]]) -> None:
    _db_mod.engine.dispose()
    for suffix in _SUFFIXES:
        Path(f"{_db_mod.DB_PATH}{suffix}").unlink(missing_ok=True)
    for source, target in moved:
        shutil.move(target, source)


def _page(problem: Exception) -> str:
    if isinstance(problem, NewerDatabase):
        body = f"""<h1>Installez la dernière version de ZLCompta</h1><p>{html.escape(str(problem))}</p>
<p><a href="https://github.com/zadio205/zlcompta/releases/latest">Télécharger la dernière version</a></p>"""
        return f'<!DOCTYPE html><html lang="fr"><meta charset="utf-8"><title>ZLCompta</title><style>{_STYLE}</style><main>{body}</main></html>'
    items = "".join(
        f"<li><span>{datetime.fromtimestamp(p.stat().st_mtime):%d/%m/%Y à %H:%M}<br><small>{html.escape(p.name)}</small></span>"
        f'<button type="button" data-file="{html.escape(p.name)}">Restaurer</button></li>'
        for p in _backups()
    )
    return f"""<!DOCTYPE html><html lang="fr"><meta charset="utf-8"><title>ZLCompta</title><style>{_STYLE}</style><main>
<h1>Vos données ne peuvent pas être lues</h1>
<p>Le fichier de la base est abîmé. Restaurez une sauvegarde : ce qui a été saisi après elle sera à refaire.
Le fichier abîmé est mis de côté, il n'est pas effacé.</p>
<h2>Sauvegardes de ce poste</h2>{f"<ul>{items}</ul>" if items else "<p>Aucune sauvegarde complète sur ce poste.</p>"}
<h2>Une autre sauvegarde (.zip, .db ou .zlbak)</h2>
<form id="other"><input type="file" name="file" accept=".zip,.db,.zlbak" required>
<input type="password" name="passphrase" placeholder="Phrase de passe, si la copie est chiffrée" size="40" autocomplete="off"><button>Restaurer ce fichier</button></form>
<div id="message" role="status"></div></main><script>{_SCRIPT}</script></html>"""


def create_recovery_app(problem: Exception, on_restored) -> FastAPI:
    app = FastAPI(title="ZLCompta, écran de secours", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalAccessMiddleware)

    @app.get("/api/health")
    def health():
        # Le lanceur affiche la page dès cette réponse ; l'écran, lui, attend « ok »
        return {"status": "secours", "app": "ZLCompta"}

    @app.post("/api/secours/restaurer")
    async def restore(name: str = Form(default=""), file: UploadFile | None = File(default=None), passphrase: str = Form(default="")):
        if isinstance(problem, NewerDatabase):
            raise HTTPException(status_code=409, detail="Installez la dernière version de ZLCompta : vos données sont intactes.")
        from .routers.system import restore_backup

        chosen = next((p for p in _backups() if p.name == name), None)
        if chosen is None and (file is None or not file.filename):
            raise HTTPException(status_code=400, detail="Choisissez une sauvegarde.")
        moved = _set_aside()
        try:
            open_database()  # base neuve, que la restauration remplace
            with _db_mod.SessionLocal() as db:
                if chosen is not None:
                    with open(chosen, "rb") as f:
                        await restore_backup(file=UploadFile(f, filename=chosen.name), passphrase="", db=db)
                else:
                    await restore_backup(file=file, passphrase=passphrase, db=db)
        except BaseException:
            _put_back(moved)
            raise
        logger.warning("Base restaurée depuis %s. Fichier abîmé gardé : %s", name or file.filename, [t.name for _, t in moved])
        on_restored()
        return {"status": "ok"}

    @app.get("/{path:path}")
    def page(path: str):
        return HTMLResponse(_page(problem), headers={"Cache-Control": "no-store"})

    return app


def run_if_needed(host: str, port: int) -> bool:
    """Vrai si l'application peut démarrer, tout de suite ou après une restauration."""
    problem = database_problem()
    if problem is None:
        return True
    logger.error("Écran de secours : %s", problem)
    done = False

    def finished() -> None:
        nonlocal done
        done = True
        server.should_exit = True

    server = uvicorn.Server(uvicorn.Config(create_recovery_app(problem, finished), host=host, port=port, log_level="info", access_log=False))
    server.run()
    return done
