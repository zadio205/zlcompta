import React, { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Building2,
  CheckCircle2,
  CheckSquare,
  Database,
  Download,
  FolderOpen,
  HardDrive,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import { ExternalBackupCard } from './ExternalBackupCard'
import { isHosted } from '../utils/rights'

interface DossierStorageItem {
  id: number
  name: string
  siren: string
  folder: string
  relative_dir: string
  entries_count: number
  ged_count: number
  ged_files_count: number
  ged_disk_bytes: number
  previews_disk_bytes: number
  backups_count: number
}

interface BackupItem {
  filename: string
  rel_path?: string
  scope?: 'cabinet' | 'dossiers' | string
  company_ids?: number[]
  dossier_labels?: string[]
  size_bytes: number
  created_at: string
}

interface BackupRestoreModalProps {
  activeCompanyId?: number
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

function scopeBadge(b: BackupItem): { label: string; className: string } {
  if (b.scope === 'dossiers') {
    if (b.company_ids && b.company_ids.length === 1) {
      return {
        label: `dossier_${b.company_ids[0]}`,
        className: 'bg-pistache-100 dark:bg-pistache-500/20 text-pistache-800 dark:text-pistache-300',
      }
    }
    return {
      label: `Sélection (${b.company_ids?.length || 0})`,
      className: 'bg-emerald-100 dark:bg-emerald-500/20 text-emerald-800 dark:text-emerald-300',
    }
  }
  return {
    label: 'Cabinet',
    className: 'bg-[#edf2e6] dark:bg-forest-700 text-[#445949] dark:text-slate-300',
  }
}

export const BackupRestoreModal: React.FC<BackupRestoreModalProps> = ({
  activeCompanyId,
  onClose,
  onDataChanged,
}) => {
  const [info, setInfo] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState<string | null>(null)
  const [tab, setTab] = useState<'dossiers' | 'cabinet'>('dossiers')
  const [selectedIds, setSelectedIds] = useState<number[]>(activeCompanyId ? [activeCompanyId] : [])
  const [selectionInitialized, setSelectionInitialized] = useState(false)
  const [banner, setBanner] = useState<{ type: 'success' | 'error'; text: string } | null>(null)
  const [pendingRestoreFile, setPendingRestoreFile] = useState<File | null>(null)
  const [passphrase, setPassphrase] = useState('')
  const [confirmReset, setConfirmReset] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const encryptedRestore = !!pendingRestoreFile?.name.toLowerCase().endsWith('.zlbak')
  const dossiers: DossierStorageItem[] = info?.dossiers || []

  const refreshInfo = async () => {
    setLoading(true)
    try {
      const data = await api.getSystemInfo()
      setInfo(data)
      const available: DossierStorageItem[] = data?.dossiers || []
      if (!selectionInitialized) {
        if (activeCompanyId && available.some((d) => d.id === activeCompanyId)) {
          setSelectedIds([activeCompanyId])
        } else if (available.length > 0) {
          setSelectedIds([available[0].id])
        }
        setSelectionInitialized(true)
      } else {
        setSelectedIds((prev) => prev.filter((id) => available.some((d) => d.id === id)))
      }
    } catch (e: any) {
      setBanner({ type: 'error', text: e.message || 'Impossible de lire les informations système.' })
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    refreshInfo()
  }, [])

  const toggleCompanyId = (id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id].sort((a, b) => a - b)))
  }

  const handleSelectActive = () => {
    if (activeCompanyId && dossiers.some((d) => d.id === activeCompanyId)) {
      setSelectedIds([activeCompanyId])
    }
  }

  const handleSelectAll = () => setSelectedIds(dossiers.map((d) => d.id))
  const handleSelectNone = () => setSelectedIds([])

  const handleCreateDossiersLocal = async () => {
    if (selectedIds.length === 0) return
    setBusy('snapshot-dossiers')
    setBanner(null)
    try {
      const res = await api.createDossiersLocalBackup(selectedIds)
      const folderLabel = res.backup?.rel_path || res.backup?.filename
      setBanner({
        type: 'success',
        text: `Instantané par dossier créé : ${folderLabel} (${fmtSize(res.backup?.size_bytes)}, ${res.backup?.ged_files_count ?? 0} pièce(s) GED).`,
      })
      await refreshInfo()
    } catch (e: any) {
      setBanner({ type: 'error', text: e.message || 'Échec de la création de la sauvegarde par dossier.' })
    } finally {
      setBusy(null)
    }
  }

  const handleCreateLocal = async () => {
    setBusy('snapshot')
    setBanner(null)
    try {
      const res = await api.createLocalBackup()
      setBanner({
        type: 'success',
        text: `Instantané cabinet créé : ${res.backup?.rel_path || res.backup?.filename} (${fmtSize(res.backup?.size_bytes)}).`,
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
      const res = await api.restoreBackup(pendingRestoreFile, passphrase)
      setPassphrase('')
      setPendingRestoreFile(null)
      if (res.scope === 'dossiers') {
        const firstRestored = res.restored_dossiers?.[0]?.id
        setBanner({
          type: 'success',
          text: `${res.message || `${res.restored_count} dossier(s) restauré(s).`} Copie de sécurité : ${res.safety_backup || 'aucune'}.`,
        })
        await refreshInfo()
        onDataChanged(firstRestored)
      } else {
        setBanner({
          type: 'success',
          text: `${res.message || 'Sauvegarde cabinet restaurée.'} (${res.companies_count} dossier(s)) Sauvegarde de sécurité conservée : ${res.safety_backup || 'aucune'}.`,
        })
        await refreshInfo()
        onDataChanged()
      }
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
      <div className="w-full max-w-3xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-forest-900 border border-[#dfe8d5] dark:border-forest-700 shadow-2xl">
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
                ZLCompta v{info?.version || '0.0.4'} • Stockage local (SQLite WAL) • Classé par dossier_&lt;id&gt;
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
              <div className="text-[11px] text-[#5c7361] dark:text-slate-400">Taille totale</div>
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

          {/* Sélecteur d'onglets */}
          <div className="flex items-center gap-1 p-1 rounded-xl bg-[#f2f6ec] dark:bg-forest-800/80 border border-[#e3ecd9] dark:border-forest-700">
            <button
              type="button"
              onClick={() => setTab('dossiers')}
              className={`flex-1 inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg text-xs font-semibold transition cursor-pointer ${
                tab === 'dossiers'
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-white shadow-xs'
                  : 'text-[#5c7361] dark:text-slate-400 hover:text-[#14291a] dark:hover:text-white'
              }`}
            >
              <FolderOpen className="w-3.5 h-3.5 text-pistache-600" />
              Par dossier (au choix)
            </button>
            <button
              type="button"
              onClick={() => setTab('cabinet')}
              className={`flex-1 inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg text-xs font-semibold transition cursor-pointer ${
                tab === 'cabinet'
                  ? 'bg-white dark:bg-forest-900 text-[#14291a] dark:text-white shadow-xs'
                  : 'text-[#5c7361] dark:text-slate-400 hover:text-[#14291a] dark:hover:text-white'
              }`}
            >
              <Building2 className="w-3.5 h-3.5 text-pistache-600" />
              Cabinet complet
            </button>
          </div>

          {/* Sauvegarde sélective par dossier(s) */}
          {tab === 'dossiers' ? (
            <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="w-4 h-4 text-pistache-600" />
                  <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                    Sauvegarder les dossiers choisis
                  </h3>
                </div>
                <div className="flex items-center gap-2 text-[11px]">
                  {activeCompanyId && dossiers.some((d) => d.id === activeCompanyId) && (
                    <button
                      type="button"
                      onClick={handleSelectActive}
                      className="px-2 py-1 rounded-md border border-[#dfe8d5] dark:border-forest-700 hover:bg-[#f4f7f0] dark:hover:bg-forest-800 text-[#445949] dark:text-slate-300 cursor-pointer"
                    >
                      Dossier actif
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={handleSelectAll}
                    className="px-2 py-1 rounded-md border border-[#dfe8d5] dark:border-forest-700 hover:bg-[#f4f7f0] dark:hover:bg-forest-800 text-[#445949] dark:text-slate-300 cursor-pointer"
                  >
                    Tout sélectionner
                  </button>
                  <button
                    type="button"
                    onClick={handleSelectNone}
                    className="px-2 py-1 rounded-md border border-[#dfe8d5] dark:border-forest-700 hover:bg-[#f4f7f0] dark:hover:bg-forest-800 text-[#445949] dark:text-slate-300 cursor-pointer"
                  >
                    Aucun
                  </button>
                </div>
              </div>

              <p className="text-xs text-[#5c7361] dark:text-slate-400">
                Chaque dossier est classé dans son propre répertoire{' '}
                <code className="font-mono text-[11px]">dossiers/dossier_&lt;id&gt;/</code>. L’archive générée ne
                contient que les écritures, tables métier et pièces GED des dossiers cochés.
              </p>

              {dossiers.length === 0 ? (
                <div className="rounded-xl bg-[#fafbf8] dark:bg-forest-950/40 border border-dashed border-[#dfe8d5] dark:border-forest-700 p-4 text-xs text-center text-[#5c7361] dark:text-slate-400">
                  {loading ? 'Chargement des dossiers…' : 'Aucun dossier disponible.'}
                </div>
              ) : (
                <div className="max-h-56 overflow-y-auto divide-y divide-[#eef3e8] dark:divide-forest-800 rounded-xl border border-[#e6ece0] dark:border-forest-800">
                  {dossiers.map((d) => {
                    const checked = selectedIds.includes(d.id)
                    return (
                      <label
                        key={d.id}
                        className={`flex items-center justify-between gap-3 px-3 py-2.5 text-xs cursor-pointer transition ${
                          checked
                            ? 'bg-pistache-50/70 dark:bg-pistache-500/10'
                            : 'hover:bg-[#f8faf5] dark:hover:bg-forest-800/50'
                        }`}
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleCompanyId(d.id)}
                            className="sr-only"
                          />
                          {checked ? (
                            <CheckSquare className="w-4 h-4 text-pistache-600 shrink-0" />
                          ) : (
                            <Square className="w-4 h-4 text-[#8ea192] shrink-0" />
                          )}
                          <span className="font-mono text-[10px] font-semibold px-1.5 py-0.5 rounded bg-[#eaf1e1] dark:bg-forest-700 text-[#2b4c26] dark:text-pistache-300 shrink-0">
                            {d.folder}
                          </span>
                          <div className="min-w-0">
                            <div className="font-semibold text-[#14291a] dark:text-white truncate">{d.name}</div>
                            <div className="text-[11px] text-[#5c7361] dark:text-slate-400 font-mono">
                              SIREN {d.siren}
                            </div>
                          </div>
                        </div>
                        <div className="flex items-center gap-3 text-[11px] text-[#5c7361] dark:text-slate-400 shrink-0">
                          <span>{d.entries_count} écr.</span>
                          <span>{d.ged_count} GED</span>
                          <span className="font-mono">{fmtSize(d.ged_disk_bytes)}</span>
                        </div>
                      </label>
                    )
                  })}
                </div>
              )}

              <div className="flex flex-wrap gap-2 pt-1">
                {selectedIds.length > 0 ? (
                  <a
                    href={api.getDossiersBackupDownloadUrl(selectedIds)}
                    download
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 transition"
                  >
                    <Download className="w-3.5 h-3.5" />
                    Télécharger les dossiers choisis (.zip) — {selectedIds.length}
                  </a>
                ) : (
                  <button
                    type="button"
                    disabled
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-[#14291a]/40 text-white cursor-not-allowed"
                  >
                    <Download className="w-3.5 h-3.5" />
                    Télécharger les dossiers choisis (.zip)
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy !== null || selectedIds.length === 0}
                  onClick={handleCreateDossiersLocal}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold border border-[#dfe8d5] dark:border-forest-700 bg-[#f6f9f2] dark:bg-forest-800 text-[#14291a] dark:text-pistache-300 hover:bg-pistache-100/60 transition cursor-pointer disabled:opacity-50"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${busy === 'snapshot-dossiers' ? 'animate-spin' : ''}`} />
                  Instantané local (dossiers choisis)
                </button>
              </div>
            </div>
          ) : (
            <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="w-4 h-4 text-pistache-600" />
                  <h3 className="text-sm font-bold text-[#14291a] dark:text-white">
                    Exporter une sauvegarde cabinet complète
                  </h3>
                </div>
                <span className="text-[11px] text-[#5c7361] dark:text-slate-400">Copie à chaud cohérente</span>
              </div>
              <p className="text-xs text-[#5c7361] dark:text-slate-400">
                L'archive complète (.zip) inclut la base comptable SQLite, tous les dossiers{' '}
                <code className="font-mono text-[11px]">dossiers/dossier_&lt;id&gt;/</code> et vos millésimes fiscaux
                personnalisés. Elle contient aussi la clé qui déchiffre vos identifiants bancaires et EDI :{' '}
                <strong>ce fichier n’est pas chiffré</strong>, rangez-le dans un endroit protégé.
              </p>
              <div className="flex flex-wrap gap-2">
                <a
                  href={api.getBackupDownloadUrl('zip')}
                  download
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 hover:opacity-90 transition"
                >
                  <Download className="w-3.5 h-3.5" />
                  Télécharger sauvegarde cabinet (.zip)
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
                  Créer un instantané cabinet
                </button>
              </div>
            </div>
          )}

          {info && !isHosted() && <ExternalBackupCard status={info.external_backup} onChanged={refreshInfo} />}

          {/* Restauration (auto-détection dossier(s) vs cabinet complet) */}
          <div className="rounded-2xl border border-[#e6ece0] dark:border-forest-800 p-4 space-y-3">
            <div className="flex items-center gap-2">
              <Upload className="w-4 h-4 text-pistache-600" />
              <h3 className="text-sm font-bold text-[#14291a] dark:text-white">Restaurer une sauvegarde</h3>
            </div>
            <p className="text-xs text-[#5c7361] dark:text-slate-400">
              Une archive <strong>par dossier(s)</strong> (.zip) restaure uniquement les dossiers inclus{' '}
              <strong>sans toucher aux autres dossiers</strong>. Une archive <strong>cabinet complet</strong> (.zip ou
              .db) remplace l’ensemble de la base (une copie de sécurité automatique est créée avant tout remplacement).
            </p>
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip,.db,.sqlite,.sqlite3,.zlbak"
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
                Choisir un fichier de sauvegarde (.zip, .db ou .zlbak)
              </button>
            ) : (
              <div className="rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 p-3.5 space-y-2.5">
                <div className="text-xs text-amber-900 dark:text-amber-200">
                  <strong>Confirmer la restauration :</strong> le fichier{' '}
                  <span className="font-mono font-semibold">{pendingRestoreFile.name}</span> (
                  {fmtSize(pendingRestoreFile.size)}) va être analysé et restauré (dossiers ciblés uniquement s’il
                  s’agit d’une archive par dossier, ou cabinet complet sinon).
                </div>
                {encryptedRestore && (
                  <label className="block text-xs text-amber-900 dark:text-amber-200 space-y-1">
                    <span>Phrase de passe de la copie chiffrée</span>
                    <input
                      type="password"
                      autoComplete="off"
                      value={passphrase}
                      onChange={(e) => setPassphrase(e.target.value)}
                      className="w-full px-2.5 py-2 rounded-lg border border-amber-300 dark:border-amber-700 bg-white dark:bg-forest-800"
                    />
                  </label>
                )}
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={busy !== null || (encryptedRestore && !passphrase)}
                    onClick={handleConfirmRestore}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-amber-600 text-white hover:bg-amber-700 cursor-pointer disabled:opacity-50"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    {busy === 'restore' ? 'Restauration...' : 'Oui, restaurer maintenant'}
                  </button>
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => {
                      setPendingRestoreFile(null)
                      setPassphrase('')
                    }}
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
              <div className="max-h-44 overflow-y-auto divide-y divide-[#eef3e8] dark:divide-forest-800">
                {info.backups.map((b: BackupItem) => {
                  const badge = scopeBadge(b)
                  const dlKey = b.rel_path || b.filename
                  return (
                    <div key={dlKey} className="py-2 flex items-center justify-between gap-2 text-xs">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span
                            className={`text-[10px] font-semibold px-1.5 py-0.5 rounded shrink-0 ${badge.className}`}
                          >
                            {badge.label}
                          </span>
                          <span className="font-mono font-medium text-[#14291a] dark:text-white truncate">
                            {b.filename}
                          </span>
                        </div>
                        <div className="text-[11px] text-[#5c7361] dark:text-slate-400 mt-0.5 truncate">
                          {fmtDate(b.created_at)} • {fmtSize(b.size_bytes)}
                          {b.dossier_labels && b.dossier_labels.length > 0 ? ` • ${b.dossier_labels.join(', ')}` : ''}
                        </div>
                      </div>
                      <a
                        href={api.getLocalBackupDownloadUrl(dlKey)}
                        download
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#dfe8d5] dark:border-forest-700 text-[11px] font-semibold hover:bg-[#f4f7f0] dark:hover:bg-forest-800 shrink-0"
                      >
                        <Download className="w-3 h-3" />
                        Télécharger
                      </a>
                    </div>
                  )
                })}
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
