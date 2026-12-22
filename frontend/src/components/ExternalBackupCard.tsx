import React, { useState } from 'react'
import { AlertTriangle, CheckCircle2, HardDrive } from 'lucide-react'
import { api } from '../api/client'

export interface ExternalBackupStatus {
  enabled: boolean
  folder: string
  folder_available: boolean
  same_disk: boolean
  last_copy_at: string | null
  last_file: string | null
  last_error: string | null
}

const field =
  'w-full px-2.5 py-2 rounded-lg border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-800 text-[#14291a] dark:text-white'
const button =
  'px-3.5 py-2 rounded-xl text-xs font-semibold border border-[#dfe8d5] dark:border-forest-700 text-[#14291a] dark:text-white cursor-pointer disabled:opacity-50'

/** Copie quotidienne chiffrée hors du poste : un disque en panne ou volé ne doit pas emporter les sauvegardes. */
export const ExternalBackupCard: React.FC<{ status: ExternalBackupStatus; onChanged: () => void }> = ({
  status,
  onChanged,
}) => {
  const [folder, setFolder] = useState(status.folder)
  const [phrase, setPhrase] = useState('')
  const [again, setAgain] = useState('')
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await action()
      setPhrase('')
      setAgain('')
      setEditing(false)
    } catch (e: any) {
      setError(e.message || 'Copie externe impossible.')
    } finally {
      setBusy(false)
      onChanged()
    }
  }

  const problem = error || status.last_error
  return (
    <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3 text-xs">
      <div className="flex items-center gap-2">
        <HardDrive className="w-4 h-4 text-pistache-600" />
        <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Copie chiffrée hors de ce poste</h3>
      </div>
      <p className="text-[#5c7361] dark:text-slate-400">
        Chaque jour, la sauvegarde complète est chiffrée puis copiée dans le dossier choisi : disque externe, partage réseau
        ou dossier synchronisé. Les 14 dernières sont gardées.
      </p>

      {status.enabled && !editing && (
        <>
          <p className="text-[#14291a] dark:text-white break-all">
            {status.last_copy_at && (
              <CheckCircle2 className="inline w-3.5 h-3.5 mr-1 text-emerald-600" />
            )}
            {status.last_copy_at
              ? `Dernière copie vérifiée : ${new Date(status.last_copy_at).toLocaleString('fr-FR')}`
              : 'Aucune copie pour le moment'}{' '}
            — {status.folder}
          </p>
          {status.same_disk && (
            <p className="text-amber-700 dark:text-amber-300">
              Ce dossier est sur le même disque que vos données : une panne du disque emporterait aussi les copies, sauf si ce
              dossier est synchronisé ailleurs.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} className={button} onClick={() => run(api.runExternalBackup)}>
              {busy ? 'Copie en cours…' : 'Copier maintenant'}
            </button>
            <button type="button" disabled={busy} className={button} onClick={() => setEditing(true)}>
              Modifier
            </button>
            <button type="button" disabled={busy} className={button} onClick={() => run(api.disableExternalBackup)}>
              Arrêter les copies
            </button>
          </div>
        </>
      )}

      {(!status.enabled || editing) && (
        <form
          className="space-y-2.5"
          onSubmit={(e) => {
            e.preventDefault()
            if (phrase !== again) return setError('Les deux phrases de passe sont différentes.')
            run(() => api.setExternalBackup(folder, phrase))
          }}
        >
          <label className="block space-y-1">
            <span className="text-[#445949] dark:text-slate-300">Chemin complet du dossier</span>
            <input
              className={field}
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
              placeholder="/Volumes/Disque/ZLCompta ou E:\\ZLCompta"
              required
            />
          </label>
          <div className="grid sm:grid-cols-2 gap-2">
            <label className="block space-y-1">
              <span className="text-[#445949] dark:text-slate-300">
                Phrase de passe {status.enabled ? '(vide : inchangée)' : '(12 caractères au moins)'}
              </span>
              <input
                type="password"
                autoComplete="new-password"
                className={field}
                value={phrase}
                onChange={(e) => setPhrase(e.target.value)}
                required={!status.enabled}
              />
            </label>
            <label className="block space-y-1">
              <span className="text-[#445949] dark:text-slate-300">Confirmer la phrase de passe</span>
              <input
                type="password"
                autoComplete="new-password"
                className={field}
                value={again}
                onChange={(e) => setAgain(e.target.value)}
                required={!status.enabled || !!phrase}
              />
            </label>
          </div>
          <p className="text-amber-700 dark:text-amber-300">
            Notez cette phrase ailleurs que sur ce poste. Sans elle, personne ne pourra relire les copies.
          </p>
          <div className="flex gap-2">
            <button type="submit" disabled={busy} className={button}>
              {busy ? 'Copie en cours…' : 'Enregistrer et copier maintenant'}
            </button>
            {editing && (
              <button type="button" disabled={busy} className={button} onClick={() => setEditing(false)}>
                Annuler
              </button>
            )}
          </div>
        </form>
      )}

      {problem && (
        <p role="alert" className="text-red-700 dark:text-red-300">
          <AlertTriangle className="inline w-3.5 h-3.5 mr-1" />
          {problem}
        </p>
      )}
    </div>
  )
}
