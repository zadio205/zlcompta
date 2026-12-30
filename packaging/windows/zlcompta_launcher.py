"""
Lanceur natif Windows de ZLCompta (ZLCompta.exe).

Équivalent Windows de l'enveloppe Swift macOS (packaging/macos/ZLComptaApp.swift) :
  1. crée le dossier de données %LOCALAPPDATA%\\ZLCompta ;
  2. démarre le moteur comptable « zlcompta-backend.exe » (FastAPI/uvicorn) en
     arrière-plan sur 127.0.0.1:<port libre>, sans fenêtre console ;
  3. affiche l'interface React dans une fenêtre native Edge WebView2 (pywebview) ;
  4. arrête proprement le moteur à la fermeture (Job Object Windows : le moteur
     ne peut pas rester orphelin même si le lanceur est tué) ;
  5. vérifie les mises à jour sur les releases GitHub (installeur *-Windows-x64-Setup.exe,
     contrôle SHA-256 et signature de l'éditeur) et relance l'installeur en mode silencieux.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

APP_NAME = "ZLCompta"
DEFAULT_REPO = "zadio205/zlcompta"
PREFERRED_PORT = 18420
IS_WINDOWS = sys.platform == "win32"


# --------------------------------------------------------------------------- #
# Chemins
# --------------------------------------------------------------------------- #

def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def app_version() -> str:
    env = os.environ.get("ZLCOMPTA_VERSION", "").strip()
    if env:
        return env
    vf = app_dir() / "VERSION"
    try:
        return vf.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def data_dir() -> Path:
    override = os.environ.get("ZLCOMPTA_DATA_DIR", "").strip()
    if override:
        p = Path(override).expanduser()
    else:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        p = Path(base) / APP_NAME
    (p / "logs").mkdir(parents=True, exist_ok=True)
    return p


def log(msg: str) -> None:
    try:
        with open(data_dir() / "logs" / "launcher.log", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Win32 : boîtes de dialogue, instance unique, Job Object
# --------------------------------------------------------------------------- #

MB_OK, MB_YESNO, MB_ICONINFO, MB_ICONERROR, MB_ICONQUESTION = 0x0, 0x4, 0x40, 0x10, 0x20
IDYES = 6


def message_box(text: str, title: str = APP_NAME, flags: int = MB_OK | MB_ICONINFO) -> int:
    if IS_WINDOWS:
        return ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    print(f"[{title}] {text}")
    return IDYES


_mutex_handle = None


def acquire_single_instance() -> bool:
    """Empêche deux ZLCompta simultanés (deux moteurs sur la même base SQLite)."""
    global _mutex_handle
    if not IS_WINDOWS:
        return True
    ERROR_ALREADY_EXISTS = 183
    _mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ZLCompta.SingleInstance")
    return ctypes.windll.kernel32.GetLastError() != ERROR_ALREADY_EXISTS


def attach_kill_on_close_job(proc: subprocess.Popen) -> None:
    """Rattache le moteur à un Job Object : il meurt avec le lanceur, quoi qu'il arrive."""
    if not IS_WINDOWS:
        return
    try:
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        hproc = k32.OpenProcess(0x0001 | 0x0100, False, proc.pid)  # TERMINATE | SET_QUOTA
        k32.AssignProcessToJobObject(job, hproc)
        k32.CloseHandle(hproc)
        # Le handle du job reste ouvert volontairement jusqu'à la fin du lanceur.
        globals()["_job_handle"] = job
    except Exception as exc:  # pragma: no cover - best effort
        log(f"Job Object indisponible : {exc!r}")


# --------------------------------------------------------------------------- #
# Moteur backend
# --------------------------------------------------------------------------- #

def is_port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def find_port(preferred: int = PREFERRED_PORT) -> int:
    if is_port_free(preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def backend_executable() -> Path:
    name = "zlcompta-backend.exe" if IS_WINDOWS else "zlcompta-backend"
    return app_dir() / name


class Backend:
    def __init__(self, port: int, ddir: Path):
        self.port = port
        self.ddir = ddir
        self.proc: Optional[subprocess.Popen] = None
        self._logfh = None
        # Connue de cette fenêtre et du moteur seulement : les autres sessions du même ordinateur n'obtiennent rien
        self.key = secrets.token_urlsafe(32)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def opening_url(self, target: str = "") -> str:
        """Adresse à ouvrir : celles de ZLCompta reçoivent la clé de ce lancement, les autres ne changent pas."""
        target = target or self.url
        if not target.startswith(self.url):
            return target
        return f"{self.url}ouvrir?" + urllib.parse.urlencode({"cle": self.key, "vers": target[len(self.url) - 1:]})

    def start(self) -> None:
        exe = backend_executable()
        if not exe.is_file():
            raise FileNotFoundError(f"Moteur introuvable : {exe}")
        root = app_dir()
        env = dict(os.environ)
        env.update({
            "ZLCOMPTA_ENV": "production",
            "ZLCOMPTA_SEED_DEMO": "0",
            "ZLCOMPTA_HOST": "127.0.0.1",
            "ZLCOMPTA_PORT": str(self.port),
            "ZLCOMPTA_LAUNCH_KEY": self.key,
            "ZLCOMPTA_DATA_DIR": str(self.ddir),
            "ZLCOMPTA_STATIC_DIR": str(root / "frontend"),
            "ZLCOMPTA_BUNDLED_DATA_DIR": str(root / "bundled_data"),
            "PYTHONIOENCODING": "utf-8",
        })
        stdout_log = self.ddir / "logs" / "backend-stdout.log"
        if stdout_log.exists() and stdout_log.stat().st_size > 5 * 1024 * 1024:
            stdout_log.replace(stdout_log.with_suffix(".1.log"))
        self._logfh = open(stdout_log, "ab")
        flags = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(
            [str(exe)],
            cwd=str(root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=self._logfh,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        attach_kill_on_close_job(self.proc)
        log(f"Moteur démarré (pid {self.proc.pid}) sur {self.url}")

    def wait_healthy(self, timeout: float = 90.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(self.url + "api/health", timeout=2) as r:
                    if r.status < 500:
                        return True
            except Exception:
                pass
            time.sleep(0.4)
        return False

    def stop(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        try:
            self.proc.terminate()
            self.proc.wait(timeout=8)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        log("Moteur arrêté")


# --------------------------------------------------------------------------- #
# Mises à jour (GitHub Releases)
# --------------------------------------------------------------------------- #

def parse_version(raw: str) -> tuple[list[int], bool]:
    s = raw.strip()
    if s.lower().startswith("v"):
        s = s[1:]
    core, _, pre = s.partition("-")
    parts = []
    for seg in core.split("."):
        m = re.match(r"\d+", seg)
        parts.append(int(m.group()) if m else 0)
    return (parts or [0]), bool(pre)


def is_newer(remote: str, local: str) -> bool:
    r, rpre = parse_version(remote)
    l, lpre = parse_version(local)
    for i in range(max(len(r), len(l))):
        rv = r[i] if i < len(r) else 0
        lv = l[i] if i < len(l) else 0
        if rv != lv:
            return rv > lv
    return lpre and not rpre


def select_windows_asset(assets: list[dict]) -> Optional[dict]:
    exes = [a for a in assets if a.get("name", "").lower().endswith(".exe")]
    for a in exes:
        n = a["name"].lower()
        if "windows" in n and ("x64" in n or "amd64" in n):
            return a
    return exes[0] if exes else None


def _http_get(url: str, timeout: float = 15.0) -> bytes:
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"ZLCompta-Windows-Updater/{app_version()}",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def expected_sha256(asset: dict, assets: list[dict]) -> Optional[str]:
    digest = (asset.get("digest") or "").strip().lower()
    if digest.startswith("sha256:"):
        return digest.split(":", 1)[1]
    names = {a["name"].lower(): a for a in assets}
    side = names.get(asset["name"].lower() + ".sha256") or names.get("sha256sums.txt")
    if not side:
        return None
    try:
        text = _http_get(side["browser_download_url"], 10).decode("utf-8", "replace")
    except Exception:
        return None
    for line in text.splitlines():
        if asset["name"].lower() in line.lower() or len([ln for ln in text.splitlines() if ln.strip()]) == 1:
            m = re.search(r"\b([A-Fa-f0-9]{64})\b", line)
            if m:
                return m.group(1).lower()
    return None


def publisher_key() -> str:
    """Clé publique de l'éditeur, livrée avec cette version. Vide : l'éditeur ne signe pas encore ses versions."""
    try:
        return (app_dir() / "cle-publication.txt").read_text(encoding="ascii").strip()
    except OSError:
        return ""


def signed_by_publisher(assets: list[dict], tag: str, name: str, sha256: str, key: str) -> bool:
    """Signature faite hors de GitHub (packaging/signer_version.py) : un compte GitHub volé ne suffit pas à publier."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    # Le nom porte la version : une ancienne version signée ne peut pas être présentée comme nouvelle
    if f"-{tag.lstrip('v')}-" not in name:
        return False
    try:
        url = next(a["browser_download_url"] for a in assets if a.get("name") == "signatures.json")
        signature = base64.b64decode(json.loads(_http_get(url, 10))[name], validate=True)
        Ed25519PublicKey.from_public_bytes(base64.b64decode(key, validate=True)).verify(
            signature, f"zlcompta-publication\n{name}\n{sha256}".encode())
        return True
    except (StopIteration, KeyError, TypeError, ValueError, OSError, InvalidSignature):
        return False


class Updater:
    def __init__(self, launcher: "Launcher"):
        self.launcher = launcher
        self._busy = False

    @property
    def repo(self) -> str:
        return os.environ.get("ZLCOMPTA_GITHUB_REPO", "").strip() or DEFAULT_REPO

    def check(self, interactive: bool) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            self._check(interactive)
        except Exception as exc:
            log(f"Mise à jour : erreur {exc!r}")
            if interactive:
                message_box(
                    f"Impossible de vérifier les mises à jour ({exc}).\nVérifiez votre accès Internet et réessayez.",
                    flags=MB_OK | MB_ICONERROR,
                )
        finally:
            self._busy = False

    def _check(self, interactive: bool) -> None:
        current = app_version()
        rel = json.loads(_http_get(f"https://api.github.com/repos/{self.repo}/releases/latest"))
        tag = rel.get("tag_name") or ""
        asset = select_windows_asset(rel.get("assets") or [])
        if not tag or not is_newer(tag, current) or asset is None:
            if interactive:
                message_box(f"ZLCompta {current} est à jour.")
            return
        key = publisher_key()
        if key and not interactive and not any(a.get("name") == "signatures.json" for a in rel["assets"]):
            log(f"Mise à jour {tag} pas encore signée par l'éditeur")
            return
        answer = message_box(
            f"Une nouvelle version de ZLCompta est disponible : {tag.lstrip('v')}\n"
            f"(version installée : {current}).\n\n"
            "Télécharger et installer maintenant ? Vos données sont conservées.\n"
            "ZLCompta se fermera puis redémarrera automatiquement.",
            flags=MB_YESNO | MB_ICONQUESTION,
        )
        if answer != IDYES:
            return
        sha = expected_sha256(asset, rel.get("assets") or [])
        if not sha:
            message_box("L'empreinte de contrôle de cette version est introuvable. Mise à jour annulée par sécurité.\n"
                        "Réessayez plus tard ou téléchargez l'installeur depuis la page du projet.",
                        flags=MB_OK | MB_ICONERROR)
            return
        if key and not signed_by_publisher(rel["assets"], tag, asset["name"], sha, key):
            message_box("Cette version ne porte pas la signature de l'éditeur de ZLCompta. Mise à jour annulée par sécurité.",
                        flags=MB_OK | MB_ICONERROR)
            return
        tmp = Path(tempfile.mkdtemp(prefix="zlcompta-update-")) / asset["name"]
        data = _http_get(asset["browser_download_url"], timeout=600)
        if hashlib.sha256(data).hexdigest().lower() != sha:
            message_box("Le fichier téléchargé est corrompu (SHA-256 invalide). Mise à jour annulée.",
                        flags=MB_OK | MB_ICONERROR)
            return
        tmp.write_bytes(data)
        log(f"Mise à jour {tag} téléchargée : {tmp}")
        # L'installeur Inno Setup ferme ZLCompta (CloseApplications) puis le relance.
        subprocess.Popen([str(tmp), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                         close_fds=True)
        self.launcher.quit()


# --------------------------------------------------------------------------- #
# Interface (pywebview / Edge WebView2)
# --------------------------------------------------------------------------- #

SPLASH_HTML = """<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Segoe UI",system-ui,sans-serif;background:#fafbf8;color:#14291a;height:100vh;display:flex;align-items:center;justify-content:center}
.card{text-align:center;padding:40px 48px;border-radius:24px;background:#fff;border:1px solid #dfe8d5;box-shadow:0 12px 36px rgba(20,41,26,.06);max-width:440px}
h1{font-size:22px;font-weight:700;letter-spacing:-.02em} h1 span{color:#65a30d}
p{font-size:13px;color:#5c7361;margin-top:8px}
.bar{margin:22px auto 0;width:180px;height:4px;background:#eaf1e2;border-radius:999px;overflow:hidden}
.bar i{display:block;width:45%;height:100%;background:#65a30d;border-radius:999px;animation:s 1.1s ease-in-out infinite}
@keyframes s{0%{transform:translateX(-100%)}100%{transform:translateX(260%)}}
</style></head><body><div class="card"><h1>ZL<span>Compta</span></h1>
<p>Démarrage du moteur comptable &amp; fiscal PCG 2025…</p><div class="bar"><i></i></div></div></body></html>"""


def error_html(detail: str, logs: Path) -> str:
    esc = detail.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><style>
body{{font-family:"Segoe UI",sans-serif;background:#fafbf8;color:#14291a;display:flex;align-items:center;justify-content:center;height:100vh;margin:0}}
.card{{max-width:560px;background:#fff;border:1px solid #f1d5d5;border-radius:20px;padding:32px}}
h2{{color:#b42318;font-size:18px}} pre{{white-space:pre-wrap;font-size:12px;background:#f7f7f5;padding:12px;border-radius:10px}}
</style></head><body><div class="card"><h2>Le moteur ZLCompta n'a pas pu démarrer</h2>
<pre>{esc}</pre><p style="font-size:13px">Journaux : {logs}</p></div></body></html>"""


class Launcher:
    def __init__(self) -> None:
        self.ddir = data_dir()
        self.backend = Backend(find_port(), self.ddir)
        self.updater = Updater(self)
        self.window = None

    # -- menu actions -------------------------------------------------------
    def reload(self) -> None:
        if self.window:
            self.window.load_url(self.backend.opening_url())

    def open_browser(self) -> None:
        webbrowser.open(self.backend.opening_url())

    def open_data(self) -> None:
        os.startfile(str(self.ddir)) if IS_WINDOWS else webbrowser.open(self.ddir.as_uri())

    def open_logs(self) -> None:
        p = self.ddir / "logs"
        os.startfile(str(p)) if IS_WINDOWS else webbrowser.open(p.as_uri())

    def print_page(self) -> None:
        if self.window:
            self.window.evaluate_js("window.print()")

    def about(self) -> None:
        message_box(
            f"ZLCompta v{app_version()}\n\n"
            "Suite Comptable & Fiscale Française\n"
            "PCG 2025 • Liasses • EDI-TDFC & EDI-TVA • FEC • Factur-X\n\n"
            f"Données stockées localement dans :\n{self.ddir}"
        )

    def check_updates(self) -> None:
        threading.Thread(target=self.updater.check, args=(True,), daemon=True).start()

    def quit(self) -> None:
        if self.window:
            self.window.destroy()

    # -- démarrage ---------------------------------------------------------
    def _boot(self) -> None:
        try:
            self.backend.start()
        except Exception as exc:
            log(f"Échec du démarrage : {exc!r}")
            self.window.load_html(error_html(str(exc), self.ddir / "logs"))
            return
        if self.backend.wait_healthy():
            self.window.load_url(self.backend.opening_url())
            time.sleep(5)
            if os.environ.get("ZLCOMPTA_DISABLE_UPDATES", "") != "1":
                self.updater.check(interactive=False)
        else:
            code = self.backend.proc.poll() if self.backend.proc else None
            self.window.load_html(error_html(
                f"Le moteur ne répond pas (code de sortie : {code}).", self.ddir / "logs"))

    def run(self) -> None:
        try:
            import webview
            from webview.menu import Menu, MenuAction, MenuSeparator
        except Exception as exc:  # WebView2/pythonnet indisponible : repli navigateur
            log(f"pywebview indisponible ({exc!r}) : ouverture dans le navigateur")
            return self.run_in_browser()

        # pywebview confie les liens « nouvel onglet » au navigateur : un PDF de ZLCompta doit y arriver avec la clé
        system_open = webbrowser.open
        webbrowser.open = lambda url, *args, **kwargs: system_open(self.backend.opening_url(url), *args, **kwargs)
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        menu = [
            Menu("Fichier", [
                MenuAction("Actualiser", self.reload),
                MenuAction("Imprimer…", self.print_page),
                MenuSeparator(),
                MenuAction("Ouvrir dans le navigateur", self.open_browser),
                MenuAction("Ouvrir le dossier des données", self.open_data),
                MenuAction("Voir les journaux", self.open_logs),
                MenuSeparator(),
                MenuAction("Quitter", self.quit),
            ]),
            Menu("Aide", [
                MenuAction("Rechercher des mises à jour…", self.check_updates),
                MenuAction("À propos de ZLCompta", self.about),
            ]),
        ]
        self.window = webview.create_window(
            "ZLCompta — Suite Comptable & Fiscale",
            html=SPLASH_HTML,
            width=1440, height=920, min_size=(1024, 680),
            text_select=True,
        )
        icon = app_dir() / "zlcompta.ico"
        try:
            webview.start(
                self._boot,
                private_mode=False,  # conserve localStorage / préférences entre deux lancements
                storage_path=str(self.ddir / "webview"),
                menu=menu,
                icon=str(icon) if icon.is_file() else None,
            )
        except Exception as exc:
            log(f"WebView2 a échoué ({exc!r}) : ouverture dans le navigateur")
            if self.backend.proc is None:
                return self.run_in_browser()
        finally:
            self.backend.stop()

    def run_in_browser(self) -> None:
        """Repli si Edge WebView2 est absent : l'interface s'ouvre dans le navigateur."""
        try:
            if self.backend.proc is None:
                self.backend.start()
            if not self.backend.wait_healthy():
                message_box("Le moteur ZLCompta n'a pas pu démarrer.\nJournaux : "
                            f"{self.ddir / 'logs'}", flags=MB_OK | MB_ICONERROR)
                return
            webbrowser.open(self.backend.opening_url())
            message_box(
                "ZLCompta est ouvert dans votre navigateur.\n\n"
                "Gardez cette fenêtre ouverte pendant votre travail ; cliquez sur OK pour quitter ZLCompta.",
            )
        finally:
            self.backend.stop()


def main() -> None:
    if not acquire_single_instance():
        message_box("ZLCompta est déjà ouvert.")
        return
    log(f"Lancement ZLCompta {app_version()}")
    Launcher().run()


if __name__ == "__main__":
    main()
