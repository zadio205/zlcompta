import { CollectState } from '../types'

/** Types de pièces : les catégories de la GED, dites avec les mots du client. */
export const PIECE_TYPES: { id: string; label: string }[] = [
  { id: 'ACHATS', label: "Facture d'achat ou ticket" },
  { id: 'VENTES', label: 'Facture de vente' },
  { id: 'BANQUE', label: 'Relevé ou document bancaire' },
  { id: 'SOCIAL', label: 'Paie et charges sociales' },
  { id: 'FISCAL', label: 'Impôts et taxes' },
  { id: 'JURIDIQUE', label: 'Contrat, statuts, Kbis' },
  { id: 'AUTRE', label: 'Autre document' },
]

/** États que le cabinet peut ouvrir à un client, dans l'ordre du serveur (auth/context.py). */
export const CLIENT_VIEWS: { id: string; label: string; hint?: string }[] = [
  { id: 'BILAN', label: 'Bilan' },
  { id: 'RESULTAT', label: 'Compte de résultat' },
  { id: 'BALANCE', label: 'Balance générale' },
  { id: 'GRAND_LIVRE', label: 'Grand livre', hint: 'toutes les lignes, paie comprise' },
  { id: 'TIERS', label: 'Factures en attente de paiement', hint: 'clients et fournisseurs' },
]

export const isWaiting = (state: CollectState) => state === 'A_FOURNIR' || state === 'A_RENVOYER'

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/

/** « 2025-03-10 » reste le 10 mars quel que soit le fuseau horaire. */
export const frDate = (iso: string) => (DATE_ONLY.test(iso) ? iso.split('-').reverse().join('/') : new Date(iso).toLocaleDateString('fr-FR'))
