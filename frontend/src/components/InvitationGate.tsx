import React, { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, Copy, Fingerprint, LifeBuoy, LogIn } from 'lucide-react'
import { api } from '../api/client'
import { AuthStatus, InvitationPreview, MySpace } from '../types'
import { canProtectDevice, createPasskey, usePasskey } from '../utils/passkey'
import { Card, Field } from './GateCard'

const linkClass = 'w-full text-center text-xs font-semibold underline text-[#445949] dark:text-slate-300 cursor-pointer disabled:opacity-50'
const ROLE_INTRO: Record<string, string> = {
  EXPERT_COMPTABLE: 'Vous pourrez ensuite inviter vos collaborateurs et vos clients.',
  COLLABORATEUR: 'Vous verrez les dossiers que votre cabinet vous a attribués.',
  DIRIGEANT: 'Vous pourrez envoyer vos pièces et retrouver les documents partagés par votre cabinet.',
}

/** Le lien est dans la partie « # » de l'adresse, que le navigateur n'envoie à aucun serveur. */
function takeInvitation(): string {
  const token = new URLSearchParams(window.location.hash.slice(1)).get('invitation') || ''
  if (token) window.history.replaceState(null, '', window.location.pathname + window.location.search)
  return token
}

/** Lien ou code « espace.secret » du portail web : dirige d'abord ce navigateur vers le bon cabinet. */
const goToSpace = async (token: string) => {
  const dot = token.indexOf('.')
  if (dot > 0) await api.enterSpace(token.slice(0, dot).trim().toLowerCase())
}

type Step = 'chargement' | 'invitation' | 'secours' | 'code' | 'protection' | 'verrouille' | 'inconnu'

/** Entrée sans page de connexion : lien d'invitation la première fois, appareil reconnu ensuite. */
export const InvitationGate: React.FC<{ status: AuthStatus; locked: boolean; onEntered: () => Promise<unknown> }> = ({ status, locked, onEntered }) => {
  const [step, setStep] = useState<Step>('chargement')
  const [token, setToken] = useState('')
  const [preview, setPreview] = useState<InvitationPreview | null>(null)
  const [passkey, setPasskey] = useState<any>(null)
  const [code, setCode] = useState('')
  const [newCode, setNewCode] = useState('')
  const [noted, setNoted] = useState(false)
  const [spaces, setSpaces] = useState<MySpace[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const started = useRef(false)

  const run = useCallback(async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (err: any) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }, [])

  const resume = useCallback(async () => {
    try {
      const res = await api.openDevice()
      if (res.opened) return await onEntered()
      setPasskey(res.passkey)
      setStep('verrouille')
    } catch (err: any) {
      if (err.status !== 401 && err.status !== 403) setError(err.message)
      setStep('inconnu')
    }
  }, [onEntered])

  const loadSpaces = useCallback(async () => {
    if (status.hosted) setSpaces(await api.listMySpaces().catch(() => []))
  }, [status.hosted])

  const readInvitation = useCallback(
    async (link: string) => {
      setToken(link)
      setStep('invitation')
      setPreview(null)
      await run(async () => {
        await goToSpace(link)
        setPreview(await api.previewInvitation(link))
      })
      await loadSpaces() // l'espace courant vient de changer
    },
    [run, loadSpaces]
  )

  useEffect(() => {
    if (started.current) return
    started.current = true
    const link = takeInvitation()
    if (link) {
      readInvitation(link)
      return
    }
    loadSpaces()
    if (locked) setStep('verrouille')
    else resume()
  }, [locked, loadSpaces, readInvitation, resume])

  // Un autre lien ouvert dans le même onglet ne recharge pas la page
  useEffect(() => {
    const onLink = () => {
      const link = takeInvitation()
      if (link) readInvitation(link)
    }
    window.addEventListener('hashchange', onLink)
    return () => window.removeEventListener('hashchange', onLink)
  }, [readInvitation])

  const offerProtection = async () => {
    if (await canProtectDevice()) setStep('protection')
    else await onEntered()
  }
  const entered = async (res: { recovery_code: string | null }) => {
    if (!res.recovery_code) return offerProtection()
    setNewCode(res.recovery_code)
    setStep('code')
  }

  const unlock = () =>
    run(async () => {
      // Le défi ne sert qu'une fois : il est redemandé à chaque essai
      const res = passkey ? { opened: false, passkey } : await api.openDevice()
      setPasskey(null)
      if (!res.opened) await api.unlockDevice(await usePasskey(res.passkey))
      await onEntered()
    })

  const others = spaces.filter((s) => !s.current)
  const footer = (
    <div className="space-y-2">
      {others.map((s) => (
        <button key={s.space} type="button" disabled={busy} className={linkClass} onClick={() => run(async () => { await api.enterSpace(s.space); window.location.reload() })}>
          Aller vers {s.name}
        </button>
      ))}
      {step !== 'secours' ? (
        <button type="button" className={linkClass} onClick={() => { setError(''); setStep('secours') }}>
          J&apos;ai un code de secours
        </button>
      ) : (
        <button type="button" className={linkClass} onClick={() => { setError(''); setStep('inconnu') }}>
          Retour
        </button>
      )}
    </div>
  )
  const common = { error, busy, hosted: status.hosted }

  if (status.suspended)
    return <Card {...common} title="Accès suspendu" intro="L'accès de votre cabinet est suspendu. Vos données sont conservées. Contactez la personne qui vous a invité." footer={others.length ? footer : undefined} />

  if (step === 'chargement') return <div className="p-8 text-sm text-[#5c7361]">Ouverture de ZLCompta...</div>

  if (step === 'invitation')
    return (
      <Card
        {...common}
        title={preview ? `Bienvenue ${preview.full_name}` : 'Votre invitation'}
        intro={preview ? `${preview.invited_by ? `Invitation de ${preview.invited_by}. ` : ''}${ROLE_INTRO[preview.role] || ''}` : 'Vérification du lien...'}
        submitLabel={preview ? 'Activer cet appareil' : undefined}
        icon={<ArrowRight className="w-4 h-4" />}
        onSubmit={() => run(async () => entered(await api.acceptInvitation(token)))}
        footer={preview ? undefined : footer}
      >
        {preview && (
          <p className="text-xs text-[#5c7361] dark:text-slate-300">
            Ce lien ne sert qu&apos;une fois. Ouvrez-le sur l&apos;appareil que vous utiliserez : ZLCompta s&apos;y ouvrira ensuite sans mot de passe.
          </p>
        )}
      </Card>
    )

  if (step === 'code')
    return (
      <Card
        {...common}
        title="Votre code de secours"
        intro="Si vous perdez tous vos appareils, ce code vous rend l'accès à votre cabinet. Il ne sera plus affiché."
        submitLabel="Continuer"
        icon={<ArrowRight className="w-4 h-4" />}
        onSubmit={() => run(offerProtection)}
      >
        <code className="block p-3 rounded-xl bg-pistache-50 dark:bg-pistache-500/15 border border-pistache-300 dark:border-pistache-600 font-mono font-bold text-sm break-all select-all">{newCode}</code>
        <button type="button" onClick={() => navigator.clipboard?.writeText(newCode)} className="inline-flex items-center gap-1 text-xs font-semibold underline cursor-pointer">
          <Copy className="w-3 h-3" /> Copier
        </button>
        <label className="flex items-start gap-2 text-xs font-semibold cursor-pointer">
          <input type="checkbox" required checked={noted} onChange={(e) => setNoted(e.target.checked)} />
          Je l&apos;ai rangé en lieu sûr, ailleurs que sur cet appareil
        </label>
      </Card>
    )

  if (step === 'protection')
    return (
      <Card
        {...common}
        title="Protéger cet appareil"
        intro="ZLCompta demandera votre empreinte, votre visage ou le code de l'appareil après une longue absence. Une autre personne devant votre écran ne pourra pas l'ouvrir."
        submitLabel="Protéger cet appareil"
        icon={<Fingerprint className="w-4 h-4" />}
        onSubmit={() =>
          run(async () => {
            await api.savePasskey(await createPasskey(await api.passkeyOptions()))
            await onEntered()
          })
        }
        footer={
          <button type="button" className={linkClass} onClick={() => run(onEntered)}>
            Continuer sans protection
          </button>
        }
      />
    )

  if (step === 'verrouille')
    return (
      <Card
        {...common}
        title="ZLCompta est verrouillé"
        intro="Cet appareil est reconnu : aucun identifiant n'est demandé."
        submitLabel="Ouvrir"
        icon={<LogIn className="w-4 h-4" />}
        onSubmit={unlock}
        footer={footer}
      />
    )

  if (step === 'secours')
    return (
      <Card
        {...common}
        title="Code de secours"
        intro="Réservé à l'expert-comptable. Un collaborateur ou un client demande un nouveau lien à son cabinet."
        submitLabel="Retrouver mon accès"
        icon={<LifeBuoy className="w-4 h-4" />}
        onSubmit={() =>
          run(async () => {
            await goToSpace(code)
            await entered(await api.useRecoveryCode(code))
          })
        }
        footer={footer}
      >
        <Field label="Code de secours" value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" autoFocus />
      </Card>
    )

  return (
    <Card
      {...common}
      title="Accès sur invitation"
      intro="Cet appareil n'est pas encore reconnu. Ouvrez ici le lien d'invitation reçu de votre cabinet. Si le lien a déjà servi, demandez-en un nouveau."
      footer={footer}
    />
  )
}
