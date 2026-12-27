import { AuthStatus } from '../types'

let allowed = true
let hosted = false
let mail = false

/** Droit de valider des écritures et de verrouiller la TVA, tenu à jour par AuthGate. Toujours vrai sur l'application de bureau. */
export const mayValidate = () => allowed

/** Espace servi par le portail web : les réglages propres à une machine du cabinet n'y ont pas de sens. */
export const isHosted = () => hosted

/** Version web qui envoie elle-même ses e-mails : l'adresse de chaque personne invitée est alors obligatoire. */
export const sendsMail = () => mail

export const rememberRights = (status: AuthStatus) => {
  hosted = !!status.hosted
  mail = !!status.sends_mail
  allowed = !status.server_mode || !status.user || status.user.can_validate !== false
}
