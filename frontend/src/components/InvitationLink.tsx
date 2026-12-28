import React, { useState } from 'react'
import { Copy, Mail } from 'lucide-react'
import { Invitation } from '../types'

/** Lien d'invitation, affiché une seule fois. Il reste copiable même quand le serveur l'a envoyé. */
export const InvitationLink: React.FC<{ invitation: Invitation }> = ({ invitation }) => {
  const [copied, setCopied] = useState(false)
  const url = `${window.location.origin}/#invitation=${invitation.token}`
  const until = new Date(invitation.expires_at).toLocaleDateString('fr-FR')
  const body = `Bonjour,\n\nVoici votre lien personnel pour ouvrir ZLCompta :\n${url}\n\nIl ne sert qu'une fois et reste valable jusqu'au ${until}. Ouvrez-le sur l'appareil que vous utiliserez, et ne le transférez pas.`
  return (
    <div className="p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 space-y-2">
      <div>
        {invitation.sent ? (
          <>
            Invitation envoyée à <strong>{invitation.email}</strong>. Le lien, si l&apos;e-mail n&apos;arrive pas :
          </>
        ) : (
          <>
            Lien d&apos;invitation de <strong>{invitation.full_name}</strong> :
          </>
        )}
      </div>
      <code data-testid="lien-invitation" className="block font-mono text-[11px] break-all select-all">
        {url}
      </code>
      <div className="flex flex-wrap gap-4">
        <button
          type="button"
          onClick={() => navigator.clipboard?.writeText(url).then(() => setCopied(true))}
          className="inline-flex items-center gap-1 font-semibold underline cursor-pointer"
        >
          <Copy className="w-3 h-3" /> {copied ? 'Copié' : 'Copier le lien'}
        </button>
        <a
          href={`mailto:${encodeURIComponent(invitation.email)}?subject=${encodeURIComponent('Votre accès à ZLCompta')}&body=${encodeURIComponent(body)}`}
          className="inline-flex items-center gap-1 font-semibold underline"
        >
          <Mail className="w-3 h-3" /> Préparer l&apos;e-mail
        </a>
      </div>
      {invitation.app_code && (
        <details>
          <summary className="font-semibold cursor-pointer">Code pour l&apos;application installée (Mac, Windows)</summary>
          <p className="mt-1">À coller dans « J&apos;ai un code d&apos;accès », à la place du lien.</p>
          <code className="block mt-1 font-mono text-[11px] break-all select-all">{invitation.app_code}</code>
        </details>
      )}
      {invitation.activation_code && (
        <div>
          Code d&apos;activation : <strong data-testid="code-activation" className="font-mono text-sm select-all">{invitation.activation_code}</strong>. Donnez-le de vive voix ou par
          SMS, jamais avec le lien.
        </div>
      )}
      <p className="text-[11px] text-[#5c7361] dark:text-slate-400">
        Valable une seule fois, jusqu&apos;au {until}.{' '}
        {invitation.activation_code
          ? "Le lien ne s'ouvre pas sans ce code, qui ne sera plus affiché."
          : `Un code d'activation sera envoyé à ${invitation.email} à l'ouverture du lien.`}
      </p>
    </div>
  )
}
