"""Ce que l'interface seule ne montre pas : OCR, sauvegarde, connecteur IA, mode serveur. Sur le moteur empaqueté ou non."""
import glob, json, os, subprocess, sys, tempfile, time, httpx
sys.stdout.reconfigure(encoding="utf-8")
exe, port = sys.argv[1], int(sys.argv[2]); pk = "zlcompta-backend" in os.path.basename(exe); base = [exe] + ([] if pk else ["server_entry.py"])
ko = 0
def say(ok, t):
    global ko; ko |= (not ok); print("  ✓" if ok else "  ✗", t, flush=True)
d = tempfile.mkdtemp(prefix="zlmot_"); env = {**os.environ, "ZLCOMPTA_PORT": str(port), "ZLCOMPTA_DATA_DIR": d, "ZLCOMPTA_VEILLE_AUTO": "0", "ZLCOMPTA_DESKTOP_CONFIG_HOME": d}
def run(args, port_url, **k):
    lg = open(os.path.join(d, "sortie.log"), "ab"); p = subprocess.Popen(base + args, cwd="backend", env=env, stdout=lg, stderr=lg)
    for _ in range(240):
        try:
            if httpx.get(port_url + "/api/health", timeout=3, trust_env=False, **k).status_code == 200: return p
        except Exception: pass
        time.sleep(.25)
    print(open(lg.name, encoding="utf-8", errors="replace").read()[-1500:]); raise SystemExit("pas démarré")
B = f"http://127.0.0.1:{port}"; p = run([], B); c = httpx.Client(base_url=B, timeout=120, trust_env=False)
c.post("/api/system/seed-demo"); co = c.get("/api/companies").json()[0]; cid = co["id"]; fy = [f for f in co["fiscal_years"] if f["millesime"] == 2025][0]["id"]
st = c.get("/api/ai/ocr-status").json(); print("moteur de lecture :", st["active_scan_engine"], st["engines"])
up = []
for f in sorted(glob.glob("essais/pieces/*")):
    t = time.time(); mime = "image/png" if f.endswith("png") else "application/pdf"
    r = c.post(f"/api/companies/{cid}/v3/ged/upload", params={"fiscal_year_id": fy, "category": "ACHATS"}, files={"file": (os.path.basename(f), open(f, "rb").read(), mime)})
    j = r.json(); o = j.get("ocr") or j.get("ocr_summary") or j; o = json.loads(o) if isinstance(o, str) else o
    s = json.dumps(o, ensure_ascii=False); good = all(x in s for x in ("2208", "1840", "2025-03-03"))
    print("   ", os.path.basename(f), r.status_code, f"{time.time()-t:.1f}s", {k: v for k, v in o.items() if k in ("engine", "ocr_engine", "supplier_name", "invoice_number", "invoice_date", "total_ht", "total_ttc", "total_tva", "date", "ht", "ttc", "warnings", "confidence")})
    say(r.status_code == 200 and good, f"lecture de « {os.path.basename(f)} » : date, HT et TTC"); up.append(j.get("id"))
for i in up:
    r = c.get(f"/api/companies/{cid}/v3/ged/{i}/file"); a = c.get(f"/api/companies/{cid}/v3/ged/{i}/preview-info"); b = c.get(f"/api/companies/{cid}/v3/ged/{i}/preview-page/1")
    say(r.status_code == 200 and len(r.content) > 500 and a.status_code == 200, f"pièce {i} rouverte (aperçu : {a.text[:120]} ; page 1 : {b.status_code} {b.headers.get('content-type')})")
z = c.get("/api/system/backup/download"); say(z.status_code == 200 and z.content[:2] == b"PK", f"sauvegarde complète ({len(z.content)//1024} Ko)")
c.post("/api/system/reset"); say(len(c.get("/api/companies").json()) == 0, "remise à zéro")
r = c.post("/api/system/backup/restore", files={"file": ("s.zip", z.content, "application/zip")}); g = c.get(f"/api/companies/{cid}/v3/ged/{up[0]}/file")
say(r.status_code == 200 and len(c.get("/api/companies").json()) == 2 and g.status_code == 200, f"restauration, pièces comprises ({r.status_code} {r.text[:120]})")
r = c.get("/api/mcp/desktop-clients"); print("    clients IA détectés :", r.text[:300])
t = subprocess.run(base + ["mcp", "token", "create", "--name", "essai é"], cwd="backend", env=env, capture_output=True); o = (t.stdout + t.stderr).decode("utf-8", "replace")
import re; m = re.search(r"zlc_pat_\S+", o); say(bool(m), "clé du connecteur IA" + ("" if m else " : " + o[-300:]))
if m:
    q = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "essai", "version": "1"}}}, {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    s = subprocess.Popen(base + ["mcp", "stdio"], cwd="backend", env={**env, "ZLCOMPTA_MCP_TOKEN": m.group(0)}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for x in q: s.stdin.write((json.dumps(x) + "\n").encode()); s.stdin.flush(); 
    out = []
    import threading; th = threading.Thread(target=lambda: [out.append(l) for l in s.stdout], daemon=True); th.start()
    for _ in range(80):
        if any(b'"id":2' in l.replace(b" ", b"") for l in out): break
        time.sleep(.25)
    n = [len(json.loads(l)["result"]["tools"]) for l in out if l.strip().startswith(b"{") and json.loads(l).get("id") == 2]
    say(bool(n) and n[0] > 5, f"connecteur IA (stdio) : {n} outils" + ("" if n else " " + s.stderr.peek()[:400].decode("utf-8", "replace") if s.poll() is not None else "")); s.kill()
p.terminate(); p.wait(); env["ZLCOMPTA_PORT"] = str(port + 1); d2 = tempfile.mkdtemp(prefix="zlsrv_"); env["ZLCOMPTA_DATA_DIR"] = d2
S = f"https://127.0.0.1:{port+1}"
try:
    p = run(["server", "--host", "127.0.0.1"], S, verify=False); say(True, "mode serveur du cabinet en HTTPS"); r = httpx.get(S + "/api/companies", verify=False, trust_env=False); say(r.status_code == 401, "mode serveur : refus sans compte")
    p.terminate(); p.wait()
except SystemExit: say(False, "mode serveur du cabinet")
sys.exit(ko)
