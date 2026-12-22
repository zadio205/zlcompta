import React, { useEffect, useState } from 'react'
import { Download, FileWarning, Loader2, ZoomIn, ZoomOut } from 'lucide-react'
import { downloadBlobFromUrl } from '../api/client'

interface Props {
  url: string
  filename: string
  mimeType?: string
  className?: string
}

interface PreviewInfoResponse {
  kind: 'pdf' | 'image' | 'text' | 'other'
  page_count: number
  pages: string[]
  filename?: string
  mime_type?: string
}

function resolvePageUrl(sourceUrl: string, returnedPath: string): string {
  if (/^https?:\/\//i.test(returnedPath)) return returnedPath
  try {
    if (/^https?:\/\//i.test(sourceUrl)) {
      const origin = new URL(sourceUrl).origin
      return `${origin}${returnedPath.startsWith('/') ? '' : '/'}${returnedPath}`
    }
  } catch {
    // fallback below
  }
  return returnedPath
}

export const GedFilePreview: React.FC<Props> = ({ url, filename, mimeType, className = 'w-full h-full' }) => {
  const [blobUrl, setBlobUrl] = useState<string>('')
  const [pdfPageUrls, setPdfPageUrls] = useState<string[]>([])
  const [textContent, setTextContent] = useState<string | null>(null)
  const [kind, setKind] = useState<'pdf' | 'image' | 'text' | 'other'>('pdf')
  const [zoom, setZoom] = useState<number>(1.0)
  const [loading, setLoading] = useState<boolean>(true)
  const [error, setError] = useState<string>('')
  const [brokenPages, setBrokenPages] = useState<Record<string, boolean>>({})
  const [imgBroken, setImgBroken] = useState<boolean>(false)
  const [downloading, setDownloading] = useState<boolean>(false)

  const handleDownload = async () => {
    setDownloading(true)
    setError('')
    try {
      await downloadBlobFromUrl(url, filename)
    } catch (err: any) {
      setError(err?.message || 'Erreur lors du téléchargement du fichier.')
    } finally {
      setDownloading(false)
    }
  }

  useEffect(() => {
    let active = true
    let createdUrl = ''
    const controller = new AbortController()

    const low = (filename || '').toLowerCase()
    const isImage = (mimeType || '').startsWith('image/') || /\.(png|jpe?g|webp|gif|bmp)$/.test(low)
    const isText =
      (mimeType || '').startsWith('text/') ||
      mimeType === 'application/xml' ||
      /\.(txt|xml|csv)$/.test(low)
    const isPdf = (mimeType || '').includes('pdf') || low.endsWith('.pdf') || (!isImage && !isText)

    setLoading(true)
    setError('')
    setBlobUrl('')
    setPdfPageUrls([])
    setTextContent(null)
    setZoom(1.0)
    setBrokenPages({})
    setImgBroken(false)

    ;(async () => {
      try {
        if (isPdf) {
          const previewInfoUrl = url.replace(/\/file(\?.*)?$/, '/preview-info')
          const infoRes = await fetch(previewInfoUrl, { signal: controller.signal })
          if (!infoRes.ok) {
            throw new Error(`Impossible de générer l’aperçu PDF (HTTP ${infoRes.status})`)
          }
          const info = (await infoRes.json()) as PreviewInfoResponse
          if (!active) return
          const resolvedPages = (info.pages || []).map((p) => resolvePageUrl(url, p))
          if (resolvedPages.length === 0) {
            throw new Error('Impossible de générer l’aperçu visuel de ce PDF.')
          }
          setKind('pdf')
          setPdfPageUrls(resolvedPages)
          return
        }

        const res = await fetch(url, { signal: controller.signal })
        if (!res.ok) {
          throw new Error(`Impossible de charger la pièce (HTTP ${res.status})`)
        }
        const rawBlob = await res.blob()
        if (!active) return

        if (isText) {
          const txt = await rawBlob.text()
          if (!active) return
          setKind('text')
          setTextContent(txt)
        } else if (isImage) {
          const typed = rawBlob.type.startsWith('image/') ? rawBlob : new Blob([rawBlob], { type: mimeType || 'image/png' })
          createdUrl = URL.createObjectURL(typed)
          setKind('image')
          setBlobUrl(createdUrl)
        } else {
          createdUrl = URL.createObjectURL(rawBlob)
          setKind('other')
          setBlobUrl(createdUrl)
        }
      } catch (err: any) {
        if (!active || err?.name === 'AbortError') return
        setError(err?.message || 'Erreur lors du chargement de l’aperçu.')
      } finally {
        if (active) setLoading(false)
      }
    })()

    return () => {
      active = false
      controller.abort()
      if (createdUrl) URL.revokeObjectURL(createdUrl)
    }
  }, [url, filename, mimeType])

  if (loading) {
    return (
      <div className={`${className} rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 flex flex-col items-center justify-center gap-2 text-xs text-[#5c7361]`}>
        <Loader2 className="w-5 h-5 animate-spin text-pistache-600" />
        <span>Chargement de l’aperçu « {filename} »…</span>
      </div>
    )
  }

  if (error) {
    return (
      <div className={`${className} rounded-xl border border-red-200 bg-red-50/70 p-4 flex flex-col items-center justify-center gap-2 text-center text-xs text-red-700`}>
        <FileWarning className="w-6 h-6" />
        <span className="font-semibold">{error}</span>
      </div>
    )
  }

  if (kind === 'pdf' && pdfPageUrls.length > 0) {
    return (
      <div className={`${className} flex flex-col overflow-hidden rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-[#f3f6f0] dark:bg-forest-950`}>
        <div className="shrink-0 flex items-center justify-between px-3 py-1.5 bg-white/95 dark:bg-forest-900 border-b border-[#dce6d2] dark:border-forest-800 text-[11px] text-[#5c7361]">
          <span className="font-semibold truncate pr-2">
            {pdfPageUrls.length} page{pdfPageUrls.length > 1 ? 's' : ''}
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={handleDownload}
              disabled={downloading}
              title="Télécharger la pièce"
              className="inline-flex items-center gap-1 px-2 py-0.5 mr-1 rounded border border-[#dce6d2] bg-white hover:bg-pistache-50 text-[#14291a] dark:bg-forest-800 dark:text-slate-200 text-[10px] font-semibold cursor-pointer disabled:opacity-50"
            >
              <Download className="w-3 h-3" /> {downloading ? '…' : 'Télécharger'}
            </button>
            <button
              type="button"
              onClick={() => setZoom((z) => Math.max(0.6, Number((z - 0.2).toFixed(1))))}
              aria-label="Réduire le zoom"
              className="p-1 rounded hover:bg-pistache-50 text-[#14291a] dark:text-slate-200"
            >
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <span className="min-w-[44px] text-center font-mono font-semibold text-[#14291a] dark:text-slate-200">
              {Math.round(zoom * 100)} %
            </span>
            <button
              type="button"
              onClick={() => setZoom((z) => Math.min(2.0, Number((z + 0.2).toFixed(1))))}
              aria-label="Augmenter le zoom"
              className="p-1 rounded hover:bg-pistache-50 text-[#14291a] dark:text-slate-200"
            >
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
        <div className="flex-1 overflow-auto p-3 space-y-3">
          {pdfPageUrls.map((pageUrl, idx) =>
            brokenPages[pageUrl] ? (
              <div
                key={pageUrl}
                className="mx-auto p-6 rounded-lg bg-amber-50 border border-amber-200 text-center text-xs text-amber-900"
              >
                <FileWarning className="w-5 h-5 mx-auto mb-1" />
                Page {idx + 1} indisponible à l’affichage. Utilisez le bouton « Télécharger ».
              </div>
            ) : (
              <img
                key={pageUrl}
                src={pageUrl}
                alt={`${filename} — page ${idx + 1}`}
                style={{ width: `${Math.round(zoom * 100)}%` }}
                onError={() => setBrokenPages((prev) => ({ ...prev, [pageUrl]: true }))}
                className="mx-auto max-w-none bg-white rounded-lg shadow-sm border border-[#dce6d2] block"
              />
            )
          )}
        </div>
      </div>
    )
  }

  if (kind === 'image' && blobUrl) {
    return (
      <div className={`${className} flex flex-col overflow-hidden rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900`}>
        <div className="shrink-0 flex items-center justify-between px-3 py-1.5 bg-[#f7faf4] dark:bg-forest-900 border-b border-[#dce6d2] dark:border-forest-800 text-[11px] text-[#5c7361]">
          <span className="truncate pr-2 font-semibold">{filename}</span>
          <button
            type="button"
            onClick={handleDownload}
            disabled={downloading}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-[#dce6d2] bg-white hover:bg-pistache-50 text-[#14291a] text-[10px] font-semibold cursor-pointer disabled:opacity-50"
          >
            <Download className="w-3 h-3" /> {downloading ? '…' : 'Télécharger'}
          </button>
        </div>
        <div className="flex-1 flex items-center justify-center overflow-auto p-2">
          {imgBroken ? (
            <div className="text-center text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-4">
              <FileWarning className="w-5 h-5 mx-auto mb-1" />
              Impossible d’afficher cette image. Utilisez « Télécharger ».
            </div>
          ) : (
            <img
              src={blobUrl}
              alt={filename}
              onError={() => setImgBroken(true)}
              className="max-w-full max-h-full object-contain rounded-lg"
            />
          )}
        </div>
      </div>
    )
  }

  if (kind === 'text' && textContent !== null) {
    return (
      <div className={`${className} flex flex-col overflow-hidden rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900`}>
        <div className="shrink-0 flex items-center justify-between px-3 py-1.5 bg-[#f7faf4] dark:bg-forest-900 border-b border-[#dce6d2] dark:border-forest-800 text-[11px] text-[#5c7361]">
          <span className="truncate pr-2 font-semibold">{filename}</span>
          <button
            type="button"
            onClick={handleDownload}
            disabled={downloading}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-[#dce6d2] bg-white hover:bg-pistache-50 text-[#14291a] text-[10px] font-semibold cursor-pointer disabled:opacity-50"
          >
            <Download className="w-3 h-3" /> {downloading ? '…' : 'Télécharger'}
          </button>
        </div>
        <pre className="flex-1 p-4 overflow-auto text-[11px] font-mono leading-relaxed text-[#14291a] dark:text-slate-200 whitespace-pre-wrap">
          {textContent}
        </pre>
      </div>
    )
  }

  return (
    <div className={`${className} rounded-xl border border-[#dce6d2] dark:border-forest-700 bg-white dark:bg-forest-900 flex flex-col items-center justify-center gap-2 p-4 text-xs text-[#5c7361]`}>
      <span>Aperçu indisponible pour « {filename} ».</span>
      <button
        type="button"
        onClick={handleDownload}
        disabled={downloading}
        className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-[#dce6d2] bg-[#f7faf4] hover:bg-pistache-50 text-[#14291a] text-xs font-semibold cursor-pointer disabled:opacity-50"
      >
        <Download className="w-3.5 h-3.5" /> {downloading ? 'Téléchargement…' : 'Télécharger la pièce'}
      </button>
    </div>
  )
}
