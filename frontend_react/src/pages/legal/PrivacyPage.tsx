import LegalLayout from '@/components/legal/LegalLayout'

/** Política de privacidad — requisito para validación de APIs (Meta/Google/TikTok). */
export default function PrivacyPage() {
  return (
    <LegalLayout
      title="Política de Privacidad"
      subtitle="Cómo ClipsAI recopila, usa y protege tus datos"
      icon="bi-shield-lock"
    >
      <section className="legal-section">
        <h2 className="legal-section-title">1. Datos que recopilamos</h2>
        <p>
          <strong>Datos de cuenta:</strong> dirección de correo electrónico, nombre (opcional) y contraseña
          cifrada. Nunca almacenamos tu contraseña en texto plano.
        </p>
        <p>
          <strong>Contenido subido:</strong> los videos y transcripciones que cargás para generar clips. Este
          contenido se procesa en nuestros servidores y se almacena de forma segura.
        </p>
        <p>
          <strong>Datos de autenticación social:</strong> si conectás tu cuenta de YouTube, Instagram o TikTok,
          recibimos los datos de autorización OAuth y tokens necesarios para las funciones que habilitás. No
          recibimos ni almacenamos la contraseña de tu red social. Los permisos solicitados se limitan a las
          funciones de ClipsAI: YouTube (`youtube.readonly` y `youtube.upload`), Instagram
          (`instagram_basic`, `instagram_content_publish` y `pages_show_list` — Facebook Login for
          Business; flujo Instagram Login equivalente: `instagram_business_basic` +
          `instagram_business_content_publish`) y TikTok (`user.info.basic`, `video.upload` y
          `video.publish`).
        </p>
        <p>
          <strong>Datos de Google (YouTube):</strong> si conectás YouTube, accedemos únicamente al ID y al
          título del canal autorizado y a los tokens OAuth de acceso y refresh. No accedemos a Gmail, Google
          Drive, Google Photos, Google Calendar, Contactos, YouTube Analytics, comentarios, listas de
          reproducción ni a ningún otro dato de tu cuenta de Google.
        </p>
        <p>
          ClipsAI utiliza YouTube API Services. Al usar la integración de YouTube, aceptás los{' '}
          <a href="https://www.youtube.com/t/terms" target="_blank" rel="noopener noreferrer">
            Términos de Servicio de YouTube
          </a>{' '}
          y la{' '}
          <a href="https://policies.google.com/privacy" target="_blank" rel="noopener noreferrer">
            Política de Privacidad de Google
          </a>
          .
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">2. Cómo usamos tus datos</h2>
        <ul>
          <li>Procesar los videos que subís y generar clips con subtítulos y hooks.</li>
          <li>Conectar, consultar la información básica necesaria y publicar clips solo en las redes que autorizás.</li>
          <li>
            <strong>YouTube:</strong> mostrar qué canal está conectado y subir el clip que elegís y confirmás
            explícitamente. No realizamos subidas automáticas ni en segundo plano.
          </li>
          <li>Enviarte notificaciones sobre el estado de tus trabajos (completado, error).</li>
          <li>Generar títulos, hooks y puntuaciones para los clips que solicitás.</li>
        </ul>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">3. Con quién compartimos tus datos</h2>
        <p>
          <strong>Proveedores de IA:</strong> los videos y transcripciones se envían a modelos de lenguaje
          (Anthropic, OpenRouter, OpenAI o DeepSeek, según la configuración del servicio) para generar títulos,
          hooks y puntuaciones. El contenido se comparte solo en la medida necesaria para prestar esa función y
          queda sujeto a las condiciones y políticas de privacidad del proveedor correspondiente. Los datos
          obtenidos de las API de Google (ID/título del canal y tokens OAuth) no se envían a estos proveedores
          ni se usan para entrenar modelos de IA/ML.
        </p>
        <p>
          <strong>Google/YouTube, Meta/Instagram y TikTok:</strong> los datos de autorización se usan para
          conectar la cuenta y los clips se envían a la plataforma correspondiente cuando iniciás una
          publicación. Cada plataforma trata esos datos según sus propias políticas. Revocar la conexión
          impide nuevas operaciones desde ClipsAI; no elimina publicaciones ya hechas en la plataforma.
        </p>
        <p>
          <strong>Datos de Google:</strong> no vendemos, alquilamos ni compartimos datos obtenidos de las API de
          Google con data brokers, anunciantes ni terceros. No los usamos para publicidad ni para desarrollar,
          mejorar o entrenar modelos de IA/ML. Solo los comparten nuestros proveedores de infraestructura
          (hosting, base de datos y almacenamiento) como encargados del tratamiento, bajo obligaciones de
          confidencialidad y seguridad.
        </p>
        <p>
          <strong>No vendemos tus datos.</strong> ClipsAI no comparte información personal con terceros con
          fines comerciales.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">4. Seguridad</h2>
        <p>
          Las contraseñas se almacenan con hash bcrypt. Los tokens OAuth se cifran en reposo con AES-GCM y se
          usan para operar únicamente la integración autorizada. Las conexiones entre tu navegador y nuestros
          servidores de producción usan HTTPS/TLS. El acceso a los tokens está restringido al personal y a los
          procesos que los necesitan, bajo el principio de mínimo privilegio.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">5. Retención y eliminación</h2>
        <ul>
          <li>
            Los tokens OAuth de YouTube y el ID/título del canal se conservan mientras la integración esté
            conectada. Se eliminan cuando desconectás YouTube desde ClipsAI o cuando eliminás tu cuenta.
          </li>
          <li>
            Los datos de cuenta, videos, transcripciones y clips se eliminan cuando eliminás tu cuenta o
            solicitás la eliminación desde{' '}
            <a href="/eliminacion-de-datos">Eliminación de datos</a>.
          </li>
          <li>Las solicitudes de eliminación se procesan en un plazo máximo de 30 días hábiles.</li>
          <li>
            Los logs operativos se conservan por un plazo limitado y se usan solo para diagnóstico, seguridad y
            cumplimiento. No se usan para publicidad ni para entrenar modelos de IA/ML.
          </li>
        </ul>
        <p>
          La eliminación en ClipsAI no borra videos, Reels o publicaciones ya enviados a YouTube, Instagram o
          TikTok. Para retirarlos, usá los controles de esas plataformas.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">6. Uso limitado de datos de Google (Limited Use)</h2>
        <p>
          El uso que ClipsAI hace de la información recibida de las API de Google se ajusta a la{' '}
          <a
            href="https://developers.google.com/terms/api-services-user-data-policy"
            target="_blank"
            rel="noopener noreferrer"
          >
            Google API Services User Data Policy
          </a>
          , incluidos los requisitos de Uso Limitado (Limited Use).
        </p>
        <p>
          ClipsAI&apos;s use of information received from Google APIs will adhere to the Google API Services
          User Data Policy, including the Limited Use requirements.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">7. Tus derechos</h2>
        <p>
          Podés solicitar en cualquier momento:
        </p>
        <ul>
          <li>Acceso a los datos personales que tenemos sobre vos.</li>
          <li>Rectificación de datos incorrectos o incompletos.</li>
          <li>Eliminación de tu cuenta y todos los datos asociados.</li>
          <li>Revocación del acceso OAuth a tus redes sociales.</li>
        </ul>
        <p>
          Para ejercer estos derechos, escribinos a{' '}
          <a href="mailto:privacidad@clipsai.xyz">privacidad@clipsai.xyz</a>.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">8. Contacto</h2>
        <p>
          Si tenés preguntas sobre esta política, contactanos a{' '}
          <a href="mailto:privacidad@clipsai.xyz">privacidad@clipsai.xyz</a>.
        </p>
      </section>

      <p className="legal-updated">Última actualización: diciembre de 2026</p>
    </LegalLayout>
  )
}
