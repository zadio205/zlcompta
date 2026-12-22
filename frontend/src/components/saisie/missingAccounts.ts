import { api } from '../../api/client'
import { Account } from '../../types'

/**
 * Comptes saisis mais absents du plan : propose de les créer. Renvoie false si l'utilisateur préfère corriger.
 * Le libellé proposé reprend celui du compte le plus proche (607100 → « Achats de marchandises »).
 */
export async function createMissingAccounts(companyId: number, accounts: Account[], numbers: string[]): Promise<boolean> {
  const known = new Set(accounts.map((a) => a.number))
  const missing = Array.from(new Set(numbers.map((n) => n.trim()).filter((n) => n && !known.has(n))))
  if (!missing.length) return true
  const proposals = missing.map((number) => {
    let parent: Account | undefined
    for (let size = number.length - 1; size >= 2 && !parent; size -= 1) {
      parent = accounts.find((a) => a.number.startsWith(number.slice(0, size)))
    }
    return { number, label: parent?.label || `Compte ${number}`, category: parent?.category }
  })
  const list = proposals.map((p) => `• ${p.number} — ${p.label}`).join('\n')
  if (!window.confirm(`Comptes absents du plan comptable :\n${list}\n\nLes créer ? Choisissez Annuler s'il s'agit d'une faute de frappe.`)) {
    return false
  }
  for (const p of proposals) await api.createAccount(companyId, p)
  return true
}
