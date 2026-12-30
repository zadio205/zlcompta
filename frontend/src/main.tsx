import { StrictMode, Suspense, lazy } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { AuthGate } from './components/AuthGate'
import { ErrorBoundary } from './components/ErrorBoundary'

const ClientSpacePage = lazy(() => import('./pages/ClientSpacePage').then((m) => ({ default: m.ClientSpacePage })))

// Après une mise à jour du serveur, un onglet resté ouvert demande des fichiers qui n'existent plus : on recharge.
window.addEventListener('vite:preloadError', () => window.location.reload())

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
      <AuthGate>
        {(session) => (
          <Suspense fallback={<div className="p-8 text-sm text-[#5c7361]">Ouverture de ZLCompta...</div>}>
            {session?.user.role === 'DIRIGEANT' ? <ClientSpacePage session={session} /> : <App session={session} />}
          </Suspense>
        )}
      </AuthGate>
    </ErrorBoundary>
  </StrictMode>
)
