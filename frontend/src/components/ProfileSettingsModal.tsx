import React, { useEffect, useState } from 'react'
import { Camera, CheckCircle2, Loader2, Save, Trash2, UserPlus, X } from 'lucide-react'
import { api } from '../api/client'
import { LocalUser } from '../types'

interface Props {
  open: boolean
  /** Mode serveur : comptes et rôles se gèrent dans « Comptes du cabinet ». */
  serverSession?: { user: LocalUser; usage: 'CABINET' | 'ENTREPRISE' } | null
  user: LocalUser | null
  onClose: () => void
  onSaved: (updated: LocalUser, isNew: boolean) => void
}

const ROLE_LABELS: Record<string, string> = {
  EXPERT_COMPTABLE: 'Expert-Comptable',
  COLLABORATEUR: 'Collaborateur',
  DIRIGEANT: 'Dirigeant',
}

export function getUserInitials(name: string): string {
  const clean = (name || '').replace(/\(.*?\)/g, '').trim()
  const parts = clean.split(/\s+/).filter(Boolean)
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase()
  return (clean.slice(0, 2) || 'ZL').toUpperCase()
}

export function getCleanDisplayName(name: string): string {
  return (name || '').replace(/\s*\([^)]*\)\s*$/, '').trim() || name
}

function resizeImageToAvatarDataUrl(file: File, maxSize = 256): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('Impossible de lire le fichier image.'))
    reader.onload = () => {
      const img = new Image()
      img.onerror = () => reject(new Error('Format image non pris en charge.'))
      img.onload = () => {
        const side = Math.min(img.width, img.height)
        const sx = Math.max(0, (img.width - side) / 2)
        const sy = Math.max(0, (img.height - side) / 2)
        const canvas = document.createElement('canvas')
        canvas.width = maxSize
        canvas.height = maxSize
        const ctx = canvas.getContext('2d')
        if (!ctx) {
          resolve(String(reader.result || ''))
          return
        }
        ctx.drawImage(img, sx, sy, side, side, 0, 0, maxSize, maxSize)
        resolve(canvas.toDataURL('image/jpeg', 0.86))
      }
      img.src = String(reader.result || '')
    }
    reader.readAsDataURL(file)
  })
}

export const ProfileSettingsModal: React.FC<Props> = ({ open, serverSession, user, onClose, onSaved }) => {
  const [mode, setMode] = useState<'EDIT' | 'CREATE'>('EDIT')
  const [fullName, setFullName] = useState('')
  const [role, setRole] = useState<'EXPERT_COMPTABLE' | 'COLLABORATEUR' | 'DIRIGEANT'>('EXPERT_COMPTABLE')
  const [email, setEmail] = useState('')
  const [avatarUrl, setAvatarUrl] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [okMsg, setOkMsg] = useState('')

  useEffect(() => {
    if (!open) return
    setError('')
    setOkMsg('')
    if (mode === 'EDIT' && user) {
      setFullName(getCleanDisplayName(user.full_name))
      setRole(user.role)
      setEmail(user.email || '')
      setAvatarUrl(user.avatar_url || '')
    } else if (mode === 'CREATE') {
      setFullName('')
      setRole('COLLABORATEUR')
      setEmail('')
      setAvatarUrl('')
    }
  }, [open, user, mode])

  useEffect(() => {
    if (open) setMode('EDIT')
  }, [open])

  if (!open || !user) return null
  const nameLocked = !!serverSession && serverSession.user.role !== 'EXPERT_COMPTABLE'

  const handlePhotoChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    if (!file.type.startsWith('image/')) {
      setError('Veuillez choisir un fichier image (PNG, JPG ou WEBP).')
      return
    }
    setError('')
    try {
      const dataUrl = await resizeImageToAvatarDataUrl(file, 256)
      setAvatarUrl(dataUrl)
    } catch (err: any) {
      setError(err.message || 'Impossible de traiter cette photo.')
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!fullName.trim()) {
      setError('Veuillez saisir votre nom complet.')
      return
    }
    setSaving(true)
    setError('')
    setOkMsg('')
    try {
      const displayName = `${fullName.trim()} (${ROLE_LABELS[role] || role})`
      if (mode === 'EDIT') {
        const updated = await api.updateUser(user.id, {
          full_name: displayName,
          role,
          email: email.trim(),
          avatar_url: avatarUrl,
        })
        setOkMsg('Profil mis à jour ✓')
        onSaved(updated, false)
        onClose()
      } else {
        const created = await api.createUser({
          full_name: displayName,
          role,
          email: email.trim(),
          avatar_url: avatarUrl,
        })
        setOkMsg('Nouveau profil créé ✓')
        onSaved(created, true)
        onClose()
      }
    } catch (err: any) {
      setError(err.message || 'Erreur lors de la sauvegarde du profil.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="bg-white dark:bg-forest-900 border border-[#e3ecd9] dark:border-forest-700 rounded-2xl w-full max-w-md p-6 shadow-2xl space-y-4"
      >
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-base font-bold text-[#14291a] dark:text-white">
              {mode === 'EDIT' ? 'Paramètres du profil' : 'Nouveau profil collaborateur'}
            </h2>
            <p className="text-[11px] text-[#5c7361] dark:text-slate-400">
              Identité affichée dans la piste d&apos;audit PAF et les attestations cabinet
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-forest-800 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Switcher Modifier mon profil / Ajouter un collaborateur */}
        {!serverSession && (
        <div className="grid grid-cols-2 p-1 rounded-xl bg-[#eef3e8] dark:bg-forest-800 border border-[#dce6d2] dark:border-forest-700 text-xs">
          <button
            type="button"
            onClick={() => setMode('EDIT')}
            className={`py-1.5 rounded-lg font-semibold cursor-pointer transition ${
              mode === 'EDIT'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361]'
            }`}
          >
            Profil actif
          </button>
          <button
            type="button"
            onClick={() => setMode('CREATE')}
            className={`inline-flex items-center justify-center gap-1 py-1.5 rounded-lg font-semibold cursor-pointer transition ${
              mode === 'CREATE'
                ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-pistache-300 shadow-xs'
                : 'text-[#5c7361]'
            }`}
          >
            <UserPlus className="w-3.5 h-3.5" /> Nouveau membre
          </button>
        </div>
        )}

        {error && (
          <div className="p-2.5 rounded-xl bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-xs text-red-700 dark:text-red-300">
            {error}
          </div>
        )}
        {okMsg && (
          <div className="p-2.5 rounded-xl bg-pistache-50 border border-pistache-300 text-xs text-pistache-900 flex items-center gap-1.5">
            <CheckCircle2 className="w-3.5 h-3.5 text-pistache-600" /> {okMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Photo de profil */}
          <div className="flex items-center gap-4 p-3.5 rounded-2xl bg-[#f6f9f2] dark:bg-forest-800/60 border border-[#e3ecd9] dark:border-forest-700">
            <div className="relative shrink-0">
              {avatarUrl ? (
                <img
                  src={avatarUrl}
                  alt={fullName || 'Photo de profil'}
                  className="w-16 h-16 rounded-full object-cover border-2 border-pistache-500 shadow-xs"
                />
              ) : (
                <div className="w-16 h-16 rounded-full bg-gradient-to-br from-pistache-400 via-pistache-500 to-pistache-700 text-white font-bold text-lg flex items-center justify-center shadow-xs">
                  {getUserInitials(fullName || user.full_name)}
                </div>
              )}
              <label
                title="Importer une photo de profil"
                className="absolute -bottom-1 -right-1 w-7 h-7 rounded-full bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 flex items-center justify-center shadow cursor-pointer hover:opacity-90"
              >
                <Camera className="w-3.5 h-3.5" />
                <input type="file" accept="image/*" onChange={handlePhotoChange} className="hidden" />
              </label>
            </div>
            <div className="min-w-0 flex-1 space-y-1.5">
              <div className="text-xs font-bold text-[#14291a] dark:text-white">Photo de profil</div>
              <p className="text-[11px] text-[#5c7361] dark:text-slate-400">
                PNG, JPG ou WEBP — recadrée et optimisée automatiquement.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white dark:bg-forest-900 border border-[#dce6d2] dark:border-forest-700 hover:bg-pistache-50 text-[11px] font-semibold cursor-pointer">
                  <Camera className="w-3 h-3 text-pistache-700" />
                  {avatarUrl ? 'Changer la photo' : 'Ajouter une photo'}
                  <input type="file" accept="image/*" onChange={handlePhotoChange} className="hidden" />
                </label>
                {avatarUrl && (
                  <button
                    type="button"
                    onClick={() => setAvatarUrl('')}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] font-semibold text-red-700 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/40 cursor-pointer"
                  >
                    <Trash2 className="w-3 h-3" /> Retirer
                  </button>
                )}
              </div>
            </div>
          </div>

          <div className="space-y-3 text-xs">
            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">Nom &amp; Prénom</label>
              <input
                required
                disabled={nameLocked}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Ex: Claire Moreau"
                className="w-full px-3.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500"
              />
            </div>

            {serverSession?.usage !== 'ENTREPRISE' && <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">Rôle / Fonction</label>
              <select
                value={role}
                disabled={!!serverSession}
                onChange={(e) => setRole(e.target.value as any)}
                className="w-full px-3 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm"
              >
                <option value="EXPERT_COMPTABLE">Expert-Comptable (Signataire)</option>
                <option value="COLLABORATEUR">Collaborateur Comptable</option>
                <option value="DIRIGEANT">Dirigeant / Client</option>
              </select>
            </div>}

            <div>
              <label className="block font-semibold text-[#445949] dark:text-slate-300 mb-1">Email professionnel</label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="prenom.nom@cabinet.fr"
                className="w-full px-3.5 py-2 rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#fafbf8] dark:bg-forest-950 text-sm focus:outline-none focus:ring-2 focus:ring-pistache-500"
              />
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl text-xs font-semibold text-[#445949] dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-forest-800 cursor-pointer"
            >
              Annuler
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold bg-pistache-600 hover:bg-pistache-700 text-white cursor-pointer disabled:opacity-50"
            >
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
              {saving ? 'Enregistrement...' : mode === 'EDIT' ? 'Enregistrer le profil' : 'Créer le profil'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
