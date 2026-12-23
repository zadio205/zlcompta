"""
Moteur Dynamique de Génération de Liasse Fiscale piloté par les packs JSON de millésimes (`tables_schema` + `validation_rules`).

Principes :
- Zéro règle comptable/fiscale codée en dur pour les tableaux déclarés dans `millesime["tables_schema"]`
  (2033-A-SD à 2033-G-SD pour le Réel Simplifié ; 2050-SD à 2059-E-SD pour le Réel Normal).
- Évaluateur d'expressions 100 % basé sur `ast.parse(..., mode="eval")` avec liste blanche stricte
  (aucun appel à `eval()` / `exec()`), supportant les références intra-tableau (`010 - 012`) et
  inter-tableaux (`2033-B-SD:310`, `2051-SD:EE`, `2053-SD:HN`).
- Exécution systématique des contrôles de cohérence bloquants (`validation_rules`) avant export PDF strict ou EDI-TDFC.
"""
import ast
import operator
import re
from typing import Any, Dict, List, Optional, Set, Tuple, Union
from fastapi import HTTPException
from ..cerfa_editions import form_edition
from ..millesime_schemas import schema_for_edition


class FormulaSecurityError(ValueError):
    """Levée lorsqu'une formule tente d'utiliser un nœud AST ou identifiant interdit."""


class FormulaEvaluationError(ValueError):
    """Levée lorsqu'une formule ne peut pas être évaluée (cycle, division par zéro, erreur de syntaxe)."""


class UnresolvedZoneError(Exception):
    """Signal interne indiquant qu'une zone référencée n'est pas encore évaluée (résolution topologique)."""


_BINARY_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}

_COMPARE_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}

_ALLOWED_FUNCS = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
}

_CROSS_REF_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z0-9][A-Za-z0-9_-]*:[A-Za-z0-9_]+)(?![A-Za-z0-9_])")

# `\w` couvre aussi le « Ø » des codes officiels (ØG, ØL) ; un nombre décimal n'est pas un code
_ZONE_WORD_RE = re.compile(r"(?<![\w.])\w+(?![\w.])")


def _eur(v: float) -> str:
    return f"{v:,.0f} €".replace(",", " ")


def _substitute_zone_tokens(
    expression: str,
    form_code: str,
    values_by_form: Dict[str, Dict[str, float]],
    known_zones_by_form: Dict[str, Set[str]],
) -> Tuple[str, Dict[str, float]]:
    """
    Remplace les codes zones DGFiP (ex: `010`, `1A`, `2033-B-SD:310`, `2051-SD:EE`) par des identifiants
    Python valides (`__Z_0__`, `__Z_1__`, ...) afin que `ast.parse` puisse analyser l'expression sans jamais
    confondre `010` avec un littéral octal ni casser sur les tirets/deux-points.
    """
    env: Dict[str, float] = {}
    counter = 0

    def _bind(val: float) -> str:
        nonlocal counter
        sym = f"__Z_{counter}__"
        counter += 1
        env[sym] = float(val)
        return sym

    # 1. Références inter-tableaux `FORM:ZONE` (prioritaires)
    def _replace_cross(match: re.Match) -> str:
        token = match.group(1)
        target_form, target_zone = token.split(":", 1)
        form_vals = values_by_form.get(target_form)
        if form_vals is None or target_zone not in form_vals:
            if target_zone in known_zones_by_form.get(target_form, set()):
                raise UnresolvedZoneError(token)
            raise FormulaEvaluationError(f"Zone inter-formulaire inconnue : {token}")
        return _bind(form_vals[target_zone])

    expr = _CROSS_REF_RE.sub(_replace_cross, expression)

    # 2. Références locales au formulaire courant : un mot entier de l'expression qui est un code de case
    local_zones = known_zones_by_form.get(form_code, set())
    local_vals = values_by_form.get(form_code, {})

    def _replace_local(match: re.Match) -> str:
        zone = match.group(0)
        if zone not in local_zones or zone in _ALLOWED_FUNCS:
            return zone
        if zone not in local_vals:
            raise UnresolvedZoneError(f"{form_code}:{zone}")
        return _bind(local_vals[zone])

    expr = _ZONE_WORD_RE.sub(_replace_local, expr)

    return expr, env


def _eval_ast_node(node: ast.AST, env: Dict[str, float]) -> Union[float, bool]:
    """Évalue récursivement un nœud AST en n'autorisant qu'un sous-ensemble strictement sûr."""
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, env)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return node.value
        if isinstance(node.value, (int, float)):
            return float(node.value)
        raise FormulaSecurityError(f"Type de constante interdit dans une formule : {type(node.value).__name__}")

    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise FormulaSecurityError(f"Identifiant non autorisé ou zone inconnue : '{node.id}'")

    if isinstance(node, ast.UnaryOp):
        op_fn = _UNARY_OPS.get(type(node.op))
        if op_fn is None:
            raise FormulaSecurityError(f"Opérateur unaire interdit : {type(node.op).__name__}")
        val = _eval_ast_node(node.operand, env)
        return op_fn(val)

    if isinstance(node, ast.BinOp):
        op_fn = _BINARY_OPS.get(type(node.op))
        if op_fn is None:
            raise FormulaSecurityError(f"Opérateur binaire interdit : {type(node.op).__name__}")
        left = float(_eval_ast_node(node.left, env))
        right = float(_eval_ast_node(node.right, env))
        if isinstance(node.op, ast.Div):
            if abs(right) < 1e-12:
                raise FormulaEvaluationError("Division par zéro dans une formule fiscale.")
        return op_fn(left, right)

    if isinstance(node, ast.Compare):
        left = _eval_ast_node(node.left, env)
        for op, comparator in zip(node.ops, node.comparators):
            op_fn = _COMPARE_OPS.get(type(op))
            if op_fn is None:
                raise FormulaSecurityError(f"Opérateur de comparaison interdit : {type(op).__name__}")
            right = _eval_ast_node(comparator, env)
            if not op_fn(left, right):
                return False
            left = right
        return True

    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(bool(_eval_ast_node(v, env)) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(bool(_eval_ast_node(v, env)) for v in node.values)
        raise FormulaSecurityError(f"Opérateur booléen interdit : {type(node.op).__name__}")

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
            func_name = node.func.id if isinstance(node.func, ast.Name) else type(node.func).__name__
            raise FormulaSecurityError(f"Appel de fonction interdit : '{func_name}'")
        if node.keywords:
            raise FormulaSecurityError("Les arguments nommés ne sont pas autorisés dans les formules.")
        args = [float(_eval_ast_node(a, env)) for a in node.args]
        if not args:
            raise FormulaEvaluationError(f"Appel vide à la fonction '{node.func.id}'.")
        fn = _ALLOWED_FUNCS[node.func.id]
        if node.func.id == "round":
            if len(args) == 1:
                return float(round(args[0]))
            if len(args) == 2:
                return float(round(args[0], int(args[1])))
            raise FormulaEvaluationError("round() attend 1 ou 2 arguments.")
        return float(fn(*args))

    raise FormulaSecurityError(f"Construction syntaxique interdite : {type(node).__name__}")


def safe_eval_expression(
    expression: str,
    form_code: str,
    values_by_form: Dict[str, Dict[str, float]],
    known_zones_by_form: Dict[str, Set[str]],
) -> Union[float, bool]:
    """
    Évalue de manière sécurisée une formule ou règle de contrôle DGFiP sans jamais utiliser `eval()`.
    """
    if not isinstance(expression, str) or not expression.strip():
        raise FormulaEvaluationError("Formule vide.")

    transformed, env = _substitute_zone_tokens(expression.strip(), form_code, values_by_form, known_zones_by_form)
    try:
        tree = ast.parse(transformed, mode="eval")
    except SyntaxError as exc:
        raise FormulaSecurityError(f"Syntaxe invalide dans l'expression '{expression}' : {exc.msg}") from exc

    res = _eval_ast_node(tree, env)
    if isinstance(res, bool):
        return res
    return round(float(res), 2)


def _rule_amount(row: dict, side: str, measure: Optional[str]) -> float:
    """
    Montant d'un compte dans le sens demandé : solde, ouverture (`OPENING`), augmentation (`INCREASE`) ou diminution
    (`DECREASE`). L'ouverture est ce que le journal d'à-nouveaux a passé ; sans elle, tout le solde est un mouvement.
    """
    debit, credit = float(row.get("debit", 0.0)), float(row.get("credit", 0.0))
    if measure:
        open_debit, open_credit = float(row.get("opening_debit", 0.0)), float(row.get("opening_credit", 0.0))
        if measure == "OPENING":
            debit, credit = open_debit, open_credit
        elif measure in ("INCREASE", "DECREASE"):
            debit, credit = debit - open_debit, credit - open_credit
            if (measure == "INCREASE") == (side == "CREDIT"):
                debit = 0.0
            else:
                credit = 0.0
            return round(credit + debit, 2)
    return round((credit - debit) if side == "CREDIT" else (debit - credit), 2)


def compute_pcg_rules(
    balance: List[dict],
    pcg_rules: List[dict],
    anc_2022_06_active: bool = True,
) -> float:
    """
    Agrège les comptes de la balance selon les règles déclaratives `pcg_rules` du pack JSON millésime.
    Chaque règle applique éventuellement `clamp_positive` sur le solde net du groupe de préfixes
    (garantissant le partitionnement exact Actif/Passif des comptes mixtes 40/41/42/43/44/51).
    """
    if not pcg_rules or not balance:
        return 0.0

    grand_total = 0.0
    for rule in pcg_rules:
        prefixes = [str(p) for p in rule.get("prefixes", [])]
        excludes = [str(p) for p in rule.get("exclude_prefixes", [])]
        side = str(rule.get("side", "DEBIT")).upper()
        clamp_pos = bool(rule.get("clamp_positive", False))
        per_account = clamp_pos and bool(rule.get("per_account", False))
        measure = rule.get("measure")
        sign_mult = float(rule.get("multiplier", 1.0))

        rule_sum = 0.0
        for row in balance:
            acc = str(row.get("account_num", ""))
            if not acc:
                continue
            # Garde PCG 2025 (ANC 2022-06) : les comptes 79x sont supprimés si le référentiel est actif
            if anc_2022_06_active and acc.startswith("79"):
                continue
            if not any(acc.startswith(p) for p in prefixes):
                continue
            if excludes and any(acc.startswith(ex) for ex in excludes):
                continue
            delta = _rule_amount(row, side, measure)
            rule_sum += max(0.0, delta) if per_account else delta

        if clamp_pos:
            rule_sum = max(0.0, rule_sum)
        grand_total += rule_sum * sign_mult

    return round(grand_total, 2)


def compute_pcg_rules_breakdown(
    balance: List[dict],
    pcg_rules: List[dict],
    anc_2022_06_active: bool = True,
) -> dict:
    """
    Calcule la ventilation détaillée compte par compte des `pcg_rules` d'une case de liasse fiscale.
    Retourne le détail de chaque compte PCG contributeur (débit, crédit, solde, contribution nette)
    ainsi que le résumé des règles appliquées.
    """
    if not pcg_rules:
        return {"total": 0.0, "rules": [], "accounts": []}

    grand_total = 0.0
    rules_summary: List[dict] = []
    accounts_out: List[dict] = []

    for rule in pcg_rules:
        prefixes = [str(p) for p in rule.get("prefixes", [])]
        excludes = [str(p) for p in rule.get("exclude_prefixes", [])]
        side = str(rule.get("side", "DEBIT")).upper()
        clamp_pos = bool(rule.get("clamp_positive", False))
        per_account = clamp_pos and bool(rule.get("per_account", False))
        measure = rule.get("measure")
        sign_mult = float(rule.get("multiplier", 1.0))

        matched_rows: List[dict] = []
        raw_sum = 0.0
        for row in balance or []:
            acc = str(row.get("account_num", ""))
            if not acc:
                continue
            if anc_2022_06_active and acc.startswith("79"):
                continue
            matched_pref = [p for p in prefixes if acc.startswith(p)]
            if not matched_pref:
                continue
            if excludes and any(acc.startswith(ex) for ex in excludes):
                continue
            debit = round(float(row.get("debit", 0.0)), 2)
            credit = round(float(row.get("credit", 0.0)), 2)
            delta = _rule_amount(row, side, measure)
            raw_sum += max(0.0, delta) if per_account else delta
            matched_rows.append({
                "account_num": acc,
                "account_label": str(row.get("account_label") or row.get("label") or acc),
                "debit": debit,
                "credit": credit,
                "solde_net": round(debit - credit, 2),
                "raw_contribution": round(delta * sign_mult, 2),
                "side": side,
                "prefixes": prefixes,
                "multiplier": sign_mult,
            })

        clamped_to_zero = bool(clamp_pos and raw_sum < 0.0)
        eff_sum = max(0.0, raw_sum) if clamp_pos else raw_sum
        eff_total = round(eff_sum * sign_mult, 2)
        grand_total += eff_total

        for item in matched_rows:
            left_out = clamped_to_zero or (per_account and item["raw_contribution"] * sign_mult < 0)
            item["contribution"] = 0.0 if left_out else item["raw_contribution"]
            item["clamped_out"] = left_out
            accounts_out.append(item)

        rules_summary.append({
            "prefixes": prefixes,
            "exclude_prefixes": excludes,
            "side": side,
            "clamp_positive": clamp_pos,
            "per_account": per_account,
            "measure": measure,
            "multiplier": sign_mult,
            "raw_sum": round(raw_sum, 2),
            "effective_sum": eff_total,
            "clamped_to_zero": clamped_to_zero,
        })

    accounts_out.sort(key=lambda r: (r["account_num"], r["side"]))
    return {
        "total": round(grand_total, 2),
        "rules": rules_summary,
        "accounts": accounts_out,
    }


def extract_formula_references(
    expression: str,
    form_code: str,
    known_zones_by_form: Dict[str, Set[str]],
) -> List[Tuple[str, str]]:
    """Extrait la liste ordonnée et dédupliquée des couples `(form_code, zone_code)` référencés dans une formule."""
    if not expression or not expression.strip():
        return []
    refs: List[Tuple[str, str]] = []
    seen: Set[Tuple[str, str]] = set()

    def _add(fc: str, zc: str) -> None:
        key = (fc, zc)
        if key not in seen:
            seen.add(key)
            refs.append(key)

    expr = expression.strip()
    for match in _CROSS_REF_RE.finditer(expr):
        token = match.group(1)
        tf, tz = token.split(":", 1)
        if tz in known_zones_by_form.get(tf, set()):
            _add(tf, tz)

    local_zones = known_zones_by_form.get(form_code, set())
    for match in _ZONE_WORD_RE.finditer(_CROSS_REF_RE.sub(" ", expr)):
        if match.group(0) in local_zones and match.group(0) not in _ALLOWED_FUNCS:
            _add(form_code, match.group(0))

    return refs


def get_zone_breakdown(
    millesime_cfg: dict,
    balance_n: List[dict],
    form_code: str,
    zone_code: str,
    adjustments: Optional[Dict[str, Any]] = None,
    company_ctx: Optional[Dict[str, Any]] = None,
    zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
) -> dict:
    """
    Fournit l'analyse complète (drill-down) d'une case de liasse fiscale :
    - Pour une case NUMERIC : liste des comptes PCG contributeurs, règles de préfixes et sens Débit/Crédit.
    - Pour une case COMPUTED : formule officielle et détail de chaque case source référencée.
    - Compare systématiquement `base_value` (comptable) et `effective_value` (après surcharge éventuelle).
    """
    tables_schema = schema_for_edition(millesime_cfg.get("tables_schema") or {}, form_edition(millesime_cfg))
    fschema = tables_schema.get(form_code)
    if not fschema:
        raise HTTPException(status_code=404, detail=f"Formulaire '{form_code}' introuvable dans le schéma du millésime.")

    target_field = None
    for fld in fschema.get("fields", []):
        if str(fld["zone_code"]) == str(zone_code):
            target_field = fld
            break
    if not target_field:
        raise HTTPException(status_code=404, detail=f"Case '{zone_code}' introuvable dans le formulaire '{form_code}'.")

    anc_active = bool(millesime_cfg.get("anc_2022_06_active", True))
    adj = adjustments or {}
    c_ctx = company_ctx or {}

    base_eval = evaluate_liasse_from_millesime(
        millesime_cfg=millesime_cfg,
        balance_n=balance_n,
        adjustments=adj,
        company_ctx=c_ctx,
    )
    eff_eval = (
        evaluate_liasse_from_millesime(
            millesime_cfg=millesime_cfg,
            balance_n=balance_n,
            adjustments=adj,
            company_ctx=c_ctx,
            zone_overrides=zone_overrides,
        )
        if zone_overrides
        else base_eval
    )

    ftype = str(target_field.get("type", "NUMERIC")).upper()
    zcode = str(target_field["zone_code"])
    if ftype == "TEXT":
        base_val: Union[float, str] = base_eval["forms"][form_code]["text_zones"].get(zcode, "")
        eff_val: Union[float, str] = eff_eval["forms"][form_code]["text_zones"].get(zcode, "")
    else:
        base_val = float(base_eval["values"].get(form_code, {}).get(zcode, 0.0))
        eff_val = float(eff_eval["values"].get(form_code, {}).get(zcode, 0.0))

    form_ov = (zone_overrides or {}).get(form_code, {})
    is_overridden = zcode in form_ov and form_ov[zcode] is not None and form_ov[zcode] != ""

    pcg_breakdown = {"total": 0.0, "rules": [], "accounts": []}
    source_zones: List[dict] = []

    if ftype == "NUMERIC" and target_field.get("pcg_rules"):
        pcg_breakdown = compute_pcg_rules_breakdown(balance_n, target_field.get("pcg_rules", []), anc_active)
    elif ftype == "COMPUTED" and target_field.get("formula"):
        known_zones = {
            fc: {str(f["zone_code"]) for f in fs.get("fields", []) if str(f.get("type", "NUMERIC")).upper() != "TEXT"}
            for fc, fs in tables_schema.items()
        }
        field_labels = {
            (fc, str(f["zone_code"])): str(f.get("label", f["zone_code"]))
            for fc, fs in tables_schema.items()
            for f in fs.get("fields", [])
        }
        refs = extract_formula_references(str(target_field["formula"]), form_code, known_zones)
        for rf, rz in refs:
            source_zones.append({
                "form_code": rf,
                "zone_code": rz,
                "label": field_labels.get((rf, rz), rz),
                "base_value": float(base_eval["values"].get(rf, {}).get(rz, 0.0)),
                "effective_value": float(eff_eval["values"].get(rf, {}).get(rz, 0.0)),
                "is_overridden": bool(
                    rz in (zone_overrides or {}).get(rf, {})
                    and (zone_overrides or {}).get(rf, {}).get(rz) not in (None, "")
                ),
            })

    return {
        "form_code": form_code,
        "zone_code": zcode,
        "column": target_field.get("column", "MONTANT"),
        "label": target_field.get("label", zcode),
        "type": ftype,
        "formula": target_field.get("formula"),
        "source": target_field.get("source"),
        "is_total": bool(target_field.get("is_total", False)),
        "anc_2022_06_active": anc_active,
        "base_value": base_val,
        "effective_value": eff_val,
        "is_overridden": is_overridden,
        "pcg_breakdown": pcg_breakdown,
        "source_zones": source_zones,
    }


def _resolve_named_source(
    source: str,
    adjustments: Dict[str, Any],
    company_ctx: Dict[str, Any],
    field_type: str,
) -> Union[float, str]:
    """Résout une source extracomptable nommée (`ADJ.*`, `COMPANY.*`)."""
    if not source or "." not in source:
        return "" if field_type == "TEXT" else 0.0
    ns, key = source.split(".", 1)
    if ns == "ADJ":
        val = adjustments.get(key, 0.0)
    elif ns == "COMPANY":
        val = company_ctx.get(key, "" if field_type == "TEXT" else 0.0)
    else:
        val = "" if field_type == "TEXT" else 0.0

    if field_type == "TEXT":
        return str(val or "")
    try:
        return round(float(val or 0.0), 2)
    except (TypeError, ValueError):
        return 0.0


def _evaluate_single_period(
    tables_schema: Dict[str, dict],
    balance: List[dict],
    anc_2022_06_active: bool,
    adjustments: Dict[str, Any],
    company_ctx: Dict[str, Any],
    zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Dict[str, float]], Dict[str, Dict[str, str]]]:
    """
    Évalue l'ensemble des formulaires du `tables_schema` sur une période (N ou N-1) en deux passes :
    1. Passe 1 : champs `NUMERIC` (via `pcg_rules` ou `source`) et champs `TEXT`, avec application éventuelle de `zone_overrides`.
    2. Passe 2 : résolution itérative topologique des champs `COMPUTED` (intra et inter-tableaux).
    """
    numeric_values: Dict[str, Dict[str, float]] = {}
    text_values: Dict[str, Dict[str, str]] = {}
    known_zones: Dict[str, Set[str]] = {}
    pending_computed: List[Tuple[str, dict]] = []
    overrides = zone_overrides or {}

    for form_code, fschema in tables_schema.items():
        numeric_values[form_code] = {}
        text_values[form_code] = {}
        known_zones[form_code] = set()
        form_ov = overrides.get(form_code, {})
        for field in fschema.get("fields", []):
            zcode = str(field["zone_code"])
            ftype = str(field.get("type", "NUMERIC")).upper()
            if ftype != "TEXT":
                known_zones[form_code].add(zcode)
            if ftype == "TEXT":
                if zcode in form_ov and form_ov[zcode] is not None:
                    text_values[form_code][zcode] = str(form_ov[zcode])
                else:
                    text_values[form_code][zcode] = str(
                        _resolve_named_source(field.get("source", ""), adjustments, company_ctx, "TEXT")
                    )
            elif ftype == "NUMERIC":
                if zcode in form_ov and form_ov[zcode] is not None and form_ov[zcode] != "":
                    try:
                        val = float(form_ov[zcode])
                    except (TypeError, ValueError):
                        val = 0.0
                elif field.get("source"):
                    val = float(_resolve_named_source(field["source"], adjustments, company_ctx, "NUMERIC"))
                else:
                    val = compute_pcg_rules(balance, field.get("pcg_rules", []), anc_2022_06_active)
                numeric_values[form_code][zcode] = round(val, 2)
            elif ftype == "COMPUTED":
                if zcode in form_ov and form_ov[zcode] is not None and form_ov[zcode] != "":
                    try:
                        numeric_values[form_code][zcode] = round(float(form_ov[zcode]), 2)
                        continue
                    except (TypeError, ValueError):
                        pass
                pending_computed.append((form_code, field))
            else:
                numeric_values[form_code][zcode] = 0.0

    # Passe 2 : résolution topologique des champs COMPUTED
    remaining = list(pending_computed)
    max_passes = len(remaining) + 3
    for _ in range(max_passes):
        if not remaining:
            break
        next_remaining: List[Tuple[str, dict]] = []
        progressed = False
        for form_code, field in remaining:
            zcode = str(field["zone_code"])
            formula = str(field.get("formula", "")).strip()
            if not formula:
                numeric_values[form_code][zcode] = 0.0
                progressed = True
                continue
            try:
                res = safe_eval_expression(formula, form_code, numeric_values, known_zones)
                numeric_values[form_code][zcode] = round(float(res), 2)
                progressed = True
            except UnresolvedZoneError:
                next_remaining.append((form_code, field))
        if not progressed and next_remaining:
            unresolved_list = [f"{fc}:{fld['zone_code']} ({fld.get('formula')})" for fc, fld in next_remaining]
            raise FormulaEvaluationError(
                f"Dépendance circulaire ou zone introuvable dans tables_schema : {', '.join(unresolved_list)}"
            )
        remaining = next_remaining

    return numeric_values, text_values


def _format_form_for_display(
    form_code: str,
    fschema: dict,
    vals_n: Dict[str, float],
    texts_n: Dict[str, str],
    vals_n1: Optional[Dict[str, float]],
    form_validations: List[dict],
) -> dict:
    """Construit la représentation prête pour l'UI, le PDF CERFA et l'EDI-TDFC."""
    layout = str(fschema.get("layout", "STANDARD")).upper()
    fields = fschema.get("fields", [])
    summary_zone = fschema.get("summary_zone")
    summary_prefix = fschema.get("summary_prefix", form_code)

    if summary_zone and summary_zone in vals_n:
        summary_value = f"{summary_prefix} {_eur(vals_n[summary_zone])}"
    elif summary_zone and summary_zone in texts_n:
        summary_value = texts_n[summary_zone] or "—"
    else:
        summary_value = "—"

    rows: List[dict] = []
    if layout == "BILAN_3_COLS":
        columns = ["Case", f"Poste ({form_code})", "Brut", "Amort./Prov.", "Net N", "Net N-1"]
        grouped: List[Tuple[str, Dict[str, dict]]] = []
        group_index: Dict[str, int] = {}
        for fld in fields:
            if fld.get("internal"):
                continue
            rk = str(fld.get("row_key") or fld["zone_code"])
            col = str(fld.get("column", "NET")).upper()
            if rk not in group_index:
                group_index[rk] = len(grouped)
                grouped.append((rk, {}))
            grouped[group_index[rk]][1][col] = fld

        for _rk, cols_map in grouped:
            brut_f = cols_map.get("BRUT")
            amort_f = cols_map.get("AMORT_PROV")
            net_f = cols_map.get("NET") or brut_f or amort_f
            if not net_f:
                continue

            net_z = str(net_f["zone_code"])
            # Code affiché : code officiel DGFiP (ex: AB..CO sur 2050-SD, 014..180 sur 2033-A-SD)
            if net_z.endswith("_NET") and brut_f:
                display_code = str(brut_f["zone_code"])
            else:
                display_code = net_z

            # Libellé : privilégier celui de la ligne BRUT (plus descriptif) ou NET
            display_label = str((brut_f or net_f)["label"])
            is_total = bool(net_f.get("is_total") or (brut_f and brut_f.get("is_total")))

            net_val = float(vals_n.get(net_z, 0.0))
            net_n1_val = float(vals_n1.get(net_z, 0.0)) if vals_n1 else 0.0

            if brut_f or amort_f:
                brut_str = _eur(float(vals_n.get(str(brut_f["zone_code"]), 0.0))) if brut_f else "—"
                amort_str = _eur(float(vals_n.get(str(amort_f["zone_code"]), 0.0))) if amort_f else "—"
            else:
                brut_str = "—"
                amort_str = "—"

            row_obj: dict = {
                "code": display_code,
                "label": display_label,
                "value": net_val,
                "cols": [brut_str, amort_str, _eur(net_val), _eur(net_n1_val)],
            }
            if is_total:
                row_obj["is_total"] = True
            rows.append(row_obj)

    elif layout == "STANDARD_N_N1":
        columns = ["Case", f"Libellé officiel DGFiP ({form_code})", "Exercice N", "Exercice N-1"]
        for fld in fields:
            if fld.get("internal"):
                continue
            zcode = str(fld["zone_code"])
            ftype = str(fld.get("type", "NUMERIC")).upper()
            if ftype == "TEXT":
                txt = texts_n.get(zcode, "")
                rows.append({"code": zcode, "label": fld["label"], "cols": [txt, "—"]})
            else:
                val_n = float(vals_n.get(zcode, 0.0))
                val_n1 = float(vals_n1.get(zcode, 0.0)) if vals_n1 else 0.0
                row_obj = {
                    "code": zcode,
                    "label": fld["label"],
                    "value": val_n,
                    "cols": [_eur(val_n), _eur(val_n1)],
                }
                if fld.get("is_total"):
                    row_obj["is_total"] = True
                rows.append(row_obj)
    else:
        columns = ["Case", f"Libellé officiel DGFiP ({form_code})", "Montant / Valeur"]
        for fld in fields:
            if fld.get("internal"):
                continue
            zcode = str(fld["zone_code"])
            ftype = str(fld.get("type", "NUMERIC")).upper()
            if ftype == "TEXT":
                txt = texts_n.get(zcode, "")
                rows.append({"code": zcode, "label": fld["label"], "cols": [txt]})
            else:
                val_n = float(vals_n.get(zcode, 0.0))
                is_pct = "(%)" in str(fld["label"])
                is_etp = "(ETP)" in str(fld["label"])
                is_count = "Nombre" in str(fld["label"])
                if is_pct:
                    formatted = f"{val_n:.1f} %"
                elif is_etp:
                    formatted = f"{val_n:.0f} ETP"
                elif is_count:
                    formatted = f"{int(round(val_n))}"
                else:
                    formatted = _eur(val_n)
                row_obj = {
                    "code": zcode,
                    "label": fld["label"],
                    "value": val_n,
                    "cols": [formatted],
                }
                if fld.get("is_total"):
                    row_obj["is_total"] = True
                rows.append(row_obj)

    # Zones officielles TDFC prêtes pour émission EDIFACT (hors alias internes BILAN_3_COLS *_NET/*_BRUT et champs internal=True)
    is_bilan_3_cols = layout == "BILAN_3_COLS"
    internal_zones = {str(f["zone_code"]) for f in fields if f.get("internal")}
    # Case que ZLCompta ne sait pas remplir : absente de l'envoi tant que personne ne l'a saisie, un zéro serait une déclaration
    manual_zones = {
        str(f["zone_code"]) for f in fields
        if str(f.get("type", "NUMERIC")).upper() == "NUMERIC" and not f.get("pcg_rules") and not f.get("source")
    }
    official_zones = {
        z: v
        for z, v in vals_n.items()
        if z not in internal_zones
        and not (z in manual_zones and not v)
        and not (is_bilan_3_cols and (z.endswith("_NET") or z.endswith("_BRUT")))
    }

    blocking_errors = [vr for vr in form_validations if vr["blocking"] and not vr["ok"]]

    return {
        "summary_value": summary_value,
        "columns": columns,
        "rows": rows,
        "zones": official_zones,
        "all_values": dict(vals_n),
        "text_zones": dict(texts_n),
        "validation_results": form_validations,
        "blocking_errors": blocking_errors,
    }


def evaluate_liasse_from_millesime(
    millesime_cfg: dict,
    balance_n: List[dict],
    balance_n1: Optional[List[dict]] = None,
    adjustments: Optional[Dict[str, Any]] = None,
    company_ctx: Optional[Dict[str, Any]] = None,
    zone_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
) -> dict:
    """
    Point d'entrée principal du moteur dynamique :
    - Lit `millesime_cfg["tables_schema"]` et `millesime_cfg["anc_2022_06_active"]`.
    - Calcule toutes les zones (N et N-1) à partir des balances comptables, retraitements et éventuelles surcharges manuelles.
    - Évalue toutes les `validation_rules` déclarées par formulaire.
    - Retourne les formulaires formatés, les valeurs brutes et la liste des contrôles/erreurs bloquantes.
    """
    tables_schema = schema_for_edition(millesime_cfg.get("tables_schema") or {}, form_edition(millesime_cfg))
    anc_active = bool(millesime_cfg.get("anc_2022_06_active", True))
    default_adj = {"plafond_taux_reduit": 42500.0}  # sans dossier connu, l'entreprise a droit au taux réduit
    adj = {**default_adj, **(adjustments or {})}
    c_ctx = company_ctx or {}

    vals_n, texts_n = _evaluate_single_period(
        tables_schema, balance_n, anc_active, adj, c_ctx, zone_overrides=zone_overrides
    )
    vals_n1: Optional[Dict[str, Dict[str, float]]] = None
    if balance_n1 is not None:
        # Pour N-1, les retraitements extracomptables N ne s'appliquent pas
        vals_n1, _ = _evaluate_single_period(tables_schema, balance_n1, anc_active, default_adj, c_ctx)

    known_zones = {
        fc: {str(f["zone_code"]) for f in fs.get("fields", []) if str(f.get("type", "NUMERIC")).upper() != "TEXT"}
        for fc, fs in tables_schema.items()
    }

    all_validations: List[dict] = []
    validations_by_form: Dict[str, List[dict]] = {fc: [] for fc in tables_schema}

    for form_code, fschema in tables_schema.items():
        for rule in fschema.get("validation_rules", []):
            expr = str(rule.get("expression", "")).strip()
            blocking = bool(rule.get("blocking", True))
            try:
                ok = bool(safe_eval_expression(expr, form_code, vals_n, known_zones))
                detail = f"Contrôle vérifié ({expr})" if ok else f"Échec du contrôle DGFiP ({expr})"
            except Exception as exc:
                ok = False
                detail = f"Erreur d'évaluation ({expr}) : {exc}"

            entry = {
                "form": form_code,
                "code": str(rule.get("code", f"{form_code}-RULE")),
                "label": str(rule.get("label", expr)),
                "expression": expr,
                "blocking": blocking,
                "ok": ok,
                "detail": detail,
            }
            validations_by_form[form_code].append(entry)
            all_validations.append(entry)

    forms_formatted: Dict[str, dict] = {}
    for form_code, fschema in tables_schema.items():
        forms_formatted[form_code] = _format_form_for_display(
            form_code=form_code,
            fschema=fschema,
            vals_n=vals_n.get(form_code, {}),
            texts_n=texts_n.get(form_code, {}),
            vals_n1=vals_n1.get(form_code) if vals_n1 else None,
            form_validations=validations_by_form.get(form_code, []),
        )

    blocking_errors = [vr for vr in all_validations if vr["blocking"] and not vr["ok"]]

    return {
        "millesime": millesime_cfg.get("millesime"),
        "anc_2022_06_active": anc_active,
        "forms": forms_formatted,
        "values": vals_n,
        "values_n1": vals_n1 or {},
        "validation_results": all_validations,
        "blocking_errors": blocking_errors,
    }


def validate_selected_forms_or_raise(
    eval_result: dict,
    selected_form_codes: Optional[List[str]] = None,
) -> None:
    """
    Bloque l'export (HTTP 422) si au moins une `validation_rule` bloquante échoue sur les formulaires concernés.
    """
    blocking = eval_result.get("blocking_errors", [])
    if selected_form_codes:
        cset = set(selected_form_codes)
        relevant = [err for err in blocking if err["form"] in cset]
    else:
        relevant = blocking

    if relevant:
        msgs = "; ".join(f"[{e['code']}] {e['label']} ({e['detail']})" for e in relevant)
        raise HTTPException(
            status_code=422,
            detail=f"Export bloqué — {len(relevant)} contrôle(s) de cohérence DGFiP en échec : {msgs}",
        )
