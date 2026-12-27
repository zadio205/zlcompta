import { AuthStatus } from '../types'

let allowed = true
let hosted = false

/** Droit de valider des écritures et de verrouiller la TVA, tenu à jour par AuthGate. Toujours vrai sur l'application de bureau. */
export const mayValidate = () => allowed

/** Espace servi par le portail web : les réglages propres à une machine du cabinet n'y ont pas de sens. */
export const isHosted = () => hosted

export const rememberRights = (status: AuthStatus) => {
  hosted = !!status.hosted
  allowed = !status.server_mode || !status.user || status.user.can_validate !== false
}
