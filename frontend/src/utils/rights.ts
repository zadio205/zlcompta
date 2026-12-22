import { AuthStatus } from '../types'

let allowed = true

/** Droit de valider des écritures et de verrouiller la TVA, tenu à jour par AuthGate. Toujours vrai sur l'application de bureau. */
export const mayValidate = () => allowed

export const rememberRights = (status: AuthStatus) => {
  allowed = !status.server_mode || !status.user || status.user.can_validate !== false
}
