"""
Évalue un modèle Ollama sur les exemples mis de côté (sortie/eval.jsonl), dans les conditions de ZLCompta.

Chaque exemple est rejoué jusqu'au premier tour de l'assistant qui suit la dernière question de
l'utilisateur ; on compare alors :
- le choix d'outil (bon outil, ou aucun outil pour un refus / une question / un échange simple) ;
- les arguments (écriture : mêmes comptes, mêmes montants, équilibre ; OD : type, compte, montant ;
  navigation : page ; lecture : préfixe / compte) ;
- la réponse finale après les résultats d'outils (montants repris, sources citées) ;
- les tâches JSON sans outils (affinage OCR, format v4) : JSON valide et champs identiques.

Usage :
    python3 entrainement-ia/evaluer.py --modele zlcompta-saisie-v5 [--limite 80] [--url http://127.0.0.1:11434]
"""
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

ICI = Path(__file__).resolve().parent
SORTIE = ICI / "sortie"


def chat(url: str, model: str, messages: list, tools: list | None, timeout: float = 300.0) -> dict:
    payload = {"model": model, "messages": messages, "stream": False, "think": False, "keep_alive": "15m", "options": {"temperature": 0.0}}
    if tools:
        payload["tools"] = tools
    req = urllib.request.Request(f"{url}/api/chat", json.dumps(payload).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r).get("message") or {}


def to_ollama(messages: list) -> list:
    """Messages du jeu de données -> format /api/chat d'Ollama (arguments en objet)."""
    out = []
    for m in messages:
        mm = {"role": m["role"], "content": m.get("content") or ""}
        if m.get("tool_calls"):
            mm["tool_calls"] = [{"function": {"name": tc["function"]["name"], "arguments": tc["function"]["arguments"]}} for tc in m["tool_calls"]]
        out.append(mm)
    return out


def amounts(text: str) -> set:
    vals = set()
    for m in re.findall(r"-?\d{1,3}(?:[  ]\d{3})*,\d{2}", text or ""):
        vals.add(round(float(m.replace(" ", "").replace(" ", "").replace(",", ".")), 2))
    return vals


def lines_key(lines: list) -> list:
    return sorted((str(l.get("account_num")), round(float(l.get("debit") or 0), 2), round(float(l.get("credit") or 0), 2)) for l in (lines or []))


def compare_args(name: str, exp: dict, got: dict) -> tuple[bool, str]:
    if name == "create_journal_entry":
        gl = got.get("lines") or []
        try:
            td = round(sum(float(l.get("debit") or 0) for l in gl), 2)
            tc = round(sum(float(l.get("credit") or 0) for l in gl), 2)
        except Exception:
            return False, "lignes illisibles"
        if abs(td - tc) > 0.01:
            return False, f"déséquilibrée ({td} ≠ {tc})"
        if lines_key(gl) != lines_key(exp.get("lines")):
            acc_ok = sorted(str(l.get("account_num")) for l in gl) == sorted(str(l["account_num"]) for l in exp["lines"])
            return False, "comptes justes, montants faux" if acc_ok else "comptes différents"
        if str(got.get("journal_code", "")).upper() != exp.get("journal_code"):
            return False, "mauvais journal"
        if got.get("ecriture_date") != exp.get("ecriture_date"):
            return False, "mauvaise date"
        return True, ""
    if name == "post_revision_od":
        if exp.get("debut_periode"):  # période : c'est ZLCompta qui calcule, on compare les données de la pièce
            ok = (str(got.get("od_type", "")).upper() == exp["od_type"] and str(got.get("account_num")) == exp["account_num"]
                  and abs(float(got.get("montant_total") or got.get("amount_ht") or 0) - float(exp["montant_total"])) < 0.01
                  and got.get("debut_periode") == exp["debut_periode"]
                  and (got.get("duree_mois") == exp.get("duree_mois") if exp.get("duree_mois") else got.get("fin_periode") == exp.get("fin_periode")))
            return ok, "" if ok else "période ou montant total différent"
        ok = str(got.get("od_type", "")).upper() == exp["od_type"] and str(got.get("account_num")) == exp["account_num"] and abs(float(got.get("amount_ht") or 0) - exp["amount_ht"]) < 0.01
        return ok, "" if ok else "type, compte ou montant différent"
    if name == "generer_document":
        ok = got.get("document") == exp.get("document") and str(got.get("format") or "pdf").lower() == exp.get("format")
        return ok, "" if ok else "document ou format différent"
    if name == "navigate_to_module":
        return got.get("page") == exp.get("page"), "mauvaise page"
    if name == "create_bank_rule":
        ok = str(got.get("keyword", "")).upper() == exp["keyword"].upper() and str(got.get("target_account")) == exp["target_account"]
        return ok, "" if ok else "mot-clé ou compte différent"
    if name in ("get_trial_balance", "get_account_ledger"):
        k = "prefix" if name == "get_trial_balance" else "account_num"
        ok = str(got.get(k) or "") == str(exp.get(k) or "")
        return ok, "" if ok else f"{k} différent"
    if name in ("rechercher_veille", "recherche_web"):
        return bool(str(got.get("query") or "").strip()), "requête vide"
    if name == "lire_page_web":
        return got.get("url") == exp.get("url"), "URL différente"
    return True, ""


def json_score(exp_txt: str, got_txt: str) -> tuple[bool, bool]:
    try:
        exp = json.loads(exp_txt)
    except Exception:
        return False, False
    m = re.search(r"\{.*\}", got_txt or "", re.DOTALL)
    if not m:
        return False, False
    try:
        got = json.loads(m.group(0))
    except Exception:
        return False, False
    return True, got == exp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modele", default="zlcompta-saisie-v5")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--limite", type=int, default=0, help="nombre max d'exemples (0 = tous)")
    ap.add_argument("--fichier", default=str(SORTIE / "eval.jsonl"))
    a = ap.parse_args()
    tools = json.loads((SORTIE / "outils.json").read_text(encoding="utf-8"))
    rows = [json.loads(l) for l in open(a.fichier, encoding="utf-8")]
    if a.limite:
        rows = rows[: a.limite]

    stats = defaultdict(lambda: defaultdict(int))
    echecs = []
    t0 = time.time()
    for i, s in enumerate(rows, 1):
        msgs = s["messages"]
        kind = s["kind"].split("_")[0]
        last_user = max(j for j, m in enumerate(msgs) if m["role"] == "user")
        target = msgs[last_user + 1]
        prefix = to_ollama(msgs[: last_user + 1])
        try:
            got = chat(a.url, a.modele, prefix, tools if s["tools"] else None)
        except Exception as exc:
            stats[kind]["erreur_appel"] += 1
            echecs.append({"kind": s["kind"], "raison": f"appel : {exc}"})
            continue
        st = stats[kind]
        st["n"] += 1
        got_calls = got.get("tool_calls") or []
        if not s["tools"]:  # tâches JSON
            valid, exact = json_score(target["content"], got.get("content", ""))
            st["json_valide"] += valid
            st["json_exact"] += exact
            if not exact:
                echecs.append({"kind": s["kind"], "raison": "JSON invalide" if not valid else "JSON différent"})
            continue
        if target.get("tool_calls"):
            exp_fn = target["tool_calls"][0]["function"]
            if not got_calls:
                st["outil_manquant"] += 1
                echecs.append({"kind": s["kind"], "raison": f"aucun outil appelé (attendu {exp_fn['name']})", "reponse": (got.get("content") or "")[:200]})
                continue
            g_fn = got_calls[0].get("function") or {}
            if g_fn.get("name") != exp_fn["name"]:
                st["mauvais_outil"] += 1
                echecs.append({"kind": s["kind"], "raison": f"outil {g_fn.get('name')} au lieu de {exp_fn['name']}"})
                continue
            st["bon_outil"] += 1
            g_args = g_fn.get("arguments") or {}
            if isinstance(g_args, str):
                try:
                    g_args = json.loads(g_args)
                except Exception:
                    g_args = {}
            ok, why = compare_args(exp_fn["name"], exp_fn["arguments"], g_args)
            st["arguments_exacts"] += ok
            if not ok:
                echecs.append({"kind": s["kind"], "raison": f"{exp_fn['name']} : {why}"})
            # réponse finale : rejoue jusqu'au dernier résultat d'outil de l'exemple
            last_tool = max((j for j, m in enumerate(msgs) if m["role"] == "tool"), default=None)
            if last_tool is not None and msgs[-1]["role"] == "assistant":
                try:
                    fin = chat(a.url, a.modele, to_ollama(msgs[: last_tool + 1]), tools)
                except Exception:
                    continue
                exp_amounts, got_txt = amounts(msgs[-1]["content"]), fin.get("content") or ""
                st["reponses_finales"] += 1
                if exp_amounts:
                    st["montants_attendus"] += len(exp_amounts)
                    st["montants_retrouves"] += len(exp_amounts & amounts(got_txt))
                    st["montants_inventes"] += len(amounts(got_txt) - exp_amounts - amounts(msgs[last_tool]["content"].replace(".", ",")))
                urls = set(re.findall(r"\]\((https?://[^)]+)\)", msgs[-1]["content"]))
                if urls:
                    st["sources_attendues"] += 1
                    st["sources_citees"] += bool(urls & set(re.findall(r"https?://[^\s)\]]+", got_txt)))
        else:
            if got_calls:
                st["outil_superflu"] += 1
                echecs.append({"kind": s["kind"], "raison": f"outil {got_calls[0].get('function', {}).get('name')} appelé alors qu'il fallait répondre directement"})
            else:
                st["sans_outil_ok"] += 1
        if i % 10 == 0:
            print(f"{i}/{len(rows)} exemples ({time.time() - t0:.0f} s)")

    rapport = {"modele": a.modele, "exemples": len(rows), "duree_s": round(time.time() - t0), "par_type": {k: dict(v) for k, v in stats.items()}, "echecs": echecs[:200]}
    tot = defaultdict(int)
    for v in stats.values():
        for k, n in v.items():
            tot[k] += n
    def pct(a_, b_):
        return f"{100 * a_ / b_:.1f} %" if b_ else "—"
    attendus_outil = tot["bon_outil"] + tot["mauvais_outil"] + tot["outil_manquant"]
    resume = {
        "bon outil": pct(tot["bon_outil"], attendus_outil),
        "arguments exacts (sur bon outil)": pct(tot["arguments_exacts"], tot["bon_outil"]),
        "pas d'outil quand il ne faut pas": pct(tot["sans_outil_ok"], tot["sans_outil_ok"] + tot["outil_superflu"]),
        "montants repris dans la réponse": pct(tot["montants_retrouves"], tot["montants_attendus"]),
        "sources citées (veille)": pct(tot["sources_citees"], tot["sources_attendues"]),
        "JSON exact (OCR / v4)": pct(tot["json_exact"], tot["json_valide"] + (tot["n"] and 0) + sum(v["n"] for k, v in stats.items() if k in ("ocr", "v4"))),
    }
    rapport["resume"] = resume
    out = SORTIE / f"rapport_eval_{a.modele.replace(':', '_').replace('/', '_')}.json"
    out.write_text(json.dumps(rapport, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(resume, ensure_ascii=False, indent=1))
    print(f"Rapport détaillé : {out}")


if __name__ == "__main__":
    main()
