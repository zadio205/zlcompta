import React, { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, Copy, Fingerprint, KeyRound, LifeBuoy, LogIn } from 'lucide-react'
import { api } from '../api/client'
import { ActivationStep, AuthStatus, InvitationPreview, MySpace } from '../types'
import { canProtectDevice, createPasskey, usePasskey } from '../utils/passkey'
import { Card, Field } from './GateCard'
import { CabinetLinkFooter } from './JoinCabinet'

const linkClass = 'w-full text-center text-xs font-semibold underline text-[#445949] dark:text-slate-300 cursor-pointer disabled:opacity-50'
const ROLE_INTRO: Record<string, string> = {
  EXPERT_COMPTABLE: 'Vous pourrez ensuite inviter vos collaborateurs et vos clients.',
  COLLABORATEUR: 'Vous verrez les dossiers que votre cabinet vous a attribués.',
  DIRIGEANT: 'Vous pourrez envoyer vos pièces et retrouver les documents partagés par votre cabinet.',
}
const BUSINESS_INTRO: Record<string, string> = {
  EXPERT_COMPTABLE: 'Votre espace réunit clients, devis, factures et achats. Vous pourrez ensuite inviter votre équipe.',
  COLLABORATEUR: 'Vous rejoignez l’espace de votre entreprise : clients, devis, factures et achats.',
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

/** Mêmes règles que le serveur, pour prévenir avant l'envoi du code d'activation. */
const pinProblem = (pin: string, again: string) => {
  if (!/^\d{6}$/.test(pin)) return 'Le code personnel contient 6 chiffres.'
  const steps = new Set([...pin].slice(1).map((d, i) => (+d - +pin[i] + 10) % 10))
  if (new Set(pin).size < 3 || (steps.size === 1 && (steps.has(1) || steps.has(9))))
    return 'Ce code est trop facile à deviner : évitez les suites et les chiffres répétés.'
  return pin === again ? '' : 'Les deux codes sont différents.'
}

const Digits: React.FC<React.ComponentProps<typeof Field>> = (props) => <Field inputMode="numeric" maxLength={6} pattern="[0-9]{6}" title="6 chiffres" autoComplete="off" {...props} />

type Step = 'chargement' | 'invitation' | 'activation' | 'secours' | 'code' | 'protection' | 'verrouille' | 'inconnu'

/** Entrée sans page de connexion : lien d'invitation la première fois, appareil reconnu ensuite. */
export const InvitationGate: React.FC<{ status: AuthStatus; onEntered: () => Promise<unknown> }> = ({ status, onEntered }) => {
  const [step, setStep] = useState<Step>('chargement')
  const inApp = !!status.through_app
  const link = inApp ? 'code' : 'lien'
  const [token, setToken] = useState('')
  const [preview, setPreview] = useState<InvitationPreview | null>(null)
  const [passkey, setPasskey] = useState<any>(null)
  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [pin, setPin] = useState('')
  const [pinAgain, setPinAgain] = useState('')
  const [activation, setActivation] = useState<ActivationStep | null>(null)
  const [activationCode, setActivationCode] = useState('')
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
      setName(res.full_name)
      setPasskey(res.passkey)
      setStep('verrouille')
    } catch (err: any) {
      if (err.status !== 401 && err.status !== 403) setError(err.message)
      setStep('inconnu')
    }
  }, [])

  const loadSpaces = useCallback(async () => {
    if (status.hosted) setSpaces(await api.listMySpaces().catch(() => []))
  }, [status.hosted])

  const readInvitation = useCallback(
    async (link: string) => {
      setToken(link)
      setStep('invitation')
      setPreview(null)
      setActivationCode('')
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
    resume()
  }, [loadSpaces, readInvitation, resume])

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

  const unlock = (proof: () => Promise<{ pin: string } | { credential: any }>) =>
    run(async () => {
      try {
        await api.unlockDevice(await proof())
      } catch (err: any) {
        setPin('')
        if (err.status === 401) setStep('inconnu') // appareil retiré, ou trop d'erreurs
        throw err
      }
      await onEntered()
    })
  // Le défi ne sert qu'une fois : il est redemandé à chaque essai
  const fingerprint = async () => ({ credential: await usePasskey((await api.openDevice()).passkey) })

  const askActivation = () =>
    run(async () => {
      setActivation(await api.sendActivationCode(token))
      setActivationCode('')
      setStep('activation')
    })
  /** Vérifie le code personnel choisi avant de continuer. */
  const withPin = (action: () => Promise<unknown>) => {
    const problem = pinProblem(pin, pinAgain)
    return problem ? setError(problem) : action()
  }
  const pinChoice = (
    <>
      <Digits label="Choisissez votre code personnel" hint="6 chiffres. Il sera demandé à chaque retour sur cet appareil." type="password" value={pin} onChange={(e) => setPin(e.target.value)} />
      <Digits label="Répétez ce code" type="password" value={pinAgain} onChange={(e) => setPinAgain(e.target.value)} />
    </>
  )

  const business = (preview?.usage || status.usage) === 'ENTREPRISE'
  const others = spaces.filter((s) => !s.current)
  const footer = (
    <div className="space-y-2">
      {others.map((s) => (
        <button key={s.space} type="button" disabled={busy} className={linkClass} onClick={() => run(async () => { await api.enterSpace(s.space); window.location.reload() })}>
          Aller vers {s.name}
        </button>
      ))}
      {step !== 'secours' ? (
        <button type="button" className={linkClass} onClick={() => { setError(''); setPin(''); setStep('secours') }}>
          J&apos;ai un code de secours
        </button>
      ) : (
        <button type="button" className={linkClass} onClick={() => { setError(''); setStep('inconnu') }}>
          Retour
        </button>
      )}
      {inApp && <CabinetLinkFooter />}
    </div>
  )
  const common = { error, busy, hosted: status.hosted }

  if (status.suspended)
    return <Card {...common} title="Accès suspendu" intro="L'accès à votre espace est suspendu. Vos données sont conservées. Contactez la personne qui vous a invité." footer={others.length ? footer : undefined} />

  if (step === 'chargement') return <div className="p-8 text-sm text-[#5c7361]">Ouverture de ZLCompta...</div>

  if (step === 'invitation')
    return (
      <Card
        {...common}
        title={preview ? `Bienvenue ${preview.full_name}` : 'Votre invitation'}
        intro={preview ? `${preview.invited_by ? `Invitation de ${preview.invited_by}. ` : ''}${(preview.usage === 'ENTREPRISE' ? BUSINESS_INTRO : ROLE_INTRO)[preview.role] || ''}` : `Vérification du ${link}...`}
        submitLabel={preview ? 'Continuer' : undefined}
        icon={<ArrowRight className="w-4 h-4" />}
        onSubmit={() => withPin(askActivation)}
        footer={preview ? undefined : footer}
      >
        {preview && (
          <>
            {pinChoice}
            <p className="text-xs text-[#5c7361] dark:text-slate-300">{inApp ? "Ce code d'accès ne sert qu'une fois, sur cet ordinateur." : "Ce lien ne sert qu'une fois. Ouvrez-le sur l'appareil que vous utiliserez."}</p>
          </>
        )}
      </Card>
    )

  if (step === 'activation' && activation)
    return (
      <Card
        {...common}
        title="Activer votre accès"
        intro={
          activation.by_mail
            ? `Un code à 6 chiffres vient d'être envoyé à ${activation.email}. Il est valable 15 minutes.`
            : `Saisissez le code d'activation donné par ${activation.invited_by || 'la personne qui vous a invité'}.`
        }
        submitLabel="Activer cet appareil"
        icon={<KeyRound className="w-4 h-4" />}
        onSubmit={() => run(async () => entered(await api.acceptInvitation(token, pin, activationCode)))}
        footer={
          activation.by_mail && (
            <button type="button" disabled={busy} className={linkClass} onClick={askActivation}>
              Recevoir un nouveau code
            </button>
          )
        }
      >
        <Digits label="Code d'activation" value={activationCode} onChange={(e) => setActivationCode(e.target.value)} autoComplete="one-time-code" autoFocus />
      </Card>
    )

  if (step === 'code')
    return (
      <Card
        {...common}
        title="Votre code de secours"
        intro="Si vous perdez tous vos appareils, ce code vous rend l'accès à votre espace. Il ne sera plus affiché."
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
        title="Ouvrir plus vite"
        intro="Sur cet appareil, votre empreinte ou votre visage peut remplacer la saisie de votre code personnel."
        submitLabel="Utiliser mon empreinte ou mon visage"
        icon={<Fingerprint className="w-4 h-4" />}
        onSubmit={() =>
          run(async () => {
            await api.savePasskey(await createPasskey(await api.passkeyOptions()))
            await onEntered()
          })
        }
        footer={
          <button type="button" className={linkClass} onClick={() => run(onEntered)}>
            Garder seulement mon code
          </button>
        }
      />
    )

  if (step === 'verrouille')
    return (
      <Card
        {...common}
        title="ZLCompta est verrouillé"
        intro={`${name ? `Bonjour ${name}. ` : ''}Saisissez votre code personnel. Si vous l'avez oublié, demandez un nouveau ${link} à ${business ? 'l’administrateur de votre espace' : 'votre cabinet'}.`}
        submitLabel="Ouvrir"
        icon={<LogIn className="w-4 h-4" />}
        onSubmit={() => unlock(async () => ({ pin }))}
        footer={footer}
      >
        <Digits label="Code personnel" type="password" value={pin} onChange={(e) => setPin(e.target.value)} autoFocus />
        {passkey && (
          <button type="button" disabled={busy} className={`${linkClass} inline-flex items-center justify-center gap-1`} onClick={() => unlock(fingerprint)}>
            <Fingerprint className="w-3.5 h-3.5" /> Utiliser mon empreinte ou mon visage
          </button>
        )}
      </Card>
    )

  if (step === 'secours')
    return (
      <Card
        {...common}
        title="Code de secours"
        intro="Réservé à l'administrateur de l'espace : expert-comptable d'un cabinet, ou dirigeant d'une entreprise. Les autres personnes lui demandent un nouveau lien."
        submitLabel="Retrouver mon accès"
        icon={<LifeBuoy className="w-4 h-4" />}
        onSubmit={() =>
          withPin(() =>
            run(async () => {
              await goToSpace(code)
              await entered(await api.useRecoveryCode(code, pin))
            })
          )
        }
        footer={footer}
      >
        <Field label="Code de secours" value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" autoFocus />
        {pinChoice}
      </Card>
    )

  return (
    <Card
      {...common}
      title="Accès sur invitation"
      intro={
        inApp
          ? "Cet ordinateur n'est pas reconnu par votre cabinet. Demandez-lui un nouveau code d'accès."
          : "Cet appareil n'est pas encore reconnu. Ouvrez ici le lien d'invitation que vous avez reçu. S'il a déjà servi, demandez-en un nouveau à la personne qui vous a invité."
      }
      footer={footer}
    />
  )
}
