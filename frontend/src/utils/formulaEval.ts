import { EdiFormUi, EdiValidationItem } from '../types'

/**
 * Évaluateur arithmétique sécurisé (sans eval / new Function) pour le recalcul temps réel
 * côté navigateur des champs `COMPUTED` lorsque l'utilisateur surcharge une case manuellement.
 */
type Token =
  | { type: 'NUM'; value: number }
  | { type: 'ID'; value: string }
  | { type: 'OP'; value: string }
  | { type: 'LPAREN' }
  | { type: 'RPAREN' }
  | { type: 'COMMA' }

function tokenize(expr: string): Token[] {
  const tokens: Token[] = []
  let i = 0
  while (i < expr.length) {
    const ch = expr[i]
    if (/\s/.test(ch)) {
      i++
      continue
    }
    if (ch === '(') {
      tokens.push({ type: 'LPAREN' })
      i++
      continue
    }
    if (ch === ')') {
      tokens.push({ type: 'RPAREN' })
      i++
      continue
    }
    if (ch === ',') {
      tokens.push({ type: 'COMMA' })
      i++
      continue
    }
    if ('+-*/'.includes(ch)) {
      tokens.push({ type: 'OP', value: ch })
      i++
      continue
    }
    if (/[0-9.]/.test(ch)) {
      let j = i
      while (j < expr.length && /[0-9.]/.test(expr[j])) j++
      tokens.push({ type: 'NUM', value: parseFloat(expr.slice(i, j)) || 0 })
      i = j
      continue
    }
    if (/[A-Za-z_]/.test(ch)) {
      let j = i
      while (j < expr.length && /[A-Za-z0-9_]/.test(expr[j])) j++
      tokens.push({ type: 'ID', value: expr.slice(i, j) })
      i = j
      continue
    }
    i++
  }
  return tokens
}

function evalSafeArithmetic(expr: string, env: Record<string, number>): number | null {
  const tokens = tokenize(expr)
  let pos = 0

  const peek = () => tokens[pos]
  const consume = () => tokens[pos++]

  function parseExpr(): number {
    let left = parseTerm()
    while (peek()?.type === 'OP' && (peek() as any).value in { '+': 1, '-': 1 }) {
      const op = (consume() as any).value
      const right = parseTerm()
      left = op === '+' ? left + right : left - right
    }
    return left
  }

  function parseTerm(): number {
    let left = parseUnary()
    while (peek()?.type === 'OP' && (peek() as any).value in { '*': 1, '/': 1 }) {
      const op = (consume() as any).value
      const right = parseUnary()
      left = op === '*' ? left * right : Math.abs(right) < 1e-12 ? 0 : left / right
    }
    return left
  }

  function parseUnary(): number {
    if (peek()?.type === 'OP' && (peek() as any).value === '+') {
      consume()
      return parseUnary()
    }
    if (peek()?.type === 'OP' && (peek() as any).value === '-') {
      consume()
      return -parseUnary()
    }
    return parsePrimary()
  }

  function parsePrimary(): number {
    const t = peek()
    if (!t) return 0
    if (t.type === 'NUM') {
      consume()
      return t.value
    }
    if (t.type === 'ID') {
      consume()
      if (peek()?.type === 'LPAREN') {
        consume() // (
        const args: number[] = []
        if (peek()?.type !== 'RPAREN') {
          args.push(parseExpr())
          while (peek()?.type === 'COMMA') {
            consume()
            args.push(parseExpr())
          }
        }
        if (peek()?.type === 'RPAREN') consume()
        if (t.value === 'abs') return Math.abs(args[0] ?? 0)
        if (t.value === 'min') return Math.min(...(args.length ? args : [0]))
        if (t.value === 'max') return Math.max(...(args.length ? args : [0]))
        if (t.value === 'round') {
          const digits = args[1] ?? 0
          const factor = Math.pow(10, digits)
          return Math.round((args[0] ?? 0) * factor) / factor
        }
        return 0
      }
      return env[t.value] ?? 0
    }
    if (t.type === 'LPAREN') {
      consume()
      const val = parseExpr()
      if (peek()?.type === 'RPAREN') consume()
      return val
    }
    return 0
  }

  try {
    const res = parseExpr()
    return Number.isFinite(res) ? Math.round(res * 100) / 100 : null
  } catch {
    return null
  }
}

const CROSS_REF_RE = /(?<![A-Za-z0-9_])([A-Za-z0-9][A-Za-z0-9_-]*:[A-Za-z0-9_]+)(?![A-Za-z0-9_])/g

/**
 * Recalcule en temps réel toutes les cases (NUMERIC surchargées + COMPUTED intra/inter-formulaires)
 * sur l'ensemble des formulaires affichés.
 */
export function recomputeFormsRealtime(
  formsUi: EdiFormUi[],
  overrides: Record<string, Record<string, number | string>>
): EdiFormUi[] {
  const vals: Record<string, Record<string, number>> = {}
  const texts: Record<string, Record<string, string>> = {}
  const knownZones: Record<string, Set<string>> = {}
  const pending: { formCode: string; zoneCode: string; formula: string }[] = []

  for (const form of formsUi) {
    vals[form.form_code] = {}
    texts[form.form_code] = {}
    knownZones[form.form_code] = new Set()
    const formOv = overrides[form.form_code] || {}

    for (const fld of form.fields) {
      if (fld.type !== 'TEXT') knownZones[form.form_code].add(fld.zone_code)
      const hasOv = formOv[fld.zone_code] !== undefined && formOv[fld.zone_code] !== ''

      if (fld.type === 'TEXT') {
        texts[form.form_code][fld.zone_code] = hasOv ? String(formOv[fld.zone_code]) : String(fld.base_value ?? '')
      } else if (fld.type === 'NUMERIC') {
        const num = hasOv ? Number(formOv[fld.zone_code]) : Number(fld.base_value ?? 0)
        vals[form.form_code][fld.zone_code] = Number.isFinite(num) ? Math.round(num * 100) / 100 : 0
      } else if (fld.type === 'COMPUTED') {
        if (hasOv) {
          const num = Number(formOv[fld.zone_code])
          vals[form.form_code][fld.zone_code] = Number.isFinite(num) ? Math.round(num * 100) / 100 : 0
        } else if (fld.formula) {
          pending.push({ formCode: form.form_code, zoneCode: fld.zone_code, formula: fld.formula })
        } else {
          vals[form.form_code][fld.zone_code] = Number(fld.base_value ?? 0)
        }
      }
    }
  }

  let remaining = [...pending]
  for (let pass = 0; pass < pending.length + 3 && remaining.length > 0; pass++) {
    const nextRemaining: typeof remaining = []
    for (const item of remaining) {
      const env: Record<string, number> = {}
      let idx = 0
      let unresolved = false

      let expr = item.formula.replace(CROSS_REF_RE, (_m, token: string) => {
        const [tf, tz] = token.split(':')
        if (vals[tf] && vals[tf][tz] !== undefined) {
          const sym = `__Z_${idx++}__`
          env[sym] = vals[tf][tz]
          return sym
        }
        unresolved = true
        return token
      })

      if (!unresolved) {
        const localList = Array.from(knownZones[item.formCode] || []).sort((a, b) => b.length - a.length)
        for (const z of localList) {
          if (['abs', 'min', 'max', 'round'].includes(z)) continue
          const escaped = z.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
          const pat = new RegExp(`(?<![A-Za-z0-9_.])` + escaped + `(?![A-Za-z0-9_.])`, 'g')
          if (pat.test(expr)) {
            if (vals[item.formCode][z] === undefined) {
              unresolved = true
              break
            }
            const sym = `__Z_${idx++}__`
            env[sym] = vals[item.formCode][z]
            expr = expr.replace(pat, sym)
          }
        }
      }

      if (unresolved) {
        nextRemaining.push(item)
      } else {
        const computed = evalSafeArithmetic(expr, env)
        vals[item.formCode][item.zoneCode] = computed ?? 0
      }
    }
    remaining = nextRemaining
  }

  return formsUi.map((form) => {
    const formOv = overrides[form.form_code] || {}
    return {
      ...form,
      fields: form.fields.map((fld) => {
        const hasOv = formOv[fld.zone_code] !== undefined && formOv[fld.zone_code] !== ''
        const effVal =
          fld.type === 'TEXT'
            ? texts[form.form_code][fld.zone_code] ?? ''
            : vals[form.form_code][fld.zone_code] ?? Number(fld.effective_value ?? 0)
        return {
          ...fld,
          effective_value: effVal,
          is_overridden: hasOv,
        }
      }),
    }
  })
}

/**
 * Extrait la cible `(formCode, zoneCode)` d'une erreur ou avertissement pour le lien direct.
 */
export function resolveValidationTarget(
  item: EdiValidationItem,
  formsUi: EdiFormUi[]
): { formCode: string; zoneCode: string | null } {
  const defaultForm = item.form && formsUi.some((f) => f.form_code === item.form)
    ? item.form
    : formsUi[0]?.form_code || ''

  if (!defaultForm) return { formCode: '', zoneCode: null }

  const formObj = formsUi.find((f) => f.form_code === defaultForm)
  const hay = `${item.expression || ''} ${item.field || ''} ${item.label || ''} ${item.message || ''}`

  if (formObj) {
    const visibleCodes = formObj.fields
      .filter((f) => !f.internal)
      .map((f) => f.zone_code)
      .sort((a, b) => b.length - a.length)

    for (const z of visibleCodes) {
      const escaped = z.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
      const re = new RegExp(`(?<![A-Za-z0-9_])${escaped}(?![A-Za-z0-9_])`)
      if (re.test(hay)) {
        return { formCode: defaultForm, zoneCode: z }
      }
    }
  }
  return { formCode: defaultForm, zoneCode: null }
}
