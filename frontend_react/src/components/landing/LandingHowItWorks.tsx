import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { LANDING_STEPS } from './landingData'

function getNextStep(key: string, index: number, last: number): number | null {
  const directions: Record<string, number> = {
    ArrowRight: 1,
    ArrowDown: 1,
    ArrowLeft: -1,
    ArrowUp: -1,
  }
  if (key === 'Home') return 0
  if (key === 'End') return last
  const direction = directions[key]
  return direction === undefined ? null : (index + direction + last + 1) % (last + 1)
}

/** Tres pasos interactivos, navegables con mouse y teclado. */
export default function LandingHowItWorks() {
  const [active, setActive] = useState(0)
  const tabsRef = useRef<Array<HTMLButtonElement | null>>([])
  const trackRef = useRef<HTMLDivElement>(null)
  const step = LANDING_STEPS[active]

  useEffect(() => {
    const track = trackRef.current
    if (!track) return
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    let frame = 0
    const update = () => {
      frame = 0
      if (motion.matches || window.innerWidth <= 900) return
      const sticky = track.querySelector<HTMLElement>('.landing-steps')
      if (!sticky) return
      const distance = track.offsetHeight - sticky.offsetHeight
      if (distance <= 0) return
      const start = window.innerHeight * 0.14
      const progress = Math.max(0, Math.min(0.999, (start - track.getBoundingClientRect().top) / distance))
      setActive(Math.floor(progress * LANDING_STEPS.length))
    }
    const schedule = () => {
      if (!frame && !motion.matches) frame = requestAnimationFrame(update)
    }
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    motion.addEventListener('change', schedule)
    update()
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      motion.removeEventListener('change', schedule)
    }
  }, [])

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const last = LANDING_STEPS.length - 1
    const next = getNextStep(event.key, index, last)
    if (next === null) return
    event.preventDefault()
    setActive(next)
    tabsRef.current[next]?.focus()
  }

  return (
    <section id="como-funciona" className="landing-section" aria-labelledby="como-funciona-title">
      <div className="landing-container">
        <div className="landing-section-head landing-section-head-center">
          <span className="landing-eyebrow">
            <i className="bi bi-signpost-split" aria-hidden="true" /> Cómo funciona
          </span>
          <h2 id="como-funciona-title" className="landing-heading">
            Tres pasos. <span className="landing-accent">Todo listo para publicar.</span>
          </h2>
          <p className="landing-lead">
            De tu video a tus redes, sin editar a mano.
          </p>
        </div>

        <div ref={trackRef} className="landing-steps-track">
          <div className="landing-steps">
            <div className="landing-step-list" role="tablist" aria-label="Pasos de ClipsAI" aria-orientation="vertical">
              {LANDING_STEPS.map((item, index) => (
                <button
                  key={item.id}
                  id={`step-tab-${item.id}`}
                  ref={(el) => {
                    tabsRef.current[index] = el
                  }}
                  type="button"
                  role="tab"
                  className="landing-step-tab"
                  aria-selected={index === active}
                  aria-controls={`step-panel-${item.id}`}
                  tabIndex={index === active ? 0 : -1}
                  onClick={() => setActive(index)}
                  onKeyDown={(event) => onKeyDown(event, index)}
                >
                  <span className="landing-step-index" aria-hidden="true">
                    {index + 1}
                  </span>
                  <span>
                    <span className="landing-step-tab-title">{item.title}</span>
                    <span className="landing-step-tab-hint">{item.hint}</span>
                  </span>
                </button>
              ))}
            </div>

            <div
              key={step.id}
              id={`step-panel-${step.id}`}
              role="tabpanel"
              aria-labelledby={`step-tab-${step.id}`}
              tabIndex={0}
              className="landing-panel"
            >
              <h3 className="landing-panel-title">
                <i className={`bi ${step.icon} landing-step-icon`} aria-hidden="true" />
                {step.title}
              </h3>
              <p className="landing-panel-text">{step.summary}</p>
              <ul className="landing-panel-list">
                {step.bullets.map((bullet) => (
                  <li key={bullet}>
                    <i className="bi bi-check-circle-fill" aria-hidden="true" />
                    <span>{bullet}</span>
                  </li>
                ))}
              </ul>

              <div className="landing-monitor" aria-hidden="true">
                <p className="landing-monitor-head">
                  <i className={`bi ${step.icon}`} /> {step.monitorTitle}
                </p>
                <div className="landing-monitor-rows">
                  {step.rows.map((row) => (
                    <div key={row.label} className="landing-monitor-row">
                      <div className="landing-monitor-row-top">
                        <span className="landing-monitor-row-label">{row.label}</span>
                        <span className={`landing-monitor-badge ${row.tone}`}>{row.badge}</span>
                      </div>
                      <span className="landing-monitor-row-meta">{row.meta}</span>
                      {row.progress !== undefined && (
                        <span className="landing-monitor-bar">
                          <span style={{ width: `${row.progress}%` }} />
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  )
}
