import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import DalaParticleField from './DalaParticleField'

const CLIP_EXAMPLES = [
  { title: 'Ideas que enganchan', label: 'PODCAST · 00:34', position: '18%', quote: 'Una buena idea puede cambiar toda la conversación.', description: 'Un recorte directo, con contexto suficiente para atrapar desde el comienzo.' },
  { title: 'Momentos para compartir', label: 'ENTREVISTA · 00:48', position: '51%', quote: 'Eso fue lo que más me sorprendió.', description: 'Una respuesta con fuerza, lista para convertirse en una pieza independiente.' },
  { title: 'Tu próximo clip viral', label: 'CREADOR · 00:29', position: '81%', quote: 'Probá esto la próxima vez que grabes.', description: 'Un consejo breve, subtitulado y preparado para formato vertical.' },
]

const WAVEFORM_HEIGHTS = Array.from({ length: 56 }, (_, index) => (
  16 + Math.round(Math.abs(Math.sin(index * 1.73)) * 52 + Math.abs(Math.cos(index * 0.41)) * 25)
))

const PROCESS_STEPS = [
  { title: 'Encontrá el momento', body: 'ClipsAI analiza tu grabación para detectar fragmentos con una idea clara, buen ritmo y potencial para captar la atención.' },
  { title: 'Dale formato', body: 'Adaptamos cada selección a vertical y sumamos subtítulos para que se entienda incluso al mirar sin sonido.' },
  { title: 'Compartilo', body: 'Revisás las propuestas, elegís tus favoritas y exportás clips listos para publicar. Vos mantenés el control de la selección.' },
]

function updateViewportUnit(): void {
  document.documentElement.style.setProperty('--vh', `${window.innerHeight / 100}px`)
}

function addRevealObserver(root: HTMLElement): () => void {
  const targets = root.querySelectorAll<HTMLElement>('.js-dala-reveal')
  if (!('IntersectionObserver' in window)) {
    targets.forEach((target) => target.classList.add('is-visible'))
    return () => {}
  }
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return
      entry.target.classList.add('is-visible')
      observer.unobserve(entry.target)
    })
  }, { threshold: 0.14, rootMargin: '0px 0px -8% 0px' })
  targets.forEach((target) => observer.observe(target))
  return () => observer.disconnect()
}

function ClipShowcase() {
  return (
    <div className="clip-showcase" aria-label="Ejemplo de análisis y creación de clips">
      <div className="clip-showcase__source">
        <div className="clip-showcase__source-head">
          <div className="clip-showcase__source-name">
            <span className="clip-showcase__status-dot" aria-hidden="true" />
            <span>VIDEO ANALIZADO</span>
            <strong>Conversación de podcast</strong>
          </div>
          <span className="clip-showcase__duration">42:18</span>
        </div>
        <div className="clip-showcase__timeline">
          <div className="clip-showcase__ruler" aria-hidden="true">
            <span>00:00</span><span>10:00</span><span>20:00</span><span>30:00</span><span>42:18</span>
          </div>
          <div className="clip-showcase__track">
            <div className="clip-showcase__waveform" aria-hidden="true">
              {WAVEFORM_HEIGHTS.map((height, index) => (
                <span key={index} style={{ height: `${height}%` }} />
              ))}
            </div>
            {CLIP_EXAMPLES.map((clip, index) => (
              <span className="clip-showcase__marker" key={clip.title} style={{ left: clip.position }} aria-hidden="true">
                <i>0{index + 1}</i>
              </span>
            ))}
          </div>
        </div>
      </div>
      <div className="clip-showcase__results-heading">
        <h3>Momentos con potencial</h3>
        <span>3 fragmentos detectados</span>
      </div>
      <div className="clip-showcase__results">
        {CLIP_EXAMPLES.map((clip, index) => (
          <article className="clip-showcase__result" key={clip.title}>
            <div className="clip-showcase__result-head">
              <span className="clip-showcase__result-index">0{index + 1}</span>
              <span className="clip-showcase__result-label">{clip.label}</span>
            </div>
            <h4>{clip.title}</h4>
            <blockquote>“{clip.quote}”</blockquote>
            <p>{clip.description}</p>
            <div className="clip-showcase__tags"><span>9:16 vertical</span><span>Subtítulos listos</span></div>
          </article>
        ))}
      </div>
    </div>
  )
}

export default function DalaLandingExperience() {
  const rootRef = useRef<HTMLDivElement>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const [styleReady, setStyleReady] = useState(false)

  useLayoutEffect(() => {
    const stylesheet = document.createElement('link')
    stylesheet.rel = 'stylesheet'
    stylesheet.href = '/dala/css/style.css'
    stylesheet.dataset.dalaStyles = 'true'
    let disposed = false
    const initializeLayout = () => {
      if (disposed) return
      updateViewportUnit()
      setStyleReady(true)
      window.dispatchEvent(new Event('resize'))
    }
    stylesheet.onload = initializeLayout
    stylesheet.onerror = initializeLayout
    document.head.append(stylesheet)
    updateViewportUnit()
    const resize = () => updateViewportUnit()
    window.addEventListener('resize', resize)
    return () => {
      disposed = true
      window.removeEventListener('resize', resize)
      stylesheet.remove()
    }
  }, [])

  useEffect(() => {
    const root = rootRef.current
    if (!styleReady || !root) return
    return addRevealObserver(root)
  }, [styleReady])

  const navClass = menuOpen ? 'nav js-nav is-open' : 'nav js-nav'

  return (
    <div ref={rootRef} className={styleReady ? 'dala-experience is-style-ready' : 'dala-experience'}>
      <DalaParticleField />
      <a className="dala-skip-link" href="#main-content">Saltar al contenido</a>
      <button
        className="nav-toggle js-nav-toggle"
        type="button"
        aria-label="Abrir navegación"
        aria-expanded={menuOpen}
        onClick={() => setMenuOpen(!menuOpen)}
      >
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path d="M1 3.5h14M1 8h14M1 12.5h14" stroke="currentColor" />
        </svg>
      </button>
      <div className="header-blur-block" />
      <header className="header js-header">
        <div className="header__bg js-header-bg"><div className="header__bg-inner" /></div>
        <div className="header__inner js-header-inner">
          <a className="header__logo js-header-logo clipsai-lockup" href="#landing" aria-label="ClipsAI, inicio">
            <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
              <defs><linearGradient id="clipsai-mark" x1="2" y1="2" x2="34" y2="34" gradientUnits="userSpaceOnUse"><stop stopColor="#8052ff" /><stop offset="1" stopColor="#15846e" /></linearGradient></defs>
              <path d="M18 3v30M3 18h30M7.4 7.4l21.2 21.2M28.6 7.4 7.4 28.6" stroke="url(#clipsai-mark)" strokeWidth="3" strokeLinecap="round" />
              <circle cx="18" cy="18" r="3" fill="#8052ff" />
            </svg>
            <span className="clipsai-wordmark">clipsai</span>
          </a>
          <div className="header__cta mr-4">
            <a className="btn t-16 t-14@xs t-16@sm t-ls-0.025 t-600 t-uppercase" href="/auth">
              <span className="btn__text pointer-events-none">Probar gratis</span><span className="btn__hover pointer-events-none" aria-hidden="true" />
            </a>
          </div>
          <h1 className="sr">ClipsAI</h1>
          <nav className={navClass} aria-label="Navegación principal">
            <div className="nav__bg js-nav-bg"><div className="nav__bg-inner" /></div>
            <ul className="nav__list js-nav-list">
              <li className="nav__item"><a href="#manifesto" className="nav__link" onClick={() => setMenuOpen(false)}>Cómo funciona</a></li>
              <li className="nav__item"><a href="#clips" className="nav__link" onClick={() => setMenuOpen(false)}>Ejemplos</a></li>
              <li className="nav__cta"><a className="btn t-16 t-14@xs t-16@sm t-ls-0.025 t-600 t-uppercase" href="/auth"><span className="btn__text pointer-events-none">Probar gratis</span><span className="btn__hover pointer-events-none" aria-hidden="true" /></a></li>
            </ul>
          </nav>
        </div>
      </header>

      <main id="main-content" className="dala-main">
        <div id="landing" />
        <section className="section landing js-section" section-name="landing" data-particle-side="1" aria-labelledby="landing-title">
          <h2 id="landing-title" className="landing__title t-56 t-80@xs t-104@sm t-150@md t-lh-0.9 -t-ls-0.03 t-400 mb-1.5 t-lh-1.1 mb-1 js-dala-reveal">
            <span className="d-block">Un video</span><span className="d-block">muchos</span><span className="d-block">clips.</span>
          </h2>
          <div className="mobile-blur mt-0 mb-auto js-dala-reveal">
            <div className="landing__body">
              <div className="t-16 t-lh-1.2 t-ls-0.05 t-600 t-uppercase mb-1 t-yellow">DEJÁ QUE CLIPSAI ENCUENTRE EL GANCHO.</div>
              <p className="t-24 t-lh-1.5 -t-ls-0.02 t-200">Convertí tus videos largos en clips verticales con subtítulos, listos para compartir. Ahorrá tiempo de edición y mantené tu estilo en cada publicación.</p>
              <div className="overflow-hidden"><div className="d-flex"><a className="btn t-16 t-14@xs t-16@sm t-ls-0.025 t-600 t-uppercase" href="/auth"><span className="btn__text pointer-events-none">Probar gratis</span><span className="btn__hover pointer-events-none" aria-hidden="true" /></a></div></div>
            </div>
          </div>
        </section>

        <section className="section js-section js-team-section mb-1" id="clips" section-name="clips" data-particle-side="0" aria-labelledby="clips-title">
          <div className="team">
            <div className="team__head js-team-head js-dala-reveal">
              <h2 id="clips-title" className="t-56 t-lh-1 t-64@sm t-lh-1.2@sm t-104@md t-lh-1.1@md -t-ls-0.03 t-400 mb-2@xs mb-2.5@sm mb-3@md">Tus momentos, en formato clip.</h2>
              <p className="team__intro">Mirá ejemplos de cómo una grabación larga puede convertirse en piezas verticales claras, subtituladas y listas para compartir.</p>
            </div>
            <ClipShowcase />
          </div>
        </section>

        <section className="section workflow js-section" id="manifesto" section-name="manifesto" data-particle-side="-0.65" aria-labelledby="workflow-title">
          <div className="workflow__inner">
            <div className="workflow__heading js-dala-reveal">
              <p className="workflow__eyebrow">CÓMO FUNCIONA</p>
              <h2 id="workflow-title">De video largo a clip, sin vueltas.</h2>
            </div>
            <div className="workflow__steps">
              {PROCESS_STEPS.map((step) => (
                <article className="workflow__step js-dala-reveal" key={step.title}>
                  <h3>{step.title}</h3>
                  <p>{step.body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section className="section footer js-section" data-particle-side="0" aria-labelledby="footer-title">
          <div className="footer__head">
            <h2 id="footer-title" className="t-40 t-lh-1 t-48@sm t-lh-1.2@sm t-64@md t-lh-1.1@md -t-ls-0.03 t-400 mb-2 js-dala-reveal">Hacé que cada video llegue más lejos.</h2>
            <div className="d-flex justify-center"><a className="btn t-16 t-14@xs t-16@sm t-ls-0.025 t-600 t-uppercase" href="/auth"><span className="btn__text pointer-events-none">Empezá gratis</span><span className="btn__hover pointer-events-none" aria-hidden="true" /></a></div>
          </div>
          <div className="footer__bar">
            <a className="footer__logo clipsai-lockup" href="#landing" aria-label="ClipsAI, inicio">
              <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true"><defs><linearGradient id="clipsai-footer-mark" x1="2" y1="2" x2="34" y2="34" gradientUnits="userSpaceOnUse"><stop stopColor="#8052ff" /><stop offset="1" stopColor="#15846e" /></linearGradient></defs><path d="M18 3v30M3 18h30M7.4 7.4l21.2 21.2M28.6 7.4 7.4 28.6" stroke="url(#clipsai-footer-mark)" strokeWidth="3" strokeLinecap="round" /></svg><span className="clipsai-wordmark">clipsai</span>
            </a>
            <div className="footer__copyright"><span className="footer__copyright__item">© ClipsAI</span><span className="footer__copyright__item">Tus mejores momentos, listos para compartir.</span></div>
            <ul className="footer__nav">
              <li className="footer__nav__item"><a className="footer__nav__link t-16 t-lh-1.2 t-14@xs t-600 t-uppercase" href="#manifesto">Cómo funciona</a></li>
              <li className="footer__nav__item"><a className="footer__nav__link t-16 t-lh-1.2 t-14@xs t-600 t-uppercase" href="/privacy">Privacidad</a></li>
              <li className="footer__nav__item"><a className="footer__nav__link t-16 t-lh-1.2 t-14@xs t-600 t-uppercase" href="/terms">Términos</a></li>
            </ul>
          </div>
        </section>
      </main>
    </div>
  )
}
