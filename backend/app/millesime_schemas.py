"""
Cases des formulaires officiels de la liasse (`tables_schema`) et règles de contrôle (`validation_rules`).

Les codes viennent des imprimés publiés sur impots.gouv.fr (éditions 2024, 2025 et 2026) :
- Réel simplifié : 2033-A à 2033-G ; réel normal : 2050 à 2059-E ; IS : 2065 ; BNC : 2035 ; SCI : 2072.

Chaque case déclare :
- zone_code : code imprimé sur le formulaire. Deux exceptions, faute de code officiel : les colonnes « Net »
  des bilans (`<brut>_NET`) et les formulaires sans codes (2065, 2035, 2072), qui gardent un code propre à ZLCompta.
- column : "BRUT" | "AMORT_PROV" | "NET" | "MONTANT" | "TEXT" ; row_key regroupe les colonnes d'une même ligne.
- type : "NUMERIC" | "TEXT" | "COMPUTED"
- pcg_rules : racines de comptes et sens. `clamp_positive` ne garde que le sens demandé, `per_account` l'applique compte
  par compte, `measure` lit l'ouverture ou les mouvements ("OPENING" | "INCREASE" | "DECREASE") au lieu du solde.
- source : donnée hors comptabilité ("ADJ.*", "COMPANY.*") ; formula : calcul des champs COMPUTED.
- edition_min / edition_max : éditions où la case existe ; `fallback_zone` reçoit ses comptes dans les autres.

Une case sans règle ni source est une case que ZLCompta ne sait pas remplir : elle reste vide et se saisit à la main.
"""
import pickle
from functools import lru_cache
from typing import Dict, List, Optional

# À augmenter dès qu'une case change : les tableaux enregistrés par une version antérieure ne sont alors plus utilisés
SCHEMA_REVISION = 3


def _rule(side: str, prefixes: tuple, ex=(), clamp=False, per=False, measure: Optional[str] = None) -> dict:
    rule: dict = {"prefixes": list(prefixes), "side": side}
    if ex:
        rule["exclude_prefixes"] = list(ex)
    if clamp or per:
        rule["clamp_positive"] = True
    if per:
        rule["per_account"] = True
    if measure:
        rule["measure"] = measure
    return rule


def _d(*prefixes: str, **kw) -> dict:
    return _rule("DEBIT", prefixes, **kw)


def _c(*prefixes: str, **kw) -> dict:
    return _rule("CREDIT", prefixes, **kw)


def _n(code: str, label: str, *rules: dict, column: str = "MONTANT", row: Optional[str] = None, **extra) -> dict:
    """Case lue dans la balance (ou dans une source nommée), vide sans règle."""
    field = {"zone_code": code, "column": column, "label": label, "type": "NUMERIC", "pcg_rules": list(rules)}
    if row:
        field["row_key"] = row
    field.update(extra)
    return field


def _f(code: str, label: str, formula: str, column: str = "MONTANT", row: Optional[str] = None, **extra) -> dict:
    field = {"zone_code": code, "column": column, "label": label, "type": "COMPUTED", "formula": formula}
    if row:
        field["row_key"] = row
    field.update(extra)
    return field


def _t(code: str, label: str, source: str) -> dict:
    return {"zone_code": code, "column": "TEXT", "label": label, "type": "TEXT", "source": source}


def _asset(brut: str, amort: str, label: str, brut_rules: List[dict], amort_rules: List[dict], **extra) -> List[dict]:
    """Ligne d'actif : brut et amortissement ont un code officiel, le net n'en a pas."""
    amort_extra = {k: v for k, v in extra.items() if k != "fallback_zone"}
    if "amort_fallback" in amort_extra:
        amort_extra["fallback_zone"] = amort_extra.pop("amort_fallback")
    brut_extra = {k: v for k, v in extra.items() if k != "amort_fallback"}
    return [
        _n(brut, label, *brut_rules, column="BRUT", row=brut, **brut_extra),
        _n(amort, f"{label} — amortissements et provisions", *amort_rules, column="AMORT_PROV", row=brut, **amort_extra),
        _f(f"{brut}_NET", f"{label} (net)", f"{brut} - {amort}", column="NET", row=brut),
    ]


def _asset_total(brut: str, amort: str, label: str, bruts: List[str], amorts: List[str]) -> List[dict]:
    return [
        _f(brut, label, " + ".join(bruts), column="BRUT", row=brut, is_total=True),
        _f(amort, f"{label} — amortissements et provisions", " + ".join(amorts), column="AMORT_PROV", row=brut, is_total=True),
        _f(f"{brut}_NET", f"{label} (net)", f"{brut} - {amort}", column="NET", row=brut, is_total=True),
    ]


# Une même liasse sert à l'IS et à l'IR, au réel simplifié et au réel normal : quelques cases ne concernent que l'un d'eux
_IR = ("IR", "1 à l'impôt sur le revenu, 0 à l'IS (calcul interne)", "COMPANY.regime_ir")
_RN = ("RN", "1 au réel normal, 0 au réel simplifié (calcul interne)", "COMPANY.regime_normal")


def _flag(regime: tuple) -> dict:
    return _n(regime[0], regime[1], source=regime[2], internal=True)


def _owner_pay() -> dict:
    """Rémunération de l'exploitant passée en charge : à l'IR elle est réintégrée (notices 2032 et 2033)."""
    return _n("REM_EXP", "Rémunération du travail de l'exploitant, compte 644 (calcul interne)", _d("644"), internal=True)


def _check(code: str, label: str, expression: str, blocking: bool = True) -> dict:
    return {"code": code, "label": label, "expression": expression, "blocking": blocking}


# ---------------------------------------------------------------------------
# Comptes de tiers et de trésorerie : actif ou passif selon le sens du solde.
# Les mêmes groupes servent des deux côtés, sinon le bilan ne s'équilibre plus.
# ---------------------------------------------------------------------------
_CLIENTS = dict(p=("41",), ex=("419",))
_ADVANCES_RECEIVED = dict(p=("419",))
_SUPPLIERS = dict(p=("40",), ex=("404", "405", "409"))
_ASSET_SUPPLIERS = dict(p=("404", "405", "269", "279"))
_ADVANCES_PAID = dict(p=("409",))
_SOCIAL = dict(p=("42", "43"))
_VAT_IN = dict(p=("4456", "44583", "44586"))
_TAXES = dict(p=("44",), ex=("4456", "44583", "44586"))
_PARTNERS = dict(p=("455",))
_CALLED_CAPITAL = dict(p=("4562",))
_OTHERS = dict(p=("18", "45", "46", "47", "48", "58"), ex=("455", "4562", "476", "477", "481", "486", "487"))
_PREPAID = dict(p=("486",))
_DEFERRED = dict(p=("487",))
_FX_ASSET = dict(p=("476",))
_FX_LIABILITY = dict(p=("477",))
_LOAN_COSTS = dict(p=("481",))
_OVERDRAFT = dict(p=("519",))


def _on_asset(*groups: dict) -> List[dict]:
    return [_d(*g["p"], ex=g.get("ex", ()), clamp=True) for g in groups]


def _on_liability(*groups: dict) -> List[dict]:
    return [_c(*g["p"], ex=g.get("ex", ()), clamp=True) for g in groups]


# Une banque à découvert ne se compense pas avec une autre banque créditrice
_CASH_EX = ("50", "519", "52", "58", "59")


# ---------------------------------------------------------------------------
# Mouvements de l'exercice : ouverture (journal d'à-nouveaux), augmentations, diminutions, clôture
# ---------------------------------------------------------------------------
_MEASURES = ("OPENING", "INCREASE", "DECREASE", None)
_MEASURE_LABELS = ("début d'exercice", "augmentations", "diminutions", "fin d'exercice")


def _movement_row(codes: tuple, label: str, side: str, prefixes: tuple, ex: tuple = ()) -> List[dict]:
    return [
        _n(code, f"{label} — {name}", _rule(side, prefixes, ex=ex, measure=measure), row=codes[0])
        for code, measure, name in zip(codes, _MEASURES, _MEASURE_LABELS)
    ]


def _movement_total(codes: tuple, label: str, rows: List[tuple]) -> List[dict]:
    return [
        _f(code, f"{label} — {name}", " + ".join(r[i] for r in rows), row=codes[0], is_total=True)
        for i, (code, name) in enumerate(zip(codes, _MEASURE_LABELS))
    ]


def _movement_table(rows: List[tuple], total: tuple, total_label: str) -> List[dict]:
    fields: List[dict] = []
    for codes, label, side, prefixes, ex in rows:
        fields += _movement_row(codes, label, side, prefixes, ex)
    return fields + _movement_total(total, total_label, [r[0] for r in rows])


def _seq(start: int, step: int = 2, count: int = 4) -> tuple:
    return tuple(str(start + i * step) for i in range(count))


# ---------------------------------------------------------------------------
# Réel simplifié (2033-A à 2033-G)
# ---------------------------------------------------------------------------
def _simplified_forms() -> Dict[str, dict]:
    balance_sheet = [
        *_asset("010", "012", "Fonds commercial", [_d("206", "207")], [_c("2806", "2807", "2906", "2907")]),
        *_asset(
            "014", "016", "Autres immobilisations incorporelles",
            [_d("20", ex=("206", "207")), _d("232", "237")],
            [_c("280", "290", ex=("2806", "2807", "2906", "2907")), _c("2932")],
        ),
        *_asset(
            "028", "030", "Immobilisations corporelles",
            [_d("21", "22", "23", "24", "25", ex=("232", "237"))],
            [_c("28", "29", ex=("280", "290", "2932", "296", "297"))],
        ),
        *_asset("040", "042", "Immobilisations financières", [_d("26", "27", ex=("269", "279"))], [_c("296", "297")]),
        *_asset_total("044", "048", "Total I — Actif immobilisé", ["010", "014", "028", "040"], ["012", "016", "030", "042"]),
        *_asset("050", "052", "Matières premières, approvisionnements, en-cours de production", [_d("3", ex=("37", "39"))], [_c("39", ex=("397",))]),
        *_asset("060", "062", "Marchandises", [_d("37")], [_c("397")]),
        *_asset("064", "066", "Avances et acomptes versés sur commandes", _on_asset(_ADVANCES_PAID), []),
        *_asset("068", "070", "Créances — Clients et comptes rattachés", _on_asset(_CLIENTS), [_c("491")]),
        *_asset(
            "072", "074", "Créances — Autres",
            _on_asset(_SOCIAL, _TAXES, _VAT_IN, _SUPPLIERS, _ASSET_SUPPLIERS, _ADVANCES_RECEIVED, _PARTNERS, _CALLED_CAPITAL, _OTHERS),
            [_c("49", ex=("491",))],
        ),
        *_asset("080", "082", "Valeurs mobilières de placement", [_d("50", "52", per=True)], [_c("590")]),
        *_asset("084", "086", "Disponibilités", [_d("5", ex=_CASH_EX, per=True), *_on_asset(_OVERDRAFT)], [_c("59", ex=("590",))]),
        *_asset(
            "092", "094", "Charges constatées d'avance",
            _on_asset(_PREPAID, _FX_ASSET, _LOAN_COSTS, _DEFERRED, _FX_LIABILITY), [],
        ),
        *_asset_total(
            "096", "098", "Total II — Actif circulant",
            ["050", "060", "064", "068", "072", "080", "084", "092"], ["052", "062", "066", "070", "074", "082", "086", "094"],
        ),
        *_asset_total("110", "112", "Total général de l'actif (I + II)", ["044", "096"], ["048", "098"]),
    ]
    liabilities = [
        ("120", "Capital social ou individuel", [_c("10", "19", ex=("105", "106", "107"))]),
        ("124", "Écarts de réévaluation", [_c("105", "107")]),
        ("126", "Réserve légale", [_c("1061")]),
        ("130", "Réserves réglementées", [_c("1062", "1064")]),
        ("132", "Autres réserves", [_c("106", ex=("1061", "1062", "1064"))]),
        ("134", "Report à nouveau", [_c("11", "12")]),
        ("136", "Résultat de l'exercice", "2033-B-SD:310"),
        ("137", "Subventions d'investissement", [_c("13")]),
        ("140", "Provisions réglementées", [_c("14")]),
        ("142", "Total I — Capitaux propres", "120 + 124 + 126 + 130 + 132 + 134 + 136 + 137 + 140"),
        ("154", "Total II — Provisions pour risques et charges", [_c("15")]),
        ("156", "Emprunts et dettes assimilées", [_c("16", "17"), _c("5", ex=("519", "58", "59"), per=True), *_on_liability(_OVERDRAFT)]),
        ("164", "Avances et acomptes reçus sur commandes en cours", _on_liability(_ADVANCES_RECEIVED)),
        ("166", "Fournisseurs et comptes rattachés", _on_liability(_SUPPLIERS, _ASSET_SUPPLIERS, _ADVANCES_PAID)),
        ("169", "Dont TVA (comprise dans la case 172)", [_c("4455", "4457", "44584", "44587", clamp=True)]),
        ("172", "Dettes fiscales et sociales", _on_liability(_SOCIAL, _TAXES, _VAT_IN)),
        ("173", "Comptes courants d'associés", _on_liability(_PARTNERS)),
        ("175", "Autres dettes", _on_liability(_CLIENTS, _CALLED_CAPITAL, _OTHERS)),
        ("174", "Produits constatés d'avance", _on_liability(_DEFERRED, _FX_LIABILITY, _PREPAID, _FX_ASSET, _LOAN_COSTS)),
        ("176", "Total III — Dettes", "156 + 164 + 166 + 172 + 173 + 175 + 174"),
        ("180", "Total général du passif (I + II + III)", "142 + 154 + 176"),
    ]
    for code, label, content in liabilities:
        if isinstance(content, str):
            balance_sheet.append(_f(code, label, content, column="NET", row=f"P{code}", **({"is_total": True} if label.startswith("Total") else {})))
        else:
            balance_sheet.append(_n(code, label, *content, column="NET", row=f"P{code}"))
    balance_sheet += [
        _n(code, label, column="NET", row=f"P{code}")
        for code, label in (
            ("193", "Renvoi — Immobilisations financières à moins d'un an"),
            ("197", "Renvoi — Créances à plus d'un an"),
            ("199", "Renvoi — Comptes courants d'associés débiteurs"),
            ("195", "Renvoi — Dettes à plus d'un an"),
            ("182", "Renvoi — Coût de revient des immobilisations acquises ou créées"),
            ("184", "Renvoi — Prix de vente hors TVA des immobilisations cédées"),
        )
    ]

    fixed_assets = [
        (_seq(400), "Fonds commercial", "DEBIT", ("206", "207"), ()),
        (_seq(410), "Autres immobilisations incorporelles", "DEBIT", ("20", "232", "237"), ("206", "207")),
        (_seq(420), "Terrains", "DEBIT", ("211", "212"), ()),
        (_seq(430), "Constructions", "DEBIT", ("213", "214"), ()),
        (_seq(440), "Installations techniques, matériel et outillage industriels", "DEBIT", ("215",), ()),
        (_seq(450), "Installations générales, agencements, aménagements divers", "DEBIT", ("2181",), ()),
        (_seq(460), "Matériel de transport", "DEBIT", ("2182",), ()),
        (
            _seq(470), "Autres immobilisations corporelles", "DEBIT", ("21", "22", "23", "24", "25"),
            ("211", "212", "213", "214", "215", "2181", "2182", "232", "237"),
        ),
        (_seq(480), "Immobilisations financières", "DEBIT", ("26", "27"), ("269", "279")),
    ]
    depreciation = [
        (("495", "497", "498", "499"), "Amortissements du fonds commercial", "CREDIT", ("2806", "2807"), ()),
        (_seq(500), "Amortissements des autres immobilisations incorporelles", "CREDIT", ("280",), ("2806", "2807")),
        (_seq(510), "Amortissements des terrains", "CREDIT", ("2811", "2812"), ()),
        (_seq(520), "Amortissements des constructions", "CREDIT", ("2813", "2814"), ()),
        (_seq(530), "Amortissements des installations techniques, matériel et outillage", "CREDIT", ("2815",), ()),
        (_seq(540), "Amortissements des installations générales, agencements", "CREDIT", ("28181",), ()),
        (_seq(550), "Amortissements du matériel de transport", "CREDIT", ("28182",), ()),
        (
            _seq(560), "Amortissements des autres immobilisations corporelles", "CREDIT", ("28",),
            ("280", "2811", "2812", "2813", "2814", "2815", "28181", "28182"),
        ),
    ]
    provisions = [
        (_seq(600), "Amortissements dérogatoires", "CREDIT", ("145",), ()),
        (_seq(610), "Autres provisions réglementées", "CREDIT", ("14",), ("145",)),
        (_seq(620), "Provisions pour risques et charges", "CREDIT", ("15",), ()),
        (_seq(630), "Provisions pour dépréciation des immobilisations", "CREDIT", ("29",), ()),
        (_seq(640), "Provisions pour dépréciation des stocks et en-cours", "CREDIT", ("39",), ()),
        (_seq(650), "Provisions pour dépréciation des comptes clients", "CREDIT", ("491",), ()),
        (_seq(660), "Autres provisions pour dépréciation", "CREDIT", ("49", "59"), ("491",)),
    ]

    return {
        "2033-A-SD": {
            "layout": "BILAN_3_COLS",
            "columns": ["BRUT", "AMORT_PROV", "NET"],
            "summary_zone": "110_NET",
            "summary_prefix": "Bilan simplifié",
            "fields": balance_sheet,
            "validation_rules": [
                _check("2033A-EQ-BILAN", "Équilibre du bilan simplifié : actif net (110 - 112) = passif (180)", "abs(110 - 112 - 180) <= 0.05"),
                _check("2033A-CONC-RES", "Résultat du bilan (2033-A 136) = compte de résultat (2033-B 310)", "abs(136 - 2033-B-SD:310) <= 0.05"),
            ],
        },
        "2033-B-SD": {
            "layout": "STANDARD_N_N1",
            "columns": ["MONTANT"],
            "summary_zone": "310",
            "summary_prefix": "Résultat net",
            "fields": [
                _n("209", "Ventes de marchandises — dont export et livraisons intracommunautaires"),
                _n("210", "Ventes de marchandises", _c("707", "7097")),
                _n("215", "Production vendue de biens — dont export et livraisons intracommunautaires"),
                _n("214", "Production vendue — Biens", _c("701", "702", "703", "7091", "7092", "7093")),
                _n("217", "Production vendue de services — dont export et livraisons intracommunautaires"),
                _n("218", "Production vendue — Services", _c("70", ex=("701", "702", "703", "707", "7091", "7092", "7093", "7097"))),
                _n("222", "Production stockée", _c("71")),
                _n("224", "Production immobilisée", _c("72")),
                _n("226", "Subventions d'exploitation reçues", _c("74")),
                _n("230", "Autres produits", _c("73", "75", "78", "79", ex=("786", "787"))),
                _f("232", "Total des produits d'exploitation hors TVA (I)", "210 + 214 + 218 + 222 + 224 + 226 + 230", is_total=True),
                _n("234", "Achats de marchandises (y compris droits de douane)", _d("607", "6087", "6097")),
                _n("236", "Variation de stocks (marchandises)", _d("6037")),
                _n("238", "Achats de matières premières et autres approvisionnements", _d("601", "602", "6081", "6082", "6091", "6092")),
                _n("240", "Variation de stocks (matières premières et approvisionnements)", _d("603", ex=("6037",))),
                _n(
                    "242", "Autres charges externes",
                    _d("60", "61", "62", ex=("601", "602", "603", "607", "6081", "6082", "6087", "6091", "6092", "6097")),
                ),
                _n("243", "Dont CFE et CVAE (comprises dans la case 244)", _d("63511")),
                _n("244", "Impôts, taxes et versements assimilés", _d("63")),
                _n("250", "Rémunérations du personnel", _d("641", "644")),
                _n("380", "Dont cotisation personnelle de l'exploitant (comprise dans la case 252)", _d("646"), edition_min=2026),
                _n("252", "Cotisations sociales", _d("64", ex=("641", "644"))),
                _n("254", "Dotations aux amortissements", _d("68", ex=("6815", "6816", "6817", "686", "687"))),
                _n("256", "Dotations aux dépréciations et provisions", _d("6815", "6816", "6817")),
                _n("262", "Autres charges", _d("65")),
                _f("264", "Total des charges d'exploitation (II)", "234 + 236 + 238 + 240 + 242 + 244 + 250 + 252 + 254 + 256 + 262", is_total=True),
                _f("270", "1 — Résultat d'exploitation (I - II)", "232 - 264", is_total=True),
                _n("280", "Produits financiers (III)", _c("76", "786")),
                _n("290", "Produits exceptionnels (IV)", _c("77", "787")),
                _n("294", "Charges financières (V)", _d("66", "686")),
                _n("300", "Charges exceptionnelles (VI)", _d("67", "687")),
                _n("306", "Impôt sur les bénéfices (VII)", _d("69")),
                _f("310", "2 — Bénéfice ou perte", "270 + 280 + 290 - 294 - 300 - 306", is_total=True),
                _f("312", "Bénéfice comptable", "max(0, 310)"),
                _f("314", "Déficit comptable", "max(0, -310)"),
                _flag(_IR),
                _owner_pay(),
                _f("316", "Réintégrations — Rémunérations et avantages personnels non déductibles", "REM_EXP * IR"),
                _n("318", "Réintégrations — Amortissements excédentaires et non déductibles"),
                _n("322", "Réintégrations — Provisions non déductibles"),
                _f("324", "Réintégrations — Impôts et taxes non déductibles (dont IS)", "306"),
                _n("330", "Réintégrations — Divers", source="ADJ.reintegrations_fiscales"),
                _n("251", "Réintégrations — Loyers de crédit-bail immobilier et levée d'option"),
                _n("342", "Déductions — Exonérations et abattements"),
                _n("350", "Déductions diverses", source="ADJ.deductions_fiscales"),
                _f("RES_AV", "Résultat fiscal avant imputation (calcul interne)", "312 - 314 + 316 + 318 + 322 + 324 + 330 + 251 - 342 - 350", internal=True),
                _f("352", "Résultat fiscal avant imputation des déficits antérieurs — Bénéfice", "max(0, RES_AV)"),
                _f("354", "Résultat fiscal avant imputation des déficits antérieurs — Déficit", "max(0, -RES_AV)"),
                _n("356", "Déficit de l'exercice reporté en arrière"),
                _n("DEF_ANT", "Déficits antérieurs disponibles (calcul interne)", source="ADJ.deficits_anterieurs", internal=True),
                _f("360", "Déficits antérieurs reportables imputés", "min(DEF_ANT, min(352, 1000000) + max(0, 352 - 1000000) * 0.5)"),
                _f("370", "Résultat fiscal après imputation des déficits — Bénéfice", "max(0, 352 - 360)", is_total=True),
                _f("372", "Résultat fiscal après imputation des déficits — Déficit", "max(0, 354 - 356)", is_total=True),
            ],
            "validation_rules": [
                _check("2033B-REX-COHERENCE", "Résultat d'exploitation (270 = 232 - 264)", "abs(270 - (232 - 264)) <= 0.05"),
                _check("2033B-RES-FISC", "Résultat fiscal après déficits (370 = 352 - 360)", "abs(370 - (352 - 360)) <= 0.05"),
            ],
        },
        "2033-C-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "496",
            "summary_prefix": "Immobilisations brutes",
            "fields": [
                *_movement_table(fixed_assets, _seq(490), "Total des immobilisations"),
                *_movement_table(depreciation, _seq(570), "Total des amortissements"),
                *[
                    _n(code, f"Cessions — {label}")
                    for code, label in (
                        ("578", "valeur d'actif"), ("580", "amortissements"), ("582", "valeur résiduelle"), ("584", "prix de cession"),
                        ("586", "plus ou moins-value à court terme"), ("581", "long terme à 19 %"),
                        ("587", "long terme à 15 % ou 12,8 %"), ("589", "long terme à 0 %"),
                        ("596", "total court terme"), ("585", "total long terme à 19 %"),
                        ("597", "total long terme à 15 % ou 12,8 %"), ("599", "total long terme à 0 %"),
                    )
                ],
            ],
            "validation_rules": [
                _check("2033C-CONC-IMMO", "Immobilisations brutes : 2033-C (496) = 2033-A (044)", "abs(496 - 2033-A-SD:044) <= 0.05"),
            ],
        },
        "2033-D-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "686",
            "summary_prefix": "Provisions",
            "fields": [
                *_movement_table(provisions, _seq(680), "Total des provisions"),
                _n("780", "Provisions et charges à payer non déductibles (à reporter case 322 du 2033-B)"),
                _n("982", "Déficits restant à reporter au titre de l'exercice précédent", source="ADJ.deficits_anterieurs"),
                _f("983", "Déficits imputés", "2033-B-SD:360"),
                _f("984", "Déficits reportables", "max(0, 982 - 983)"),
                _flag(_IR),
                _f("860", "Déficits de l'exercice (IS seulement)", "2033-B-SD:372 * (1 - IR)"),
                _f("870", "Total des déficits restant à reporter", "984 + 860", is_total=True),
                _n("374", "Montant de la TVA collectée", _c("44571", measure="INCREASE")),
                _n("378", "Montant de la TVA déductible sur biens et services (sauf immobilisations)", _d("44566", measure="INCREASE")),
                _n("399", "Montant des prélèvements personnels de l'exploitant"),
                *[
                    _n(code, label, edition_min=2026)
                    for code, label in (
                        ("690", "Travailleurs indépendants — Sommes à réintégrer pour le revenu brut social"),
                        ("691", "Travailleurs indépendants — Sommes à déduire pour le revenu brut social"),
                        ("692", "Travailleurs indépendants — Revenu brut social négatif"),
                        ("693", "Travailleurs indépendants — Revenu brut social positif"),
                    )
                ],
            ],
            "validation_rules": [
                _check("2033D-NON-NEG", "Total des provisions à la clôture (686) positif ou nul", "686 >= -0.05"),
            ],
        },
        "2033-E-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "137",
            "summary_prefix": "Valeur ajoutée",
            "fields": _added_value(
                {
                    "headcount": "376", "sales": "108", "royalties": "118", "gains": "119", "rebilled": "105", "transfers": "116", "t1": "106", "other": "115", "own_work": "143",
                    "grants": "113", "stock_up": "111", "bad_debts": "153", "t2": "144", "purchases": "121", "stock_down": "145",
                    "services": "125", "rents": "310", "taxes": "133", "other_charges": "148", "own_work_charges": "128",
                    "depreciation": "135", "losses": "150", "t3": "152", "va": "137", "va_cvae": "117",
                }
            ),
            "validation_rules": [
                _check("2033E-VA-COHERENCE", "Valeur ajoutée (137 = 106 + 144 - 152)", "abs(137 - (106 + 144 - 152)) <= 0.05"),
            ],
        },
        "2033-F-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "CAP",
            "summary_prefix": "Capital",
            "fields": [
                _t("ASSOC", "Détenteur principal (≥ 10 % du capital)", "COMPANY.owner_summary"),
                _n("DET", "Pourcentage de détention (%)", source="COMPANY.owner_pct"),
                _n("CAP", "Montant du capital social (€)", source="COMPANY.capital_social"),
            ],
            "validation_rules": [_check("2033F-CAP-POS", "Capital social positif", "CAP >= 0")],
        },
        "2033-G-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "NB_FIL",
            "summary_prefix": "Filiales",
            "fields": [
                _t("FIL_TXT", "Liste des filiales et participations (≥ 10 %)", "COMPANY.subsidiaries_note"),
                _n("NB_FIL", "Nombre de filiales détenues à ≥ 10 %"),
            ],
            "validation_rules": [],
        },
    }


def _added_value(z: Dict[str, str]) -> List[dict]:
    """Effectifs et valeur ajoutée : mêmes lignes au 2033-E et au 2059-E, avec d'autres codes."""
    return [
        _n(z["headcount"], "Effectif moyen du personnel (ETP)", source="ADJ.effectif_moyen"),
        _n(z["sales"], "Ventes de produits fabriqués, prestations de services et marchandises", _c("70")),
        _n(z["royalties"], "Redevances pour concessions, brevets, licences et assimilées", _c("751")),
        _n(z["gains"], "Plus-values de cession rattachées à une activité normale et courante"),
        _n(z["rebilled"], "Refacturations de frais inscrites au compte de transfert de charges", edition_max=2025),
        _f(z["t1"], "Total 1 — Chiffre d'affaires de référence CVAE", f"{z['sales']} + {z['royalties']} + {z['gains']} + {z['rebilled']}", is_total=True),
        _n("AUTRES_75", "Autres produits de gestion courante hors cessions (calcul interne)", _c("75", ex=("751", "755", "757")), internal=True),
        _n("CESSIONS", "Résultat des cessions courantes, comptes 757 et 657 (calcul interne)", _c("757", "657"), internal=True),
        _f(z["other"], "Autres produits de gestion courante, plus-values de cession comprises", "AUTRES_75 + max(0, CESSIONS)"),
        _n(z["own_work"], "Production immobilisée", _c("72")),
        _n(z["grants"], "Subventions d'exploitation reçues", _c("74")),
        _n("STOCK_VAR", "Variation des stocks (calcul interne)", _c("603", "71"), internal=True),
        _f(z["stock_up"], "Variation positive des stocks", "max(0, STOCK_VAR)"),
        _n(z["transfers"], "Transferts de charges déductibles de la valeur ajoutée", edition_max=2025),
        _n(z["bad_debts"], "Rentrées sur créances amorties"),
        _f(
            z["t2"], "Total 2 — Autres produits à retenir",
            f"{z['other']} + {z['own_work']} + {z['grants']} + {z['stock_up']} + {z['transfers']} + {z['bad_debts']}", is_total=True,
        ),
        _n(z["purchases"], "Achats", _d("60", ex=("603",))),
        _f(z["stock_down"], "Variation négative des stocks", "max(0, -STOCK_VAR)"),
        _n(z["services"], "Services extérieurs, à l'exception des loyers et des redevances", _d("61", "62", ex=("612", "613"))),
        # Un loyer de plus de six mois n'est pas déductible, et la balance ne dit pas la durée des baux
        _n(z["rents"], "Loyers et redevances de six mois au plus (à saisir : les autres ne sont pas déductibles)"),
        _n(z["taxes"], "Taxes déductibles de la valeur ajoutée"),
        _n(z["other_charges"], "Autres charges de gestion courante", _d("65", ex=("655", "657"))),
        _n(z["own_work_charges"], "Charges déductibles afférentes à la production immobilisée"),
        _n(z["depreciation"], "Fraction déductible des amortissements des biens donnés en location de plus de 6 mois"),
        _f(z["losses"], "Moins-values de cession d'immobilisations", "max(0, -CESSIONS)"),
        _f(
            z["t3"], "Total 3 — Charges à retenir",
            " + ".join(z[k] for k in ("purchases", "stock_down", "services", "rents", "taxes", "other_charges", "own_work_charges", "depreciation", "losses")),
            is_total=True,
        ),
        _f(z["va"], "Valeur ajoutée produite (total 1 + total 2 - total 3)", f"{z['t1']} + {z['t2']} - {z['t3']}", is_total=True),
        _f(z["va_cvae"], "Valeur ajoutée assujettie à la CVAE", f"max(0, {z['va']})"),
    ]


# ---------------------------------------------------------------------------
# Réel normal (2050 à 2059-E)
# ---------------------------------------------------------------------------
def _balance_sheet_assets() -> List[dict]:
    fixed = [
        ("AB", "AC", "Frais d'établissement", [_d("201")], [_c("2801")]),
        ("CX", "CQ", "Frais de développement", [_d("203")], [_c("2803")]),
        ("AF", "AG", "Concessions, brevets et droits similaires", [_d("205")], [_c("2805", "2905")]),
        ("AH", "AI", "Fonds commercial", [_d("206", "207")], [_c("2806", "2807", "2906", "2907")]),
        (
            "AJ", "AK", "Autres immobilisations incorporelles",
            [_d("20", ex=("201", "203", "205", "206", "207"))],
            [_c("280", "290", ex=("2801", "2803", "2805", "2806", "2807", "2905", "2906", "2907"))],
        ),
        ("AL", "AM", "Immobilisations incorporelles en cours, avances et acomptes", [_d("232", "237")], [_c("2932")]),
        ("AN", "AO", "Terrains", [_d("211", "212")], [_c("2811", "2812", "2911", "2912")]),
        ("AP", "AQ", "Constructions", [_d("213", "214")], [_c("2813", "2814", "2913", "2914")]),
        ("AR", "AS", "Installations techniques, matériel et outillage industriels", [_d("215")], [_c("2815", "2915")]),
        (
            "AT", "AU", "Autres immobilisations corporelles",
            [_d("21", "22", "24", "25", ex=("211", "212", "213", "214", "215"))],
            [_c("28", "29", ex=("280", "290", "2811", "2812", "2813", "2814", "2815", "2911", "2912", "2913", "2914", "2915", "293", "296", "297"))],
        ),
        ("AV", "AW", "Immobilisations corporelles en cours", [_d("23", ex=("232", "237", "238"))], [_c("293", ex=("2932",))]),
        ("AX", "AY", "Avances et acomptes sur immobilisations corporelles", [_d("238")], []),
        ("CS", "CT", "Participations", [_d("26", ex=("267", "268", "269"))], [_c("296", ex=("2967", "2968"))]),
        ("CU", "CV", "Titres immobilisés de l'activité de portefeuille", [_d("273")], [_c("2973")]),
        ("BB", "BC", "Créances rattachées à des participations", [_d("267", "268")], [_c("2967", "2968")]),
        ("BD", "BE", "Autres titres immobilisés", [_d("271", "272")], [_c("2971", "2972")]),
        ("BF", "BG", "Prêts", [_d("274")], [_c("2974")]),
        (
            "BH", "BI", "Autres immobilisations financières",
            [_d("27", ex=("271", "272", "273", "274", "279"))], [_c("297", ex=("2971", "2972", "2973", "2974"))],
        ),
    ]
    current = [
        ("BL", "BM", "Matières premières, approvisionnements", [_d("3", ex=("33", "34", "35", "37", "39"))], [_c("39", ex=("393", "394", "395", "397"))]),
        ("BN", "BO", "En-cours de production de biens", [_d("33")], [_c("393")]),
        ("BP", "BQ", "En-cours de production de services", [_d("34")], [_c("394")]),
        ("BR", "BS", "Produits intermédiaires et finis", [_d("35")], [_c("395")]),
        ("BT", "BU", "Marchandises", [_d("37")], [_c("397")]),
        ("BV", "BW", "Avances et acomptes versés sur commandes", _on_asset(_ADVANCES_PAID), []),
        ("BX", "BY", "Clients et comptes rattachés", _on_asset(_CLIENTS), [_c("491")]),
        (
            "BZ", "CA", "Autres créances",
            _on_asset(_SOCIAL, _TAXES, _VAT_IN, _SUPPLIERS, _ASSET_SUPPLIERS, _ADVANCES_RECEIVED, _PARTNERS, _OTHERS),
            [_c("49", ex=("491",))],
        ),
        ("CB", "CC", "Capital souscrit et appelé, non versé", _on_asset(_CALLED_CAPITAL), []),
        ("CD", "CE", "Valeurs mobilières de placement", [_d("50", "52", per=True)], [_c("590")]),
        ("CF", "CG", "Disponibilités", [_d("5", ex=_CASH_EX, per=True), *_on_asset(_OVERDRAFT)], [_c("59", ex=("590",))]),
        ("CH", "CI", "Charges constatées d'avance", _on_asset(_PREPAID, _DEFERRED), []),
    ]
    fields: List[dict] = [_n("AA", "Capital souscrit non appelé (total I)", _d("109"), column="NET", row="AA")]
    for brut, amort, label, b_rules, a_rules in fixed:
        extra = dict(edition_max=2025, fallback_zone="AV", amort_fallback="AW") if brut == "AX" else {}
        fields += _asset(brut, amort, label, b_rules, a_rules, **extra)
    fields += _asset_total("BJ", "BK", "Total II — Actif immobilisé", [x[0] for x in fixed], [x[1] for x in fixed])
    for brut, amort, label, b_rules, a_rules in current:
        fields += _asset(brut, amort, label, b_rules, a_rules)
    fields += _asset_total("CJ", "CK", "Total III — Actif circulant", [x[0] for x in current], [x[1] for x in current])
    fields += [
        _n("CW", "Frais d'émission d'emprunt à étaler (IV)", *_on_asset(_LOAN_COSTS), column="NET", row="CW"),
        _n("CM", "Primes de remboursement des emprunts (V)", _d("169"), column="NET", row="CM"),
        _n("CN", "Écarts de conversion actif (VI)", *_on_asset(_FX_ASSET, _FX_LIABILITY), column="NET", row="CN"),
        _f("CO", "Total général de l'actif (I à VI)", "AA + BJ + CJ + CW + CM + CN", column="BRUT", row="CO", is_total=True),
        _f("1A", "Total général — amortissements et provisions", "BK + CK", column="AMORT_PROV", row="CO", is_total=True),
        _f("CO_NET", "Total général de l'actif (net)", "CO - 1A", column="NET", row="CO", is_total=True),
        _n("CP", "Renvoi — Part à moins d'un an des immobilisations financières nettes", column="NET", row="CP"),
        _n("CR", "Renvoi — Part à plus d'un an des créances", column="NET", row="CR"),
    ]
    return fields


# Lignes du 2054 : comptes, codes du cadre A (début, réévaluation, acquisitions) et du cadre B (virements, cessions, fin, origine)
_FIXED_ASSET_ROWS = [
    ("Frais d'établissement et de développement (total I)", ("201", "203"), (), "CZ D8 D9", "IN CØ DØ D7"),
    ("Autres postes d'immobilisations incorporelles (total II)", ("20", "232", "237"), ("201", "203"), "KD KE KF", "IO LV LW 1X"),
    ("Terrains", ("211", "212"), (), "KG KH KI", "IP LX LY LZ"),
    ("Constructions sur sol propre", ("213",), ("2135",), "KJ KK KL", "IQ MA MB MC"),
    ("Constructions sur sol d'autrui", ("214",), (), "KM KN KO", "IR MD ME MF"),
    ("Installations générales, agencements des constructions", ("2135",), (), "KP KQ KR", "IS MG MH MI"),
    ("Installations techniques, matériel et outillage industriels", ("215",), (), "KS KT KU", "IT MJ MK ML"),
    ("Installations générales, agencements, aménagements divers", ("2181",), (), "KV KW KX", "IU MM MN MO"),
    ("Matériel de transport", ("2182",), (), "KY KZ LA", "IV MP MQ MR"),
    ("Matériel de bureau et informatique, mobilier", ("2183", "2184"), (), "LB LC LD", "IW MS MT MU"),
    (
        "Emballages récupérables et divers", ("21", "22", "24", "25"),
        ("211", "212", "213", "214", "215", "2181", "2182", "2183", "2184"), "LE LF LG", "IX MV MW MX",
    ),
    ("Immobilisations corporelles en cours", ("23",), ("232", "237", "238"), "LH LI LJ", "MY MZ NA NB"),
    ("Avances et acomptes", ("238",), (), "LK LL LM", "NC ND NE NF"),
    ("Participations évaluées par mise en équivalence", (), (), "8G 8M 8T", "IZ ØU M7 ØW"),
    ("Autres participations", ("26",), ("269",), "8U 8V 8W", "IØ ØX ØY ØZ"),
    ("Autres titres immobilisés", ("271", "272", "273"), (), "1P 1R 1S", "I1 2B 2C 2D"),
    ("Prêts et autres immobilisations financières", ("27",), ("271", "272", "273", "279"), "1T 1U 1V", "I2 2E 2F 2G"),
]


def _fixed_assets_table() -> List[dict]:
    fields: List[dict] = []
    for label, prefixes, ex, opening, closing in _FIXED_ASSET_ROWS:
        a, b = opening.split(), closing.split()
        in_progress = prefixes[:1] in (("23",), ("238",))

        def rules(measure: Optional[str]) -> List[dict]:
            return [_d(*prefixes, ex=ex, measure=measure)] if prefixes else []

        # Une immobilisation en cours sort par virement au compte définitif, une autre par cession ou mise au rebut
        fields += [
            _n(a[0], f"{label} — valeur brute au début", *rules("OPENING"), row=a[0]),
            _n(a[1], f"{label} — réévaluation", row=a[0]),
            _n(a[2], f"{label} — acquisitions, créations, virements", *rules("INCREASE"), row=a[0]),
            _n(b[0], f"{label} — diminution par virement", *(rules("DECREASE") if in_progress else []), row=a[0]),
            _n(b[1], f"{label} — diminution par cession ou mise hors service", *([] if in_progress else rules("DECREASE")), row=a[0]),
            _n(b[2], f"{label} — valeur brute à la fin", *rules(None), row=a[0]),
            _n(b[3], f"{label} — valeur d'origine (réévaluation légale)", row=a[0]),
        ]

    def total(label: str, a_codes: str, b_codes: str, sources: List[List[str]]) -> List[dict]:
        names = ("valeur brute au début", "réévaluation", "acquisitions, créations, virements", "diminution par virement",
                 "diminution par cession ou mise hors service", "valeur brute à la fin", "valeur d'origine")
        codes = a_codes.split() + b_codes.split()
        return [_f(c, f"{label} — {n}", " + ".join(s[i] for s in sources), row=codes[0], is_total=True) for i, (c, n) in enumerate(zip(codes, names))]

    lines = [r[3].split() + r[4].split() for r in _FIXED_ASSET_ROWS]
    tangible, financial = "LN LO LP", "LQ LR LS"
    fields += total("Total III — Immobilisations corporelles", tangible, "IY NG NH NI", lines[2:13])
    fields += total("Total IV — Immobilisations financières", financial, "I3 NJ NK 2H", lines[13:])
    subtotals = [lines[0], lines[1], (tangible + " IY NG NH NI").split(), (financial + " I3 NJ NK 2H").split()]
    return fields + total("Total général", "ØG ØH ØJ", "I4 ØK ØL ØM", subtotals)


def _depreciation_table() -> List[dict]:
    intangible = [
        ("CY EL EM EN", "Frais d'établissement et de développement", ("2801", "2803"), ()),
        ("RE RF RI RJ", "Fonds commercial", ("2806", "2807"), ()),
        ("PE PF PG PH", "Autres immobilisations incorporelles", ("280",), ("2801", "2803", "2806", "2807")),
    ]
    tangible = [
        ("PI PJ PK PL", "Terrains", ("2811", "2812"), ()),
        ("PM PN PO PQ", "Constructions sur sol propre", ("2813",), ("28135",)),
        ("PR PS PT PU", "Constructions sur sol d'autrui", ("2814",), ()),
        ("PV PW PX PY", "Installations générales, agencements des constructions", ("28135",), ()),
        ("PZ QA QB QC", "Installations techniques, matériel et outillage industriels", ("2815",), ()),
        ("QD QE QF QG", "Installations générales, agencements, aménagements divers", ("28181",), ()),
        ("QH QI QJ QK", "Matériel de transport", ("28182",), ()),
        ("QL QM QN QO", "Matériel de bureau et informatique, mobilier", ("28183", "28184"), ()),
        (
            "QP QR QS QT", "Emballages récupérables et divers", ("28",),
            ("280", "2811", "2812", "2813", "2814", "2815", "28181", "28182", "28183", "28184"),
        ),
    ]
    first, second = ("RK", "RM", "RN", "RO"), ("QU", "QV", "QW", "QX")

    def rows(items: list) -> List[tuple]:
        return [(tuple(codes.split()), f"Amortissements — {label}", "CREDIT", prefixes, ex) for codes, label, prefixes, ex in items]

    return [
        *_movement_table(rows(intangible), first, "Total I — Immobilisations incorporelles"),
        *_movement_table(rows(tangible), second, "Total II — Immobilisations corporelles"),
        *_movement_total(("ØN", "ØP", "ØQ", "ØR"), "Total général des amortissements", [first, second]),
    ]


def _provisions_table() -> List[dict]:
    regulated = [
        ("3X TM TN TO", "Amortissements dérogatoires", ("145",), ()),
        ("3Y TP TQ TR", "Autres provisions réglementées", ("14",), ("145",)),
    ]
    risks = [
        ("4A 4B 4C 4D", "Provisions pour litiges", ("1511",), ()),
        ("4E 4F 4G 4H", "Provisions pour garanties données aux clients", ("1512",), ()),
        ("4N 4P 4R 4S", "Provisions pour amendes et pénalités", ("1514",), ()),
        ("4T 4U 4V 4W", "Provisions pour pertes de change", ("1515",), ()),
        ("4X 4Y 4Z 5A", "Provisions pour pensions et obligations similaires", ("153",), ()),
        ("5B 5C 5D 5E", "Provisions pour impôts", ("155",), ()),
        ("5F 5H 5J 5K", "Provisions pour renouvellement des immobilisations", ("156",), ()),
        ("EO EP EQ ER", "Provisions pour gros entretien et grandes révisions", ("1572",), ()),
        ("5R 5S 5T 5U", "Provisions pour charges sociales et fiscales sur congés à payer", ("1582",), ()),
        ("5V 5W 5X 5Y", "Autres provisions pour risques et charges", ("15",), ("1511", "1512", "1514", "1515", "153", "155", "156", "1572", "1582")),
    ]
    impairments = [
        ("6A 6B 6C 6D", "Dépréciation des immobilisations incorporelles", ("290", "2932"), ()),
        ("6E 6F 6G 6H", "Dépréciation des immobilisations corporelles", ("29",), ("290", "2932", "296", "297")),
        ("9U 9V 9W 9X", "Dépréciation des titres de participation", ("296",), ()),
        ("Ø6 Ø7 Ø8 Ø9", "Dépréciation des autres immobilisations financières", ("297",), ()),
        ("6N 6P 6R 6S", "Dépréciation des stocks et en-cours", ("39",), ()),
        ("6T 6U 6V 6W", "Dépréciation des comptes clients", ("491",), ()),
        ("6X 6Y 6Z 7A", "Autres provisions pour dépréciation", ("49", "59"), ("491",)),
    ]
    totals = [("3Z", "TS", "TT", "TU"), ("5Z", "TV", "TW", "TX"), ("7B", "TY", "TZ", "UA")]
    labels = ("Total I — Provisions réglementées", "Total II — Provisions pour risques et charges", "Total III — Provisions pour dépréciation")
    fields: List[dict] = []
    for items, codes, label in zip((regulated, risks, impairments), totals, labels):
        fields += _movement_table([(tuple(c.split()), n, "CREDIT", p, ex) for c, n, p, ex in items], codes, label)
    return fields + _movement_total(("7C", "UB", "UC", "UD"), "Total général des provisions", totals)


def _normal_forms() -> Dict[str, dict]:
    asset, income, charge = "2050-SD", "2052-SD", "2053-SD"
    return {
        "2050-SD": {
            "layout": "BILAN_3_COLS",
            "columns": ["BRUT", "AMORT_PROV", "NET"],
            "summary_zone": "CO_NET",
            "summary_prefix": "Actif net",
            "fields": _balance_sheet_assets(),
            "validation_rules": [
                _check("2050-EQ-BILAN", "Équilibre du bilan : actif net (2050 CO - 1A) = passif (2051 EE)", "abs(CO - 1A - 2051-SD:EE) <= 0.05"),
            ],
        },
        "2051-SD": {
            "layout": "STANDARD_N_N1",
            "columns": ["MONTANT"],
            "summary_zone": "EE",
            "summary_prefix": "Passif",
            "fields": [
                _n("DA", "Capital social ou individuel", _c("10", "19", ex=("104", "105", "106", "107", "109"))),
                _n("DB", "Primes d'émission, de fusion, d'apport", _c("104")),
                _n("DC", "Écarts de réévaluation", _c("105", "107")),
                _n("DD", "Réserve légale", _c("1061")),
                _n("DE", "Réserves statutaires ou contractuelles", _c("1063")),
                _n("DF", "Réserves réglementées", _c("1062", "1064")),
                _n("DG", "Autres réserves", _c("106", ex=("1061", "1062", "1063", "1064"))),
                _n("DH", "Report à nouveau", _c("11", "12")),
                _f("DI", "Résultat de l'exercice (bénéfice ou perte)", f"{charge}:HN"),
                _n("DJ", "Subventions d'investissement", _c("13")),
                _n("DK", "Provisions réglementées", _c("14")),
                _f("DL", "Total I — Capitaux propres", "DA + DB + DC + DD + DE + DF + DG + DH + DI + DJ + DK", is_total=True),
                _n("DM", "Produit des émissions de titres participatifs", _c("1671")),
                _n("DN", "Avances conditionnées", _c("1674")),
                _f("DO", "Total II — Autres fonds propres", "DM + DN", is_total=True),
                _n("DP", "Provisions pour risques", _c("151")),
                _n("DQ", "Provisions pour charges", _c("15", ex=("151",))),
                _f("DR", "Total III — Provisions pour risques et charges", "DP + DQ", is_total=True),
                _n("DS", "Emprunts obligataires convertibles", _c("161")),
                _n("DT", "Autres emprunts obligataires", _c("163")),
                _n("DU", "Emprunts et dettes auprès des établissements de crédit", _c("164"), _c("5", ex=("519", "52", "58", "59"), per=True), *_on_liability(_OVERDRAFT)),
                _n("DV", "Emprunts et dettes financières divers", _c("16", "17", ex=("161", "163", "164", "1671", "1674", "169")), *_on_liability(_PARTNERS)),
                _n("D1", "Instruments financiers à terme", _c("52", per=True), edition_min=2026, fallback_zone="DU"),
                _n("DW", "Avances et acomptes reçus sur commandes en cours", *_on_liability(_ADVANCES_RECEIVED)),
                _n("DX", "Dettes fournisseurs et comptes rattachés", *_on_liability(_SUPPLIERS, _ADVANCES_PAID)),
                _n("DY", "Dettes fiscales et sociales", *_on_liability(_SOCIAL, _TAXES, _VAT_IN)),
                _n("DZ", "Dettes sur immobilisations et comptes rattachés", *_on_liability(_ASSET_SUPPLIERS)),
                _n("EA", "Autres dettes", *_on_liability(_CLIENTS, _CALLED_CAPITAL, _OTHERS, _LOAN_COSTS)),
                _n("EB", "Produits constatés d'avance", *_on_liability(_DEFERRED, _PREPAID)),
                _f("EC", "Total IV — Dettes", "DS + DT + DU + DV + D1 + DW + DX + DY + DZ + EA + EB", is_total=True),
                _n("ED", "Écarts de conversion passif (total V)", *_on_liability(_FX_LIABILITY, _FX_ASSET)),
                _f("EE", "Total général du passif (I à V)", "DL + DO + DR + EC + ED", is_total=True),
                _n("EG", "Renvoi — Dettes et produits constatés d'avance à moins d'un an"),
                _n("EH", "Renvoi — Concours bancaires courants et soldes créditeurs de banques", _c("5", ex=("519", "52", "58", "59"), per=True), *_on_liability(_OVERDRAFT)),
            ],
            "validation_rules": [
                _check("2051-CONC-RES", "Résultat du bilan (2051 DI) = compte de résultat (2053 HN)", f"abs(DI - {charge}:HN) <= 0.05"),
            ],
        },
        "2052-SD": {
            "layout": "STANDARD_N_N1",
            "columns": ["MONTANT"],
            "summary_zone": "GG",
            "summary_prefix": "Résultat d'exploitation",
            "fields": [
                _f("FA", "Ventes de marchandises — France", "FC - FB"),
                _n("FB", "Ventes de marchandises — Export et livraisons intracommunautaires"),
                _n("FC", "Ventes de marchandises — Total", _c("707", "7097")),
                _f("FD", "Production vendue de biens — France", "FF - FE"),
                _n("FE", "Production vendue de biens — Export et livraisons intracommunautaires"),
                _n("FF", "Production vendue de biens — Total", _c("701", "702", "703", "7091", "7092", "7093")),
                _f("FG", "Production vendue de services — France", "FI - FH"),
                _n("FH", "Production vendue de services — Export et livraisons intracommunautaires"),
                _n("FI", "Production vendue de services — Total", _c("70", ex=("701", "702", "703", "707", "7091", "7092", "7093", "7097"))),
                _f("FJ", "Chiffre d'affaires net — France", "FA + FD + FG"),
                _f("FK", "Chiffre d'affaires net — Export et livraisons intracommunautaires", "FB + FE + FH"),
                _f("FL", "Chiffre d'affaires net — Total", "FC + FF + FI", is_total=True),
                _n("FM", "Production stockée", _c("71")),
                _n("FN", "Production immobilisée", _c("72")),
                _n("FO", "Subventions d'exploitation", _c("74")),
                _n("FP", "Reprises sur amortissements et provisions", _c("78", "79", ex=("786", "787"))),
                _n("F1", "Produits des cessions d'immobilisations incorporelles et corporelles", _c("757"), edition_min=2026, fallback_zone="FQ"),
                _n("FQ", "Autres produits", _c("73", "75", ex=("755", "757"))),
                _f("FR", "Total des produits d'exploitation (I)", "FL + FM + FN + FO + FP + F1 + FQ", is_total=True),
                _n("FS", "Achats de marchandises (y compris droits de douane)", _d("607", "6087", "6097")),
                _n("FT", "Variation de stocks (marchandises)", _d("6037")),
                _n("FU", "Achats de matières premières et autres approvisionnements", _d("601", "602", "6081", "6082", "6091", "6092")),
                _n("FV", "Variation de stocks (matières premières et approvisionnements)", _d("603", ex=("6037",))),
                _n(
                    "FW", "Autres achats et charges externes",
                    _d("60", "61", "62", ex=("601", "602", "603", "607", "6081", "6082", "6087", "6091", "6092", "6097")),
                ),
                _n("FX", "Impôts, taxes et versements assimilés", _d("63")),
                _n("FY", "Salaires et traitements", _d("641", "644")),
                _n("FZ", "Cotisations sociales", _d("64", ex=("641", "644"))),
                _n("GA", "Dotations aux amortissements sur immobilisations", _d("68", ex=("6815", "6816", "6817", "686", "687"))),
                _n("GB", "Dotations aux dépréciations sur immobilisations", _d("6816")),
                _n("GC", "Dotations aux dépréciations sur actif circulant", _d("6817")),
                _n("GD", "Dotations aux provisions pour risques et charges", _d("6815")),
                _n("G1", "Valeurs comptables des immobilisations incorporelles et corporelles cédées", _d("657"), edition_min=2026, fallback_zone="GE"),
                _n("GE", "Autres charges", _d("65", ex=("655", "657"))),
                _f("GF", "Total des charges d'exploitation (II)", "FS + FT + FU + FV + FW + FX + FY + FZ + GA + GB + GC + GD + G1 + GE", is_total=True),
                _f("GG", "1 — Résultat d'exploitation (I - II)", "FR - GF", is_total=True),
                _n("GH", "Opérations en commun — Bénéfice attribué ou perte transférée (III)", _c("755")),
                _n("GI", "Opérations en commun — Perte supportée ou bénéfice transféré (IV)", _d("655")),
                _n("GJ", "Produits financiers de participations", _c("761")),
                _n("GK", "Produits des autres valeurs mobilières et créances de l'actif immobilisé", _c("762")),
                _n("GL", "Autres intérêts et produits assimilés", _c("76", ex=("761", "762", "766", "767"))),
                _n("GM", "Reprises sur dépréciations et provisions financières", _c("786")),
                _n("GN", "Différences positives de change", _c("766")),
                _n("GO", "Produits nets sur cessions de valeurs mobilières de placement", _c("767", ex=("7671",))),
                _n("G2", "Produits des cessions d'immobilisations financières", _c("7671"), edition_min=2026, fallback_zone="GO"),
                _f("GP", "Total des produits financiers (V)", "GJ + GK + GL + GM + GN + GO + G2", is_total=True),
                _n("GQ", "Dotations financières aux amortissements et provisions", _d("686")),
                _n("GR", "Intérêts et charges assimilées", _d("66", ex=("666", "667"))),
                _n("GS", "Différences négatives de change", _d("666")),
                _n("G3", "Valeurs comptables des immobilisations financières cédées", _d("6671"), edition_min=2026, fallback_zone="GT"),
                _n("GT", "Charges nettes sur cessions de valeurs mobilières de placement", _d("667", ex=("6671",))),
                _f("GU", "Total des charges financières (VI)", "GQ + GR + GS + G3 + GT", is_total=True),
                _f("GV", "2 — Résultat financier (V - VI)", "GP - GU", is_total=True),
                _f("GW", "3 — Résultat courant avant impôts (I - II + III - IV + V - VI)", "GG + GH - GI + GV", is_total=True),
            ],
            "validation_rules": [
                _check("2052-REX", "Résultat d'exploitation (GG = FR - GF)", "abs(GG - (FR - GF)) <= 0.05"),
            ],
        },
        "2053-SD": {
            "layout": "STANDARD_N_N1",
            "columns": ["MONTANT"],
            "summary_zone": "HN",
            "summary_prefix": "Résultat net",
            "fields": [
                _n("HA", "Produits exceptionnels sur opérations de gestion", _c("771", "772"), edition_max=2025),
                _n("HB", "Produits exceptionnels sur opérations en capital", _c("77", ex=("771", "772")), edition_max=2025),
                _n("HC", "Reprises sur provisions et transferts de charges exceptionnels", _c("787"), edition_max=2025),
                _n("HD", "Total des produits exceptionnels (VII)", _c("77", "787"), is_total=True),
                _n("HE", "Charges exceptionnelles sur opérations de gestion", _d("671", "672"), edition_max=2025),
                _n("HF", "Charges exceptionnelles sur opérations en capital", _d("67", ex=("671", "672")), edition_max=2025),
                _n("HG", "Dotations exceptionnelles aux amortissements et provisions", _d("687"), edition_max=2025),
                _n("HH", "Total des charges exceptionnelles (VIII)", _d("67", "687"), is_total=True),
                _f("HI", "4 — Résultat exceptionnel (VII - VIII)", "HD - HH", is_total=True),
                _n("HJ", "Participation des salariés aux résultats de l'entreprise (IX)", _d("691")),
                _n("HK", "Impôts sur les bénéfices (X)", _d("69", ex=("691",))),
                _f("HL", "Total des produits (I + III + V + VII)", f"{income}:FR + {income}:GH + {income}:GP + HD", is_total=True),
                _f("HM", "Total des charges (II + IV + VI + VIII + IX + X)", f"{income}:GF + {income}:GI + {income}:GU + HH + HJ + HK", is_total=True),
                _f("HN", "5 — Bénéfice ou perte (total des produits - total des charges)", "HL - HM", is_total=True),
                _n("HP", "Renvoi — Crédit-bail mobilier", _d("6122")),
                _n("HQ", "Renvoi — Crédit-bail immobilier", _d("6125")),
                _n("HX", "Renvoi — Dons faits aux organismes d'intérêt général"),
            ],
            "validation_rules": [
                _check(
                    "2053-NET", "Résultat net (HN) = résultat courant + exceptionnel - participation - impôt",
                    f"abs(HN - ({income}:GW + HI - HJ - HK)) <= 0.05",
                ),
            ],
        },
        "2054-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "ØL",
            "summary_prefix": "Brut à la fin",
            "fields": _fixed_assets_table(),
            "validation_rules": [
                _check("2054-CONC-ACTIF", "Immobilisations brutes : 2054 (ØL) = 2050 (BJ)", f"abs(ØL - {asset}:BJ) <= 0.05"),
            ],
        },
        "2055-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "ØR",
            "summary_prefix": "Amortissements à la fin",
            "fields": _depreciation_table(),
            "validation_rules": [],
        },
        "2056-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "UD",
            "summary_prefix": "Provisions",
            "fields": _provisions_table(),
            "validation_rules": [],
        },
        "2057-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "VT",
            "summary_prefix": "Créances",
            "fields": [
                _f("UL", "Créances rattachées à des participations — montant brut", f"{asset}:BB"),
                _f("UP", "Prêts — montant brut", f"{asset}:BF"),
                _f("UT", "Autres immobilisations financières — montant brut", f"{asset}:BH"),
                _n("VA", "Clients douteux ou litigieux", _d("416", clamp=True)),
                _f("UX", "Autres créances clients", f"{asset}:BX - VA"),
                _n("UY", "Personnel et comptes rattachés", _d("42", clamp=True)),
                _n("UZ", "Sécurité sociale et autres organismes sociaux", _d("43", clamp=True)),
                _n("VM", "État — Impôts sur les bénéfices", _d("444", clamp=True)),
                _n("VB", "État — Taxe sur la valeur ajoutée", *_on_asset(_VAT_IN)),
                _n("VN", "État — Autres impôts, taxes et versements assimilés", _d("447", "448", clamp=True)),
                _n("VP", "État — Divers", _d("441", "442", clamp=True)),
                _n("VC", "Groupe et associés", *_on_asset(_PARTNERS, dict(p=("451", "456"), ex=("4562",)))),
                _f("VR", "Débiteurs divers", f"max(0, {asset}:BZ + {asset}:CB - UY - UZ - VM - VB - VN - VP - VC)"),
                _f("VS", "Charges constatées d'avance", f"{asset}:CH"),
                _f("VT", "Total des créances — montant brut", "UL + UP + UT + VA + UX + UY + UZ + VM + VB + VN + VP + VC + VR + VS", is_total=True),
                _n("VU", "Total des créances — à 1 an au plus"),
                _n("VV", "Total des créances — à plus d'un an"),
                _f("7Y", "Emprunts obligataires convertibles", "2051-SD:DS"),
                _f("7Z", "Autres emprunts obligataires", "2051-SD:DT"),
                _f("VG", "Établissements de crédit — à 1 an maximum à l'origine", "2051-SD:EH"),
                _f("VH", "Établissements de crédit — à plus d'1 an à l'origine", "2051-SD:DU - 2051-SD:EH"),
                _n("VI", "Groupe et associés", *_on_liability(_PARTNERS, dict(p=("451", "456", "457"), ex=("4562",)))),
                _n("8A", "Emprunts et dettes financières divers", _c("16", "17", ex=("161", "163", "164", "1671", "1674", "169"))),
                _f("8B", "Fournisseurs et comptes rattachés", "2051-SD:DX"),
                _n("8C", "Personnel et comptes rattachés", _c("42", clamp=True)),
                _n("8D", "Sécurité sociale et autres organismes sociaux", _c("43", clamp=True)),
                _n("8E", "État — Impôts sur les bénéfices", _c("444", clamp=True)),
                _n("VW", "État — Taxe sur la valeur ajoutée", _c("4455", "4457", "44584", "44587", clamp=True)),
                _n("VQ", "État — Autres impôts, taxes et assimilés", _c("442", "447", "448", clamp=True)),
                _f("8J", "Dettes sur immobilisations et comptes rattachés", "2051-SD:DZ"),
                _f(
                    "8K", "Autres dettes",
                    "max(0, 2051-SD:EC - 2051-SD:DW - 7Y - 7Z - VG - VH - VI - 8A - 8B - 8C - 8D - 8E - VW - VQ - 8J - 8L)",
                ),
                _f("8L", "Produits constatés d'avance", "2051-SD:EB"),
                _f("VY", "Total des dettes — montant brut", "7Y + 7Z + VG + VH + VI + 8A + 8B + 8C + 8D + 8E + VW + VQ + 8J + 8K + 8L", is_total=True),
                _n("VZ", "Total des dettes — à 1 an au plus"),
                _n("VJ", "Renvoi — Emprunts souscrits en cours d'exercice", _c("16", ex=("169",), measure="INCREASE")),
                _n("VK", "Renvoi — Emprunts remboursés en cours d'exercice", _c("16", ex=("169",), measure="DECREASE")),
            ],
            "validation_rules": [],
        },
        "2058-A-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "XN",
            "summary_prefix": "Résultat fiscal",
            "fields": [
                _f("WA", "Bénéfice comptable de l'exercice", f"max(0, {charge}:HN)"),
                _flag(_IR),
                _owner_pay(),
                _f("WB", "Rémunération du travail de l'exploitant ou des associés (IR)", "REM_EXP * IR"),
                _n("WD", "Avantages personnels non déductibles"),
                _n("WE", "Amortissements excédentaires et non déductibles"),
                _n("WF", "Autres charges et dépenses somptuaires"),
                _n("WG", "Taxe sur les véhicules des sociétés (IS)"),
                _n("RA", "Fraction des loyers de crédit-bail immobilier à réintégrer"),
                _f("XE", "Charges non admises — total WD, WE, WF, WG et RA", "WD + WE + WF + WG + RA"),
                _f("WI", "Provisions et charges à payer non déductibles (dont participation des salariés)", f"{charge}:HJ"),
                _n("XX", "Charges à payer liées à des États et territoires non coopératifs"),
                _n("WJ", "Amendes et pénalités"),
                _n("XZ", "Charges financières non déductibles"),
                _f("XW", "Charges non admises — total WI, XX, WJ et XZ", "WI + XX + WJ + XZ"),
                _n("XY", "Réintégrations prévues à l'article 155 du CGI"),
                _f("I7", "Impôt sur les sociétés", f"{charge}:HK"),
                _n("WL", "Quote-part de bénéfices d'une société de personnes ou d'un GIE"),
                _n("L7", "Résultats bénéficiaires visés à l'article 209 B du CGI"),
                _f("K7", "Quote-part — total WL et L7", "WL + L7"),
                _n("I8", "Moins-values nettes à long terme imposées à 15 %, 19 % ou 12,8 %"),
                _n("ZN", "Moins-values nettes à long terme imposées à 0 %"),
                _n("WN", "Plus-values nettes à court terme d'exercices antérieurs"),
                _n("WO", "Plus-values soumises au régime des fusions"),
                _n("XR", "Écarts de valeurs liquidatives sur OPC (réintégration)"),
                _n("WQ", "Réintégrations diverses", source="ADJ.reintegrations_fiscales"),
                _f("WR", "Total I — Réintégrations", "WA + WB + XE + XW + XY + I7 + K7 + I8 + ZN + WN + WO + XR + WQ", is_total=True),
                _f("WS", "Perte comptable de l'exercice", f"max(0, -{charge}:HN)"),
                _n("WT", "Quote-part de pertes d'une société de personnes ou d'un GIE"),
                _n("WU", "Provisions et charges à payer antérieurement taxées"),
                _n("WV", "Plus-values nettes à long terme imposées à 15 % (12,8 % à l'IR)"),
                _n("WH", "Plus-values nettes à long terme imposées à 0 %"),
                _n("WP", "Plus-values nettes à long terme imposées à 19 %"),
                _n("WW", "Plus-values imputées sur les moins-values à long terme antérieures"),
                _n("XB", "Plus-values imputées sur les déficits antérieurs"),
                _n("I6", "Autres plus-values imposées au taux de 19 %"),
                _n("WZ", "Fraction des plus-values à court terme dont l'imposition est différée"),
                _n("XA", "Produits nets des participations (régime mère-fille)"),
                _n("ZX", "Produits de participations déductibles à hauteur de 99 %"),
                _n("ZY", "Investissements et souscriptions réalisés outre-mer"),
                _n("XD", "Majoration d'amortissement"),
                _n("XF", "Abattements sur le bénéfice et exonérations"),
                _n("XS", "Écarts de valeurs liquidatives sur OPC (déduction)"),
                _n("XG", "Déductions diverses", source="ADJ.deductions_fiscales"),
                _f("XH", "Total II — Déductions", "WS + WT + WU + WV + WH + WP + WW + XB + I6 + WZ + XA + ZX + ZY + XD + XF + XS + XG", is_total=True),
                _f("XI", "Résultat fiscal avant imputation des déficits — Bénéfice (I - II)", "max(0, WR - XH)"),
                _f("XJ", "Résultat fiscal avant imputation des déficits — Déficit (II - I)", "max(0, XH - WR)"),
                _n("ZL", "Déficit de l'exercice reporté en arrière"),
                _n("XL_ANT", "Stock de déficits antérieurs (calcul interne)", source="ADJ.deficits_anterieurs", internal=True),
                _f("XL", "Déficits antérieurs imputés sur les résultats de l'exercice", "min(XL_ANT, min(XI, 1000000) + max(0, XI - 1000000) * 0.5)"),
                _f("XN", "Résultat fiscal — Bénéfice", "max(0, XI - XL)", is_total=True),
                _f("XO", "Résultat fiscal — Déficit reportable en avant", "max(0, XJ - ZL)", is_total=True),
            ],
            "validation_rules": [
                _check("2058A-COHERENCE", "Résultat fiscal (XN - XO = XI - XJ - XL + ZL)", "abs((XN - XO) - (XI - XJ - XL + ZL)) <= 0.05"),
            ],
        },
        "2058-B-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "K5",
            "summary_prefix": "Déficits imputés",
            "fields": [
                _n("K4", "Déficits restant à reporter au titre de l'exercice précédent", source="ADJ.deficits_anterieurs"),
                _f("K5", "Déficits imputés (total lignes XB et XL du 2058-A)", "2058-A-SD:XB + 2058-A-SD:XL"),
                _f("K6", "Déficits reportables (K4 - K5)", "max(0, K4 - K5)"),
                _flag(_IR),
                _f("YJ", "Déficit de l'exercice (2058-A ligne XO, IS seulement)", "2058-A-SD:XO * (1 - IR)"),
                _f("YK", "Total des déficits restant à reporter (K6 + YJ)", "K6 + YJ", is_total=True),
                _n("ZT", "Indemnités pour congés à payer — montant déductible"),
                _n("YN", "Provisions et charges à payer non déductibles — dotations de l'exercice"),
                _n("YO", "Provisions et charges à payer non déductibles — reprises sur l'exercice"),
            ],
            "validation_rules": [],
        },
        "2058-C-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "ØB",
            "summary_prefix": "Salaires bruts",
            "fields": [
                _n("ØC", "Report à nouveau figurant au bilan de l'exercice antérieur", _c("11", measure="OPENING")),
                _n("ØD", "Résultat de l'exercice précédent", _c("12", measure="OPENING")),
                _n("ØE", "Prélèvements sur les réserves"),
                _f("ØF", "Total I — Origines", "ØC + ØD + ØE", is_total=True),
                _n("ZB", "Affectation à la réserve légale"),
                _n("ZD", "Affectation aux autres réserves"),
                _n("ZE", "Dividendes"),
                _n("ZF", "Autres répartitions"),
                _n("ZG", "Report à nouveau après affectation"),
                _f("ZH", "Total II — Affectations", "ZB + ZD + ZE + ZF + ZG", is_total=True),
                _n("YQ", "Engagements de crédit-bail mobilier"),
                _n("YR", "Engagements de crédit-bail immobilier"),
                _n("YS", "Effets portés à l'escompte et non échus"),
                _n("YT", "Sous-traitance", _d("611")),
                _n("XQ", "Locations, charges locatives et de copropriété", _d("613", "614")),
                _n("YU", "Personnel extérieur à l'entreprise", _d("621")),
                _n("SS", "Rémunérations d'intermédiaires et honoraires", _d("622")),
                _n("YV", "Rétrocessions d'honoraires, commissions et courtages"),
                _f("ST", "Autres comptes", f"{income}:FW - YT - XQ - YU - SS - YV"),
                _f("ZJ", "Total des autres achats et charges externes (ligne FW du 2052)", "YT + XQ + YU + SS + YV + ST", is_total=True),
                _n("YW", "CFE et CVAE", _d("63511")),
                _f("9Z", "Autres impôts, taxes et versements assimilés", f"{income}:FX - YW"),
                _f("YX", "Total des impôts et taxes (ligne FX du 2052)", "YW + 9Z", is_total=True),
                _n("YY", "Montant de la TVA collectée", _c("44571", measure="INCREASE")),
                _n("YZ", "Montant de la TVA déductible sur biens et services", _d("44566", measure="INCREASE")),
                _n("ØB", "Montant brut des salaires", _d("641")),
            ],
            "validation_rules": [],
        },
        "2059-E-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "OG",
            "summary_prefix": "Valeur ajoutée",
            "fields": _added_value(
                {
                    "headcount": "YP", "sales": "OA", "royalties": "OK", "gains": "OL", "rebilled": "OT", "transfers": "OI", "t1": "OX", "other": "OH", "own_work": "OE",
                    "grants": "OF", "stock_up": "OD", "bad_debts": "XT", "t2": "OM", "purchases": "ON", "stock_down": "OQ",
                    "services": "OR", "rents": "OS", "taxes": "OZ", "other_charges": "OW", "own_work_charges": "OU",
                    "depreciation": "O9", "losses": "OY", "t3": "OJ", "va": "OG", "va_cvae": "SA",
                }
            ),
            "validation_rules": [],
        },
    }


# ---------------------------------------------------------------------------
# BIC à l'impôt sur le revenu (2031 et 2031 bis) : l'imprimé n'a pas de code de case, ceux-ci sont propres à ZLCompta
# ---------------------------------------------------------------------------
def _income_tax_forms() -> Dict[str, dict]:
    return {
        "2031-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "RES_BIC",
            "summary_prefix": "Résultat BIC",
            "fields": [
                _t("DENOM", "Dénomination de l'entreprise", "COMPANY.name"),
                _t("SIREN", "Numéro SIREN", "COMPANY.siren"),
                _n("PROD_TOT", "Produits (calcul interne)", _c("7"), internal=True),
                _n("CHG_TOT", "Charges hors impôt et participation (calcul interne)", _d("6", ex=("69",)), internal=True),
                _n("REINT_TMP", "Réintégrations (calcul interne)", source="ADJ.reintegrations_fiscales", internal=True),
                _n("DED_TMP", "Déductions (calcul interne)", source="ADJ.deductions_fiscales", internal=True),
                _owner_pay(),
                _f("RES_TMP", "Résultat fiscal (calcul interne)", "PROD_TOT - CHG_TOT + REM_EXP + REINT_TMP - DED_TMP", internal=True),
                _f("310", "1. Résultat fiscal — bénéfice (report de 370 du 2033-B ou XN du 2058-A)", "max(0, RES_TMP)"),
                _f("312", "1. Résultat fiscal — déficit (report de 372 du 2033-B ou XO du 2058-A)", "max(0, -RES_TMP)"),
                _n("L2A", "2a. Revenus mobiliers exonérés de l'impôt sur le revenu (à saisir)"),
                _n("L2B", "2b. Quote-part des frais et charges correspondants (à saisir)"),
                _f("L2C", "2c. Revenus nets exonérés (a − b)", "L2A - L2B"),
                _n("L2D", "2d. Revenus mobiliers soumis à l'impôt sur le revenu (à saisir)"),
                _f("L2T", "2. Total c + d", "L2C + L2D"),
                _f("L3B", "3. Total — colonne 1", "310", is_total=True),
                _f("L3D", "3. Total — colonne 2", "312 + L2T", is_total=True),
                _f("L4B", "4. Bénéfice imposable", "max(0, L3B - L3D)", is_total=True),
                _f("L4D", "4. Déficit déductible", "max(0, L3D - L3B)", is_total=True),
                _f("RES_BIC", "Résultat BIC imposable (calcul interne)", "L4B - L4D", internal=True),
                _n("F1", "2031 bis F. Cadeaux de toute nature", source="ADJ.cadeaux_clients"),
                _n("F2", "2031 bis F. Frais de réception, de restaurant et de spectacles", source="ADJ.frais_reception"),
                _n("H1", "2031 bis H. Montant brut des salaires", _d("641")),
            ],
            "validation_rules": [
                _check("2031-BEN-DEF-EXCL", "Bénéfice (ligne 4, col. 1) ou déficit (col. 2), jamais les deux", "L4B == 0 or L4D == 0"),
            ],
        },
    }


# ---------------------------------------------------------------------------
# Impôt sur les sociétés (2065) : l'imprimé n'a aucun code de case, les codes ci-dessous sont propres à ZLCompta
# ---------------------------------------------------------------------------
def _corporate_tax_forms() -> Dict[str, dict]:
    return {
        "2065-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "315",
            "summary_prefix": "IS dû",
            "fields": [
                _t("DENOM", "Dénomination sociale", "COMPANY.name"),
                _t("SIREN", "Numéro SIREN", "COMPANY.siren"),
                _t("ROF", "Référence d'obligation fiscale (ROF)", "COMPANY.rof_is"),
                _n("PROD_TOT", "Produits (calcul interne)", _c("7"), internal=True),
                _n("CHG_TOT", "Charges hors impôt et participation (calcul interne)", _d("6", ex=("69",)), internal=True),
                _n("REINT_TMP", "Réintégrations (calcul interne)", source="ADJ.reintegrations_fiscales", internal=True),
                _n("DED_TMP", "Déductions (calcul interne)", source="ADJ.deductions_fiscales", internal=True),
                _n("DEF_ANT_TMP", "Déficits antérieurs (calcul interne)", source="ADJ.deficits_anterieurs", internal=True),
                _f("RES_FISC_BRUT", "Résultat fiscal brut (calcul interne)", "PROD_TOT - CHG_TOT + REINT_TMP - DED_TMP", internal=True),
                _f(
                    "DEF_IMP_TMP", "Déficits imputés (calcul interne)",
                    "min(DEF_ANT_TMP, min(max(0, RES_FISC_BRUT), 1000000) + max(0, RES_FISC_BRUT - 1000000) * 0.5)", internal=True,
                ),
                _f("RES_FISC_NET", "Résultat fiscal net (calcul interne)", "RES_FISC_BRUT - DEF_IMP_TMP", internal=True),
                _n("PLAF_RED", "Plafond du taux réduit, 0 sans droit à ce taux (calcul interne)", source="ADJ.plafond_taux_reduit", internal=True),
                _f("302", "Bénéfice imposable au taux réduit (15 %, 42 500 € au plus pour douze mois)", "min(PLAF_RED, max(0, RES_FISC_NET))"),
                _f("300", "Bénéfice imposable au taux normal (25 %)", "max(0, RES_FISC_NET - 302)"),
                _f("304", "Déficit de l'exercice", "max(0, -RES_FISC_NET)"),
                _n("308", "Résultat net de cession ou concession de brevets (10 %)"),
                _n("312", "Plus-values nettes à long terme imposables à 15 %"),
                _f("315", "Impôt sur les sociétés calculé (15 % + 25 %)", "round(302 * 0.15 + 300 * 0.25, 2)", is_total=True),
                _n("320", "Crédits d'impôt imputables (CIR, CII, mécénat)", source="ADJ.credits_impot"),
            ],
            "validation_rules": [
                _check("2065-IS-COHERENCE", "Calcul de l'IS (315 = 15 % de 302 + 25 % de 300)", "abs(315 - round(302 * 0.15 + 300 * 0.25, 2)) <= 0.05"),
                _check("2065-BEN-DEF-EXCL", "Bénéfice (300 + 302) ou déficit (304), jamais les deux", "(300 + 302) == 0 or 304 == 0"),
            ],
        },
        "2065-bis-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "H2",
            "summary_prefix": "Rémunérations",
            "fields": [
                _n("H1", "Montant global brut des distributions (dividendes)", source="ADJ.dividendes"),
                _flag(_RN),
                _n("SAL_BRUT", "Salaires bruts (calcul interne)", _d("641"), internal=True),
                _f("H2", "Montant brut des salaires (cadre J, réel simplifié seulement)", "SAL_BRUT * (1 - RN)"),
                _n("I1", "Frais de réception et de restaurant (2067-SD)", source="ADJ.frais_reception"),
                _n("I2", "Cadeaux de toute nature (2067-SD)", source="ADJ.cadeaux_clients"),
                _t("J1", "Nom et adresse de l'expert-comptable", "COMPANY.accountant_name"),
            ],
            "validation_rules": [],
        },
    }


# ---------------------------------------------------------------------------
# Bénéfices non commerciaux (2035)
# ---------------------------------------------------------------------------
_PROVISION_CHARGES = ("6815", "6816", "6817", "686", "6872", "6873", "6874", "6875", "6876")


def _professional_forms() -> Dict[str, dict]:
    disposals = ("757", "775", "657", "675")
    # Seuls les amortissements vont ligne 41 (notice, renvoi 20) : une provision n'est pas une dépense payée
    return {
        "2035-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "RES_BNC",
            "summary_prefix": "Résultat BNC",
            "fields": [
                _t("DENOM", "Nom ou dénomination", "COMPANY.name"),
                _t("SIREN", "Numéro SIREN", "COMPANY.siren"),
                _n("IMMO_BRUT", "Immobilisations — prix d'achat", _d("2", ex=("28", "29"))),
                _n("AMORT_CUM", "Amortissements cumulés", _c("28")),
                _n("AMORT_EXO", "Amortissements de l'année", _d("68", ex=_PROVISION_CHARGES)),
                _f("RES_BNC", "Résultat fiscal (bénéfice + / déficit -)", "2035-B-SD:CP - 2035-B-SD:CR", is_total=True),
            ],
            "validation_rules": [
                _check("2035-CONC-RES", "Résultat 2035 = 2035-B (CP - CR)", "abs(RES_BNC - (2035-B-SD:CP - 2035-B-SD:CR)) <= 0.05"),
            ],
        },
        "2035-A-SD": {
            "layout": "STANDARD_N_N1",
            "columns": ["MONTANT"],
            "summary_zone": "AG",
            "summary_prefix": "Recettes",
            "fields": [
                _n("AA", "Recettes encaissées y compris les remboursements de frais (ligne 1)", _c("70", ex=("709",))),
                _n("AB", "Débours payés pour le compte des clients, s'ils sont compris dans la ligne 1 (ligne 2, à saisir)"),
                _n("AC", "Honoraires rétrocédés (ligne 3)", _d("709", clamp=True)),
                _f("AD", "Montant net des recettes (ligne 4)", "AA - AB - AC"),
                _n("AE", "Produits financiers (ligne 5)", _c("76")),
                _n("AF", "Gains divers (ligne 6)", _c("71", "72", "73", "74", "75", "77", "79", ex=("757", "775"))),
                _f("AG", "Total des recettes (ligne 7)", "AD + AE + AF", is_total=True),
                _n("BA", "Achats (ligne 8)", _d("60", ex=("606",))),
                _n("BB", "Salaires nets et avantages en nature (ligne 9)", _d("641")),
                _n("BC", "Charges sociales sur salaires (ligne 10)", _d("64", ex=("641", "644", "646"))),
                _n("BD", "Taxe sur la valeur ajoutée (ligne 11)"),
                _n("JY", "Contribution économique territoriale (ligne 12)", _d("63511")),
                _n("BS", "Autres impôts (ligne 13)", _d("63", ex=("63511",))),
                _n("BV", "Contribution sociale généralisée déductible (ligne 14)"),
                _n("BF", "Loyer et charges locatives (ligne 15)", _d("613", "614", ex=("6135",))),
                _n("BG", "Location de matériel et de mobilier (ligne 16)", _d("612", "6135")),
                _n("BH", "Total travaux, fournitures et services extérieurs (lignes 17 à 22)", _d("606", "611", "615", "616", "617", "621", "622", ex=("6064",))),
                _n("BJ", "Total transport et déplacements (lignes 23 et 24)", _d("624", "625", ex=("6257",))),
                _n("BK", "Charges sociales personnelles (ligne 25)", _d("646")),
                _n(
                    "BM", "Total frais divers de gestion (lignes 26 à 30)",
                    _d("61", "62", ex=("611", "612", "613", "614", "615", "616", "617", "621", "622", "624", "625", "627")), _d("6064", "6257"),
                ),
                _n("BN", "Frais financiers (ligne 31)", _d("627", "66")),
                _n("BP", "Pertes diverses (ligne 32)", _d("65", "67", ex=("657", "675"))),
                _f("BR", "Total des dépenses professionnelles (ligne 33)", "BA + BB + BC + BD + JY + BS + BV + BF + BG + BH + BJ + BK + BM + BN + BP", is_total=True),
                _n("DA", "Montant des immobilisations", _d("2", ex=("28", "29"))),
                _n("AP", "Nombre de salariés", source="ADJ.effectif_moyen"),
            ],
            "validation_rules": [
                _check(
                    "2035A-COHERENCE", "Excédent ou insuffisance : 2035-B (CA - CF) = 2035-A (AG - BR)",
                    "abs((2035-B-SD:CA - 2035-B-SD:CF) - (AG - BR)) <= 0.05",
                ),
            ],
        },
        "2035-B-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "CP",
            "summary_prefix": "Bénéfice",
            "fields": [
                _f("CA", "Excédent (ligne 34)", "max(0, 2035-A-SD:AG - 2035-A-SD:BR)"),
                _n("CB", "Plus-values à court terme (ligne 35)", _c(*disposals, clamp=True)),
                _n("CC", "Divers à réintégrer (ligne 36)", source="ADJ.reintegrations_fiscales"),
                _n("CD", "Bénéfice de société civile de moyens (ligne 37)"),
                _f("CE", "Total (lignes 34 à 37)", "CA + CB + CC + CD", is_total=True),
                _f("CF", "Insuffisance (ligne 39)", "max(0, 2035-A-SD:BR - 2035-A-SD:AG)"),
                _n("CG", "Frais d'établissement (ligne 40)"),
                _n("CH", "Dotation aux amortissements (ligne 41)", _d("68", ex=_PROVISION_CHARGES)),
                _n("CK", "Moins-values à court terme (ligne 42)", _d(*disposals, clamp=True)),
                _n("CL", "Divers à déduire (ligne 43)", source="ADJ.deductions_fiscales"),
                _n("CM", "Déficit de société civile de moyens (ligne 44)"),
                _f("CN", "Total (lignes 39 à 44)", "CF + CG + CH + CK + CL + CM", is_total=True),
                _f("CP", "Bénéfice (ligne 46)", "max(0, CE - CN)", is_total=True),
                _f("CR", "Déficit (ligne 47)", "max(0, CN - CE)", is_total=True),
                _n("CX", "Montant de la TVA afférente aux recettes brutes", _c("44571", measure="INCREASE")),
                _n("CY", "Montant de la TVA afférente aux achats", _d("44566", measure="INCREASE")),
            ],
            "validation_rules": [
                _check("2035B-RES-COHERENCE", "Résultat fiscal (CP - CR = CE - CN)", "abs((CP - CR) - (CE - CN)) <= 0.05"),
            ],
        },
        "2035-E-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "EX",
            "summary_prefix": "Valeur ajoutée",
            "fields": [
                _f("EF", "Montant net des honoraires ou recettes", "2035-A-SD:AD"),
                _f("EG", "Gains divers", "2035-A-SD:AF"),
                _n("EH", "TVA déductible afférente aux dépenses"),
                _n("EN", "Plus-values de cession rattachées à une activité normale et courante"),
                _f("EI", "Total 1 — Recettes", "EF + EG + EH + EN", is_total=True),
                _f("EJ", "Achats", "2035-A-SD:BA"),
                _n("EK", "Variation de stock"),
                _f("EL", "Services extérieurs, à l'exception des loyers et redevances", "2035-A-SD:BH"),
                _f("EM", "Loyers et redevances", "2035-A-SD:BF + 2035-A-SD:BG"),
                _f("EO", "Frais de transport et de déplacement", "2035-A-SD:BJ"),
                _f("EP", "Frais divers de gestion", "2035-A-SD:BM"),
                _n("EQ", "TVA incluse dans les recettes"),
                _n("ER", "Taxes sur le chiffre d'affaires et assimilées"),
                _n("EU", "Dotations aux amortissements des biens donnés en location de plus de 6 mois"),
                _n("EV", "Moins-values de cession rattachées à une activité normale et courante"),
                _f("EW", "Total 2 — Dépenses", "EJ + EK + EL + EM + EO + EP + EQ + ER + EU + EV", is_total=True),
                _f("EX", "Valeur ajoutée (total 1 - total 2)", "EI - EW", is_total=True),
                _f("JU", "Valeur ajoutée assujettie à la CVAE", "max(0, EX)"),
            ],
            "validation_rules": [_check("2035E-VA-COHERENCE", "Valeur ajoutée (EX = EI - EW)", "abs(EX - (EI - EW)) <= 0.05")],
        },
    }


# ---------------------------------------------------------------------------
# Sociétés immobilières non soumises à l'IS (2072-S et 2072-C). « ARn » est la ligne n de l'annexe 1 du 2072-S.
# ---------------------------------------------------------------------------
def _property_forms() -> Dict[str, dict]:
    a1 = "2072-S-A1-SD"
    return {
        "2072-S-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "R5",
            "summary_prefix": "Revenu foncier net",
            "fields": [
                _t("DENOM", "Dénomination de la société", "COMPANY.name"),
                _t("SIREN", "Numéro SIREN", "COMPANY.siren"),
                _f("R1", "Revenus bruts", f"{a1}:AR5 + {a1}:AR19 - {a1}:AR20 + {a1}:AR22"),
                _f("R2", "Paiements sur travaux (compris dans R3)", f"{a1}:AR9"),
                _f("R3", "Frais et charges autres qu'intérêts d'emprunts", f"{a1}:AR16"),
                _f("R4", "Intérêts d'emprunts", f"{a1}:AR17"),
                _f("R5", "Revenu net (+) ou déficit net (-)", f"{a1}:AR23", is_total=True),
                _n("R6", "Produits financiers réalisés par la société", _c("76")),
                _n("R7", "Produits exceptionnels (plus-values de cession)"),
                _n("R8", "Charges exceptionnelles (moins-values de cession)"),
            ],
            "validation_rules": [
                _check("2072S-CONC-A1", "Revenu net 2072-S (R5 = R1 - R3 - R4)", "abs(R5 - (R1 - R3 - R4)) <= 0.05"),
            ],
        },
        "2072-S-A1-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "AR23",
            "summary_prefix": "Revenu des immeubles",
            "fields": [
                _n("AR1", "Ligne 1 — Loyers et fermages encaissés", _c("70", "752", ex=("708",))),
                _n("AR2", "Ligne 2 — Dépenses mises par convention à la charge des locataires", _c("708")),
                _n("AR3", "Ligne 3 — Recettes brutes diverses, subventions, indemnités d'assurance", _c("74", "758", "77", ex=("775",))),
                _n("AR4", "Ligne 4 — Recettes des biens dont la société se réserve la jouissance"),
                _f("AR5", "Ligne 5 — Total des recettes", "AR1 + AR2 + AR3 + AR4", is_total=True),
                _n("AR6", "Ligne 6 — Frais d'administration et de gestion", _d("621", "622", "64")),
                _n("AR7", "Ligne 7 — Autres frais de gestion (20 € par local)", source="ADJ.forfait_gestion_sci"),
                _n("AR8", "Ligne 8 — Primes d'assurance", _d("616")),
                _n("AR9", "Ligne 9 — Dépenses de réparation, d'entretien et d'amélioration", _d("615")),
                _n("AR10", "Ligne 10 — Charges récupérables non récupérées au départ du locataire", _d("606")),
                _n("AR11", "Ligne 11 — Indemnités d'éviction, frais de relogement"),
                _n("AR12", "Ligne 12 — Impositions", _d("635")),
                _n("AR13", "Ligne 13 — Provisions pour charges de copropriété payées", _d("614")),
                _n("AR14", "Ligne 14 — Régularisation des provisions pour charges de copropriété"),
                _n("AR15", "Ligne 15 — Déduction spécifique"),
                _f("AR16", "Ligne 16 — Total des déductions, frais et charges", "AR6 + AR7 + AR8 + AR9 + AR10 + AR11 + AR12 + AR13 - AR14 + AR15", is_total=True),
                _n("AR17", "Ligne 17 — Intérêts des emprunts et frais d'emprunt", _d("661", "6272")),
                _f("AR18", "Ligne 18 — Revenu ou déficit de l'immeuble (5 - 16 - 17)", "AR5 - AR16 - AR17"),
                _n("AR19", "Ligne 19 — Réintégration du supplément de déduction"),
                _n("AR20", "Ligne 20 — Rémunérations et avantages en nature attribués aux associés"),
                _f("AR21", "Ligne 21 — Revenu net ou déficit (18 + 19 - 20)", "AR18 + AR19 - AR20"),
                _n("AR22", "Ligne 22 — Parts détenues dans d'autres sociétés immobilières"),
                _f("AR23", "Ligne 23 — Revenu net ou déficit à répartir entre les associés", "AR21 + AR22", is_total=True),
            ],
            "validation_rules": [
                _check("2072A1-NET-COHERENCE", "Revenu de l'immeuble (ligne 18 = 5 - 16 - 17)", "abs(AR18 - (AR5 - AR16 - AR17)) <= 0.05"),
            ],
        },
        "2072-S-A2-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "A2_NET",
            "summary_prefix": "Quote-part de l'associé",
            "fields": [
                _t("ASSOC_NOM", "Associé principal", "COMPANY.owner_summary"),
                _n("ASSOC_PCT", "Quote-part de détention (%)", source="COMPANY.owner_pct"),
                _f("A2_BRUT", "Ligne A — Quote-part des revenus bruts", "round(2072-S-SD:R1 * ASSOC_PCT / 100, 2)"),
                _f("A2_CHARGES", "Ligne B — Quote-part des frais et charges déductibles", "round(2072-S-SD:R3 * ASSOC_PCT / 100, 2)"),
                _f("A2_INTERETS", "Ligne D — Quote-part des intérêts d'emprunt", "round(2072-S-SD:R4 * ASSOC_PCT / 100, 2)"),
                _f("A2_NET", "Ligne E — Quote-part du revenu net ou déficit (A - B - D)", "A2_BRUT - A2_CHARGES - A2_INTERETS", is_total=True),
            ],
            "validation_rules": [
                _check("2072A2-PCT-VALID", "Pourcentage de détention entre 0 et 100 %", "ASSOC_PCT >= 0 and ASSOC_PCT <= 100"),
            ],
        },
        "2072-C-SD": {
            "layout": "STANDARD",
            "columns": ["MONTANT"],
            "summary_zone": "C5",
            "summary_prefix": "Revenu foncier net",
            "fields": [
                _f("C1", "Revenus fonciers — Revenus bruts", "2072-S-SD:R1"),
                _f("C6", "Revenus fonciers — Paiements sur travaux (compris dans C2)", "2072-S-SD:R2"),
                _f("C2", "Revenus fonciers — Frais et charges autres qu'intérêts", "2072-S-SD:R3"),
                _f("C3", "Revenus fonciers — Intérêts d'emprunts", "2072-S-SD:R4"),
                _f("C5", "Revenus fonciers — Revenu net (+) ou déficit net (-)", "C1 - C2 - C3", is_total=True),
                _n("RE01", "Associés IS ou BIC — Revenus des immeubles", _c("70", "752")),
                _n("RE02", "Associés IS ou BIC — Autres produits de gestion courante", _c("71", "72", "73", "74", "75", "78", "79", ex=("752", "757", "786", "787"))),
                _f("RE03", "Associés IS ou BIC — Total des produits d'exploitation", "RE01 + RE02", is_total=True),
                _n("RE04", "Associés IS ou BIC — Achats et autres charges externes", _d("60", "61", "62")),
                _n("RE05", "Associés IS ou BIC — Impôts, taxes et versements assimilés", _d("63")),
                _n("RE06", "Associés IS ou BIC — Charges de personnel", _d("64")),
                _n("RE07", "Associés IS ou BIC — Autres charges de gestion courante", _d("65", ex=("657",))),
                _n("RE08", "Associés IS ou BIC — Dotations aux amortissements et aux provisions", _d("68", ex=("686", "687"))),
                _f("RE09", "Associés IS ou BIC — Total des charges d'exploitation", "RE04 + RE05 + RE06 + RE07 + RE08", is_total=True),
                _f("RE10", "Associés IS ou BIC — Résultat d'exploitation", "RE03 - RE09", is_total=True),
                _n("RE11", "Associés IS ou BIC — Produits des valeurs mobilières et participations", _c("761", "762", "767")),
                _n("RE12", "Associés IS ou BIC — Autres produits financiers", _c("76", "786", ex=("761", "762", "767"))),
                _f("RE13", "Associés IS ou BIC — Total des produits financiers", "RE11 + RE12"),
                _n("RE14", "Associés IS ou BIC — Charges d'intérêts", _d("661")),
                _n("RE15", "Associés IS ou BIC — Autres charges financières", _d("66", "686", ex=("661",))),
                _f("RE16", "Associés IS ou BIC — Total des charges financières", "RE14 + RE15"),
                _f("RE17", "Associés IS ou BIC — Résultat financier", "RE13 - RE16", is_total=True),
                _n("RE18", "Associés IS ou BIC — Produits de cession d'éléments d'actif", _c("757", "775")),
                _n("RE19", "Associés IS ou BIC — Autres produits exceptionnels", _c("77", "787", ex=("775",))),
                _f("RE20", "Associés IS ou BIC — Total des produits exceptionnels", "RE18 + RE19"),
                _n("RE21", "Associés IS ou BIC — Valeurs comptables des éléments cédés", _d("657", "675")),
                _n("RE22", "Associés IS ou BIC — Autres charges exceptionnelles", _d("67", "687", ex=("675",))),
                _f("RE23", "Associés IS ou BIC — Total des charges exceptionnelles", "RE21 + RE22"),
                _f("RE24", "Associés IS ou BIC — Résultat exceptionnel", "RE20 - RE23", is_total=True),
                _f("RE25", "Associés IS ou BIC — Résultat comptable", "RE10 + RE17 + RE24", is_total=True),
                _n("RE28", "Associés IS ou BIC — Réintégrations diverses", source="ADJ.reintegrations_fiscales"),
                _f("RE29", "Associés IS ou BIC — Total des réintégrations", "RE28"),
                _n("RE33", "Associés IS ou BIC — Déductions diverses", source="ADJ.deductions_fiscales"),
                _f("RE34", "Associés IS ou BIC — Total des déductions", "RE33"),
                _f("RE35", "Associés IS ou BIC — Résultat fiscal de la société", "RE25 + RE29 - RE34", is_total=True),
            ],
            "validation_rules": [_check("2072C-COHERENCE", "Revenu net 2072-C (C5 = C1 - C2 - C3)", "abs(C5 - (C1 - C2 - C3)) <= 0.05")],
        },
    }


@lru_cache(maxsize=1)
def _official_forms_bytes() -> bytes:
    forms = {**_simplified_forms(), **_normal_forms(), **_income_tax_forms(), **_corporate_tax_forms(), **_professional_forms(), **_property_forms()}
    for schema in forms.values():
        schema["revision"] = SCHEMA_REVISION
    return pickle.dumps(forms)


def build_default_tables_schema() -> Dict[str, dict]:
    """
    Tableaux officiels, communs à tous les millésimes. Le référentiel comptable ne change pas les cases : les comptes
    propres au PCG 2014 (675, 775, 79) et au PCG 2025 (657, 757, 6671, 7671) sont tous affectés, chacun à sa case.
    """
    return pickle.loads(_official_forms_bytes())  # copie neuve à chaque appel, plus rapide que deepcopy


SCHEMA_PACK_FORMS: Dict[str, list] = {
    "2033": ["2033-A-SD", "2033-B-SD", "2033-C-SD", "2033-D-SD", "2033-E-SD", "2033-F-SD", "2033-G-SD"],
    "2050_2059": [
        "2050-SD", "2051-SD", "2052-SD", "2053-SD", "2054-SD", "2055-SD", "2056-SD", "2057-SD",
        "2058-A-SD", "2058-B-SD", "2058-C-SD", "2059-E-SD",
    ],
    "2031": ["2031-SD"],
    "2065": ["2065-SD", "2065-bis-SD"],
    "2035": ["2035-SD", "2035-A-SD", "2035-B-SD", "2035-E-SD"],
    "2072": ["2072-S-SD", "2072-S-A1-SD", "2072-S-A2-SD", "2072-C-SD"],
}


def build_modular_schema_packs() -> Dict[str, Dict[str, dict]]:
    """Découpe `build_default_tables_schema` en 6 fichiers modulaires : `2033`, `2050_2059`, `2031`, `2065`, `2035`, `2072`."""
    full = build_default_tables_schema()
    return {pack: {fc: full[fc] for fc in codes if fc in full} for pack, codes in SCHEMA_PACK_FORMS.items()}


def refresh_outdated_forms(tables_schema: Dict[str, dict]) -> Dict[str, dict]:
    """
    Remplace, en mémoire, les tableaux officiels enregistrés avant la révision courante : leurs cases ne correspondent pas
    à l'imprimé. Le fichier sur disque n'est pas modifié.
    """
    if not isinstance(tables_schema, dict):
        return tables_schema
    official = build_default_tables_schema()
    for code in list(tables_schema):
        schema = tables_schema[code]
        if code in official and int((schema or {}).get("revision") or 0) < SCHEMA_REVISION:
            tables_schema[code] = official[code]
    return tables_schema


def schema_for_edition(tables_schema: Dict[str, dict], edition: int) -> Dict[str, dict]:
    """Tableaux tels qu'imprimés dans une édition : une case absente disparaît et cède ses comptes à `fallback_zone`."""
    result: Dict[str, dict] = {}
    for code, schema in tables_schema.items():
        fields = schema.get("fields", [])
        missing = [f for f in fields if edition < f.get("edition_min", edition) or edition > f.get("edition_max", edition)]
        if not missing:
            result[code] = schema
            continue
        gone = {f["zone_code"] for f in missing}
        moved: Dict[str, List[dict]] = {}
        for field in missing:
            if field.get("fallback_zone"):
                moved.setdefault(field["fallback_zone"], []).extend(field.get("pcg_rules", []))
        kept = []
        for field in fields:
            zone = field["zone_code"]
            if zone in gone:
                kept.append({**field, "pcg_rules": [], "internal": True})  # reste à zéro pour les formules qui la citent
            elif zone in moved:
                kept.append({**field, "pcg_rules": field.get("pcg_rules", []) + moved[zone]})
            elif zone.endswith("_NET") and zone[:-4] in gone:
                kept.append({**field, "internal": True})
            else:
                kept.append(field)
        result[code] = {**schema, "fields": kept}
    return result
