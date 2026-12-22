import React, { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  Download,
  FolderOpen,
  HardDrive,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api/client'

interface BackupRestoreModalProps {
  onClose: () => void
  onDataChanged: (selectCompanyId?: number) => void
}

function fmtSize(bytes: number): string {
  if (!bytes || bytes < 1024) return `${bytes || 0} o`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} Ko`
  return `${(bytes / (1024 * 1024)).toFixed(2)} Mo`
}

function fmtDate(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('fr-FR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export const BackupRestoreModal: React.FC<BackupRestoreModalProps> = ({ onClose, onDataChanged }) => {
  const [info, setInfo] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState<string | null>(null)
  const [banner, setBanner] = useState<{ type: 'success' | 'error'; text: string } | null>(null)
  const [pendingRestoreFile, setPendingRestoreFile] = useState<File | null>(null)
  const [confirmReset, setConfirmReset] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const refreshInfo = async () => {
    setLoading(true)
    try {
      const data = await api.getSystemInfo()
      setInfo(data)
    } catch (e: any) {
      setBanner({ type: 'error', text: e.message || 'Impossible de lire les informations système.' })
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    refreshInfo()
  }, [])

  const handleCreateLocal = async () => {
    setBusy('snapshot')
    setBanner(null)
    try {
      const res = await api.createLocalBackup()
      setBanner({
        type: 'success',
        text: `Instantané local créé : ${res.backup?.filename} (${fmtSize(res.backup?.size_bytes)}).`,
      })
      await refreshInfo()
    } catch (e: any) {
      setBanner({ type: 'error', text: e.message || 'Échec de la création de la sauvegarde.' })
    } finally {
      setBusy(null)
    }
  }

  const handleConfirmRestore = async () => {
    if (!pendingRestoreFile) return
    setBusy('restore')
    setBanner(null)
    try {
      const res = await api.restoreBackup(pendingRestoreFile)
      setPendingRestoreFile(null)
      setBanner({
        type: 'success',
        text: `Sauvegarde restaurée (${res.companies_count} dossier(s)). Sauvegarde de sécurité conservée : ${res.safety_backup || 'aucune'}.`,
      })
      await refreshInfo()
      onDataChanged()
    } catch (e: any) {
      setBanner({ type: 'error', text: e.message || 'Impossible de restaurer cette sauvegarde.' })
    } finally {
      setBusy(null)
    }
  }

  const handleSeedDemo = async () => {
    setBusy('seed')
    setBanner(null)
    try {
      const res = await api.seedDemoCompanies()
      setBanner({ type: 'success', text: res.message || 'Dossiers de démonstration prêts.' })
      await refreshInfo()
      const firstId = res.created?.[0]?.id
      onDataChanged(firstId)
    } catch (e: any) {
      setBanner({ type: 'error', text: e.message || 'Erreur lors du chargement des dossiers démo.' })
    } finally {
      setBusy(null)
    }
  }

  const handleReset = async () => {
    setBusy('reset')
    setBanner(null)
    try {
      const res = await api.resetDatabase()
      setConfirmReset(false)
      setBanner({
        type: 'success',
        text: `Base réinitialisée à neuf. Sauvegarde de sécurité : ${res.safety_backup || 'aucune'}.`,
      })
      await refreshInfo()
      onDataChanged()
    } catch (e: any) {
      setBanner({ type: 'error', text: e.message || 'Échec de la réinitialisation.' })
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-xs p-4">
      <div className="w-full max-w-2xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 shadow-2xl">
        {/* Header */}
        <div className="px-6 py-4 border-b border-[#e6ece0] dark:border-forest-800 flex items-center justify-between sticky top-0 bg-white dark:bg-forest-900 z-10">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-pistache-100 dark:bg-pistache-500/15 text-pistache-700 dark:text-pistache-400 flex items-center justify-center">
              <Database className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-base font-bold text-[#14291a] dark:text-white">
                Sauvegarde, Restauration & Base de données
              </h2>
              <p className="text-xs text-[#5c7361] dark:text-slate-400">
                ZLCompta v{info?.version || '0.0.2'} • Stockage local chiffré par le poste macOS (SQLite WAL)
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-[#5c7361] hover:bg-[#f4f7f0] dark:hover:bg-forest-800 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-6 space-y-5">
          {banner && (
            <div
              className={`p-3.5 rounded-xl text-xs flex items-start gap-2.5 border ${
                banner.type === 'success'
                  ? 'bg-pistache-50 dark:bg-pistache-950/30 border-pistache-200 dark:border-pistache-800 text-[#14291a] dark:text-pistache-200'
                  : 'bg-red-50 dark:bg-red-950/30 border-red-200 dark:border-red-800 text-red-700 dark:text-red-300'
              }`}
            >
              {banner.type === 'success' ? (
                <CheckCircle2 className="w-4 h-4 text-pistache-600 shrink-0 mt-0.5" />
              ) : (
                <AlertTriangle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
              )}
              <span>{banner.text}</span>
            </div>
          )}

          {/* KPIs & Storage path */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="rounded-xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#e3ecd9] dark:border-forest-700 p-3">
              <div className="text-[11px] text-[#5c7361] dark:text-slate-400">Dossiers</div>
              <div className="text-lg font-bold text-[#14291a] dark:text-white mt-0.5">
                {loading ? '…' : info?.companies_count ?? 0}
              </div>
            </div>
            <div className="rounded-xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#e3ecd9] dark:border-forest-700 p-3">
              <div className="text-[11px] text-[#5c7361] dark:text-slate-400">Écritures</div>
              <div className="text-lg font-bold text-[#14291a] dark:text-white mt-0.5">
                {loading ? '…' : info?.entries_count ?? 0}
              </div>
            </div>
            <div className="rounded-xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#e3ecd9] dark:border-forest-700 p-3">
              <div className="text-[11px] text-[#5c7361] dark:text-slate-400">Pièces GED</div>
              <div className="text-lg font-bold text-[#14291a] dark:text-white mt-0.5">
                {loading ? '…' : info?.ged_count ?? 0}
              </div>
            </div>
            <div className="rounded-xl bg-[#f6f9f2] dark:bg-forest-800/70 border border-[#e3ecd9] dark:border-forest-700 p-3">
              <div className="text-[11px] text-[#5c7361] dark:text-slate-400">Taille base</div>
              <div className="text-lg font-bold text-[#14291a] dark:text-white mt-0.5">
                {loading ? '…' : fmtSize((info?.db_size_bytes || 0) + (info?.ged_disk_bytes || 0))}
              </div>
            </div>
          </div>

          {info?.data_dir && (
            <div className="rounded-xl bg-[#fafbf8] dark:bg-forest-950/60 border border-[#e6ece0] dark:border-forest-800 px-3.5 py-2.5 flex items-center gap-2 text-xs text-[#445949] dark:text-slate-300">
              <FolderOpen className="w-4 h-4 text-pistache-600 shrink-0" />
              <span className="font-semibold shrink-0">Dossier données :</span>
              <code className="font-mono text-[11px] truncate">{info.data_dir}</code>
            </div>
          )}

          {/* Sauvegarde */}
          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <ShieldCheck className="w-4 h-4 text-pistache-600" />
                <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Exporter une sauvegarde</h3>
              </div>
              <span className="text-[11px] text-[#5c7361] dark:text-slate-400">Copie à chaud cohérente</span>
            </div>
            <p className="text-xs text-[#5c7361] dark:text-slate-400">
              L'archive complète (.zip) inclut la base comptable SQLite, toutes vos pièces justificatives GED et vos
              millésimes fiscaux personnalisés.
            </p>
            <div className="flex flex-wrap gap-2">
              <a
                href={api.getBackupDownloadUrl('zip')}
                download
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 transition"
              >
                <Download className="w-3.5 h-3.5" />
                Télécharger sauvegarde complète (.zip)
              </a>
              <a
                href={api.getBackupDownloadUrl('db')}
                download
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold border border-[#dfe8d5] dark:border-forest-700 bg-white dark:bg-forest-800 text-[#14291a] dark:text-white hover:bg-[#f4f7f0] dark:hover:bg-forest-700 transition"
              >
                <HardDrive className="w-3.5 h-3.5 text-pistache-600" />
                Export base SQLite (.db)
              </a>
              <button
                type="button"
                disabled={busy !== null}
                onClick={handleCreateLocal}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold border border-[#dfe8d5] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[#14291a] dark:text-pistache-300 hover:bg-pistache-100/60 transition cursor-pointer disabled:opacity-50"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${busy === 'snapshot' ? 'animate-spin' : ''}`} />
                Créer un instantané local
              </button>
            </div>
          </div>

          {/* Restauration */}
          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
            <div className="flex items-center gap-2">
              <Upload className="w-4 h-4 text-pistache-600" />
              <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Restaurer une sauvegarde</h3>
            </div>
            <p className="text-xs text-[#5c7361] dark:text-slate-400">
              Importez un fichier <code className="font-mono">.zip</code> ou <code className="font-mono">.db</code>{' '}
              ZLCompta. Une copie de sécurité automatique de vos données actuelles est créée avant tout remplacement.
            </p>
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip,.db,.sqlite,.sqlite3"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0] || null
                setPendingRestoreFile(f)
                e.target.value = ''
              }}
            />
            {!pendingRestoreFile ? (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold border border-dashed border-pistache-400 dark:border-pistache-600 bg-pistache-50/50 dark:bg-pistache-500/10 text-[#14291a] dark:text-pistache-300 hover:bg-pistache-100/60 transition cursor-pointer"
              >
                <Upload className="w-3.5 h-3.5" />
                Choisir un fichier de sauvegarde (.zip ou .db)
              </button>
            ) : (
              <div className="rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 p-3.5 space-y-2.5">
                <div className="text-xs text-amber-900 dark:text-amber-200">
                  <strong>Confirmer la restauration :</strong> le fichier{' '}
                  <span className="font-mono font-semibold">{pendingRestoreFile.name}</span> (
                  {fmtSize(pendingRestoreFile.size)}) va remplacer la base courante.
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={handleConfirmRestore}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-amber-600 text-white hover:bg-amber-700 cursor-pointer disabled:opacity-50"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    {busy === 'restore' ? 'Restauration...' : 'Oui, restaurer maintenant'}
                  </button>
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => setPendingRestoreFile(null)}
                    className="px-3 py-1.5 rounded-lg text-xs font-medium text-[#445949] dark:text-slate-300 hover:bg-white/70 cursor-pointer"
                  >
                    Annuler
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Historique des instantanés locaux */}
          {info?.backups && info.backups.length > 0 && (
            <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                  Instantanés locaux récents ({info.backups_count})
                </h3>
                <span className="text-[11px] text-[#5c7361] dark:text-slate-400">Vos instantanés ne sont jamais effacés</span>
              </div>
              <div className="max-h-36 overflow-y-auto divide-y divide-[#eef3e8] dark:divide-forest-800">
                {info.backups.map((b: any) => (
                  <div key={b.filename} className="py-2 flex items-center justify-between gap-2 text-xs">
                    <div className="min-w-0">
                      <div className="font-mono font-medium text-[#14291a] dark:text-white truncate">{b.filename}</div>
                      <div className="text-[11px] text-[#5c7361] dark:text-slate-400">
                        {fmtDate(b.created_at)} • {fmtSize(b.size_bytes)}
                      </div>
                    </div>
                    <a
                      href={api.getLocalBackupDownloadUrl(b.filename)}
                      download
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 text-[11px] font-semibold hover:bg-[#f4f7f0] dark:hover:bg-forest-800 shrink-0"
                    >
                      <Download className="w-3 h-3" />
                      Télécharger
                    </a>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Démonstration & Réinitialisation */}
          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={busy !== null}
                onClick={handleSeedDemo}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-pistache-100 dark:bg-pistache-500/15 text-[#14291a] dark:text-pistache-300 hover:bg-pistache-200/80 transition cursor-pointer disabled:opacity-50"
              >
                <Sparkles className="w-3.5 h-3.5 text-pistache-700 dark:text-pistache-400" />
                {busy === 'seed' ? 'Chargement...' : 'Charger les dossiers de démonstration'}
              </button>
            </div>

            {!confirmReset ? (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => setConfirmReset(true)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold text-red-700 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/30 transition cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" />
                Réinitialiser (base vierge)
              </button>
            ) : (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={handleReset}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-semibold bg-red-600 text-white hover:bg-red-700 cursor-pointer"
                >
                  {busy === 'reset' ? 'Réinitialisation...' : 'Confirmer la remise à zéro'}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmReset(false)}
                  className="px-2.5 py-1.5 rounded-lg text-xs text-[#5c7361] hover:bg-[#f4f7f0] cursor-pointer"
                >
                  Annuler
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
