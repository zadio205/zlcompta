import React, { useEffect, useState } from 'react'

interface Props {
  /** Adresse du PDF ; vide tant que le document n'est pas choisi. */
  url: string
  title: string
  loadingLabel: string
  errorLabel: string
  onReady?: (ready: boolean) => void
}

/** Affiche un PDF produit par le serveur, ou le motif du refus s'il ne peut pas être produit. */
export const PdfPreview: React.FC<Props> = ({ url, title, loadingLabel, errorLabel, onReady }) => {
  const [pdf, setPdf] = useState({ url: '', error: '' })

  useEffect(() => {
    let current = true
    let objectUrl = ''
    setPdf({ url: '', error: '' })
    onReady?.(false)
    if (!url) return
    fetch(url)
      .then(async (res) => {
        if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || errorLabel)
        const blob = await res.blob()
        if (!current) return
        objectUrl = URL.createObjectURL(blob)
        setPdf({ url: objectUrl, error: '' })
        onReady?.(true)
      })
      .catch((err) => current && setPdf({ url: '', error: err.message }))
    return () => {
      current = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [url])

  if (pdf.error) {
    return <p className="p-3 rounded-xl bg-amber-50 dark:bg-amber-500/10 border border-amber-300 text-xs text-amber-900 dark:text-amber-200">{pdf.error}</p>
  }
  if (!pdf.url) return <p className="text-xs text-[#5c7361]">{loadingLabel}</p>
  return (
    <iframe
      title={title}
      src={`${pdf.url}#navpanes=0&view=FitH`}
      className="w-full h-[80vh] rounded-xl border border-[#e6ece0] dark:border-forest-800"
    />
  )
}
