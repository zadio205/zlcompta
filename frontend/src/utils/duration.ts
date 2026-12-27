/** 90 → « 1 h 30 » */
export const fmtDuration = (minutes: number): string => {
  const h = Math.floor(minutes / 60)
  const m = Math.round(minutes % 60)
  if (!h) return `${m} min`
  return m ? `${h} h ${String(m).padStart(2, '0')}` : `${h} h`
}

/**
 * Durée tapée au clavier, en minutes : « 1h30 », « 1:30 », « 1,5 » (heures) ou « 45 » (minutes).
 * Un nombre entier inférieur à 10 est compris en heures. Null si elle est illisible ou hors d'une journée.
 */
export const parseDuration = (text: string): number | null => {
  const t = text.trim().toLowerCase().replace(/\s+/g, '').replace(',', '.')
  let minutes: number
  let match: RegExpMatchArray | null
  if ((match = t.match(/^(\d{1,2})(?:h|:)(\d{1,2})?(?:mn|min|m)?$/))) {
    if (Number(match[2] || 0) > 59) return null
    minutes = Number(match[1]) * 60 + Number(match[2] || 0)
  } else if ((match = t.match(/^(\d+)(?:mn|min|m)$/))) minutes = Number(match[1])
  else if (/^\d+$/.test(t)) minutes = Number(t) < 10 ? Number(t) * 60 : Number(t)
  else if (/^\d*\.\d+h?$/.test(t)) minutes = Math.round(parseFloat(t) * 60)
  else return null
  return minutes >= 1 && minutes <= 1440 ? minutes : null
}
