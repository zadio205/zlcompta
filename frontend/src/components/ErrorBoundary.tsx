import React from 'react'
import { AlertTriangle } from 'lucide-react'

interface Props {
  children: React.ReactNode
  /** Vrai autour d'une seule page : le menu reste utilisable, l'utilisateur peut aller ailleurs. */
  inPage?: boolean
  /** Un autre écran ou un autre dossier efface l'erreur, sans jamais remonter une page qui fonctionne. */
  resetKey?: string
}

/** Une erreur d'affichage laisse sinon un écran blanc, sans explication. */
export class ErrorBoundary extends React.Component<Props, { error: Error | null }> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidUpdate(previous: Props) {
    if (this.state.error && previous.resetKey !== this.props.resetKey) this.setState({ error: null })
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div role="alert" className={this.props.inPage ? '' : 'min-h-screen flex items-center justify-center p-6'}>
        <div className="max-w-lg p-5 rounded-2xl bg-white dark:bg-forest-900 border border-amber-300 dark:border-amber-800 text-sm text-[#14291a] dark:text-slate-200 space-y-3">
          <h2 className="flex items-center gap-2 font-bold">
            <AlertTriangle className="w-4 h-4 text-amber-700 shrink-0" />
            {this.props.inPage ? 'Cet écran ne peut pas s’afficher' : 'ZLCompta ne peut pas s’afficher'}
          </h2>
          <p>
            Ce qui est déjà enregistré n’est pas touché. Rechargez l’application
            {this.props.inPage ? ', ou choisissez un autre écran dans le menu' : ''}. Si l’erreur revient, transmettez le détail ci-dessous.
          </p>
          <pre className="p-2 rounded-lg bg-[#f4f7f0] dark:bg-forest-950 text-xs whitespace-pre-wrap break-words">{String(this.state.error)}</pre>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="px-3 py-1.5 rounded-xl bg-[#14291a] dark:bg-pistache-500 text-white dark:text-forest-950 font-semibold cursor-pointer"
          >
            Recharger
          </button>
        </div>
      </div>
    )
  }
}
