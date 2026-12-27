/** Clé d'accès de l'appareil (empreinte, visage ou code). Les données binaires circulent en base64url. */
const toBytes = (value: string) => Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0))
const toText = (value: ArrayBuffer) =>
  btoa(String.fromCharCode(...new Uint8Array(value))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')

const CANCELLED = "La vérification a été annulée ou a échoué. Réessayez."

/** Faux sur un appareil sans lecteur ni code, ou si l'adresse du site est une adresse IP. */
export async function canProtectDevice(): Promise<boolean> {
  if (!window.PublicKeyCredential || /^[\d.]+$|:/.test(window.location.hostname)) return false
  return PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable().catch(() => false)
}

export async function createPasskey(options: any): Promise<any> {
  const credential = (await navigator.credentials
    .create({
      publicKey: {
        ...options,
        challenge: toBytes(options.challenge),
        user: { ...options.user, id: toBytes(options.user.id) },
        excludeCredentials: [],
      },
    })
    .catch(() => null)) as PublicKeyCredential | null
  if (!credential) throw new Error(CANCELLED)
  const response = credential.response as AuthenticatorAttestationResponse
  return {
    id: credential.id,
    rawId: toText(credential.rawId),
    type: credential.type,
    response: { clientDataJSON: toText(response.clientDataJSON), attestationObject: toText(response.attestationObject) },
  }
}

export async function usePasskey(options: any): Promise<any> {
  const credential = (await navigator.credentials
    .get({
      publicKey: {
        ...options,
        challenge: toBytes(options.challenge),
        allowCredentials: options.allowCredentials.map((c: any) => ({ ...c, id: toBytes(c.id) })),
      },
    })
    .catch(() => null)) as PublicKeyCredential | null
  if (!credential) throw new Error(CANCELLED)
  const response = credential.response as AuthenticatorAssertionResponse
  return {
    id: credential.id,
    rawId: toText(credential.rawId),
    type: credential.type,
    response: {
      clientDataJSON: toText(response.clientDataJSON),
      authenticatorData: toText(response.authenticatorData),
      signature: toText(response.signature),
    },
  }
}
