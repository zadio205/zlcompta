import React, { useId } from 'react'

export interface ZlLogoProps {
  /** 'badge' enveloppe le monogramme dans un cartouche blanc contrasté (clair & sombre). */
  variant?: 'badge' | 'mark'
  className?: string
  onClick?: () => void
  title?: string
}

export const ZL_PATH_Z =
  'M 24 27.5 L 54.0 27.5 C 60.8 27.5 62.2 33.2 56.8 39.0 L 31.8 58.3 L 55.8 58.3 L 49.0 69.5 L 18.5 69.5 C 11.8 69.5 10.6 64.0 16.0 58.7 L 41.2 38.5 L 15.5 38.5 Z'

export const ZL_PATH_L =
  'M 62.8 27.5 L 74.2 27.5 L 69.9 58.3 L 76.4 58.3 C 73.0 62.7 69.0 66.5 64.0 69.5 L 56.8 69.5 Z'

export const ZL_PATH_SWOOSH =
  'M 85.2 18.5 C 97.6 16.8 104.2 23.6 101.6 35.8 C 99.7 44.2 95.6 51.8 90.6 58.3 L 98.4 58.3 L 90.0 69.5 L 81.6 69.5 C 71.2 79.8 58.6 86.5 49.6 86.5 C 43.2 86.5 41.4 81.0 43.0 72.2 L 48.6 72.2 C 50.2 77.0 54.4 77.8 60.8 74.8 C 70.6 70.4 80.4 60.4 87.2 48.2 C 93.2 37.6 95.6 27.8 92.5 22.6 C 90.9 19.9 88.4 18.8 85.2 18.5 Z'

export const ZL_PATH_ARC =
  'M 65.5 26.0 C 75.5 14.5 89.2 8.4 98.5 10.4 C 105.5 11.9 107.2 19.4 103.8 27.8 C 103.5 20.4 100.2 15.1 93.8 14.0 C 84.8 12.4 74.5 17.4 65.5 26.0 Z'

export const ZlLogo: React.FC<ZlLogoProps> = ({
  variant = 'badge',
  className = '',
  onClick,
  title,
}) => {
  const rawUid = useId()
  const uid = rawUid.replace(/:/g, '')
  const pistacheId = `${uid}-pistache`
  const forestId = `${uid}-forest`

  const svg = (
    <svg
      viewBox="0 0 120 96"
      className={variant === 'mark' ? `block ${className}`.trim() : 'w-full h-full block'}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={pistacheId} x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#89c724" />
          <stop offset="100%" stopColor="#699e14" />
        </linearGradient>
        <linearGradient id={forestId} x1="80%" y1="0%" x2="20%" y2="100%">
          <stop offset="0%" stopColor="#164f1d" />
          <stop offset="100%" stopColor="#08290c" />
        </linearGradient>
      </defs>
      <path d={ZL_PATH_Z} fill={`url(#${pistacheId})`} />
      <path d={ZL_PATH_L} fill={`url(#${pistacheId})`} />
      <path d={ZL_PATH_SWOOSH} fill={`url(#${forestId})`} />
      <path d={ZL_PATH_ARC} fill={`url(#${pistacheId})`} />
    </svg>
  )

  if (variant === 'mark') {
    return (
      <span
        onClick={onClick}
        title={title}
        className="inline-flex items-center justify-center shrink-0 select-none"
      >
        {svg}
      </span>
    )
  }

  return (
    <div
      onClick={onClick}
      title={title}
      className={`inline-flex items-center justify-center bg-gradient-to-br from-white to-[#f4f9ec] border border-[#dce6d2] dark:border-white/15 shadow-sm p-1 shrink-0 select-none ${className}`.trim()}
    >
      {svg}
    </div>
  )
}
