import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { AuthProvider } from '@/components/auth/AuthProvider'
import App from '@/App'
import './index.css'
import './styles/redesign.css'

const rootEl = document.getElementById('root')
if (!rootEl) throw new Error('No se encontró el elemento root en el HTML')

createRoot(rootEl).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
