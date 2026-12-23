import type { MouseEvent } from 'react'

/**
 * À poser en `onClickCapture` sur un bouton qui enregistre une saisie répétable : ignore le second clic d'un double-clic.
 * L'état d'envoi en cours n'y suffit pas : le serveur local répond souvent avant ce second clic.
 * Un nouveau clic volontaire, plus tard, repart à `detail === 1`.
 */
export const ignoreSecondClick = (e: MouseEvent) => {
  if (e.detail < 2) return
  e.preventDefault()
  e.stopPropagation()
}
