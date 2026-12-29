"""Génère la référence des outils MCP à partir d'un module de backend/app/mcp_server/ (tools.py, tools_entreprise.py).

Lecture statique (module ast) : aucun import du backend, donc aucune dépendance requise.
Usage : python3 -I scripts/gen_mcp.py <tools.py> <security.py>  → JSON sur la sortie standard.
"""
import ast
import json
import sys


def const_str(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def scopes_from_security(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    names, labels = {}, {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            t = n.targets[0].id
            if t.startswith("SCOPE_") and const_str(n.value):
                names[t] = n.value.value
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == "SCOPES":
            for k, v in zip(n.value.keys, n.value.values):
                key = names.get(k.id) if isinstance(k, ast.Name) else const_str(k)
                if key and const_str(v):
                    labels[key] = v.value
    return names, labels


def type_name(annotation):
    """Les listes de choix calculées par le code (natures d'achat…) ne se lisent pas dans la source."""
    text = ast.unparse(annotation)
    return "choix proposé par l'outil" if "achats." in text else text


def params(fn):
    a = fn.args
    defaults = [None] * (len(a.args) - len(a.defaults)) + list(a.defaults)
    out = []
    for arg, d in zip(a.args, defaults):
        out.append({
            "nom": arg.arg,
            "type": type_name(arg.annotation) if arg.annotation else "",
            "obligatoire": d is None,
            "defaut": None if d is None else ast.unparse(d),
        })
    return out


def main(tools_path, security_path):
    scope_names, scope_labels = scopes_from_security(security_path)
    tree = ast.parse(open(tools_path, encoding="utf-8").read())
    tools = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        deco = next((d for d in node.decorator_list if isinstance(d, ast.Call)
                     and isinstance(d.func, ast.Attribute) and d.func.attr == "tool"), None)
        if deco is None:
            continue
        kw = {k.arg: k.value for k in deco.keywords}
        title = const_str(kw.get("title")) or node.name
        annotations = ast.unparse(kw["annotations"]) if "annotations" in kw else ""
        scope = ""
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in ("_run", "_call", "_read") and len(sub.args) > 1:
                s = ast.Name("SCOPE_LECTURE") if sub.func.id == "_read" else sub.args[1]
                scope = scope_names.get(s.id, s.id) if isinstance(s, ast.Name) else (const_str(s) or "")
        doc = " ".join((ast.get_docstring(node) or "").split())
        tools.append({"nom": node.name, "titre": title, "perimetre": scope,
                      "annotations": annotations, "description": doc, "parametres": params(node)})
    print(json.dumps({"outils": tools, "perimetres": scope_labels}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
