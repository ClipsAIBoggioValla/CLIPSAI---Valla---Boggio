import { useEffect } from 'react'
import DalaLandingExperience from '@/components/landing/DalaLandingExperience'
import { applyLandingSeo } from '@/components/landing/landingSeo'

/**
 * Landing pública de ClipsAI en `/` (Issue 32).
 *
 * - No requiere autenticación: es la anteportada para usuarios anónimos y para los
 *   revisores de Meta / Google / TikTok, que necesitan una URL pública con aviso
 *   de privacidad y contacto.
 * - Accible también con sesión activa: no redirige a /dashboard.
 */
export default function LandingPage() {
  useEffect(() => {
    applyLandingSeo()
  }, [])

  return <DalaLandingExperience />
}
