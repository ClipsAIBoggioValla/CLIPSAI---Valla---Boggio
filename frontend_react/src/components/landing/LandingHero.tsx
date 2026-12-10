import { Link } from 'react-router-dom'
import { HERO_STATS } from './landingData'

/** Hero: titular de impacto, propuesta de valor y CTA "Probar gratis" → /auth. */
export default function LandingHero() {
  return (
    <section className="landing-hero" aria-labelledby="hero-title">
      <div className="landing-container landing-hero-grid">
        <div>
          <span className="landing-eyebrow">
            <span className="landing-eyebrow-dot" aria-hidden="true" /> Subí un video. Encontrá sus mejores momentos.
          </span>
          <h1 id="hero-title" className="landing-heading">
            De un video, <span className="landing-accent">muchos clips.</span>
          </h1>
          <p className="landing-lead">
            Encontramos los mejores momentos, los convertimos en clips verticales con subtítulos y te ayudamos a publicarlos en tus redes.
          </p>
          <div className="landing-cta-row">
            <Link to="/auth" className="landing-btn landing-btn-primary">
              Probar gratis <i className="bi bi-arrow-right" aria-hidden="true" />
            </Link>
            <a href="#como-funciona" className="landing-btn landing-btn-ghost">
              Ver cómo funciona
            </a>
          </div>
          <p className="landing-cta-note">
            Sin tarjeta · Clips listos en minutos · Publicación en tus redes
          </p>
        </div>

        <div className="landing-hero-visual" aria-hidden="true">
          <div className="landing-hero-mark" />
        </div>
      </div>

      <div className="landing-container">
        <dl className="landing-stats">
          {HERO_STATS.map((stat) => (
            <div key={stat.label}>
              <dd className="landing-stat-value">{stat.value}</dd>
              <dt className="landing-stat-label">{stat.label}</dt>
            </div>
          ))}
        </dl>
      </div>
    </section>
  )
}
