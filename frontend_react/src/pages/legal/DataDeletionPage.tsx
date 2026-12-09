import LegalLayout from '@/components/legal/LegalLayout'

/** Eliminación de datos — requisito estricto de Meta para validación de apps. */
export default function DataDeletionPage() {
  return (
    <LegalLayout
      title="Eliminación de Datos"
      subtitle="Cómo solicitar la revocación o borrado de tus datos"
      icon="bi-trash"
    >
      <div className="legal-highlight">
        <strong>Tu derecho:</strong> Podés solicitar en cualquier momento la eliminación completa de tu cuenta
        y todos los datos personales asociados. Meta, Google y TikTok exigen que este proceso sea claro y
        accesible.
      </div>

      <section className="legal-section">
        <h2 className="legal-section-title">1. Cómo solicitar la eliminación</h2>
        <p>
          Para solicitar la eliminación de tus datos, enviá un correo electrónico a{' '}
          <a href="mailto:privacidad@clipsai.xyz">privacidad@clipsai.xyz</a> con el asunto{' '}
          <strong>"Solicitud de eliminación de datos"</strong> y la dirección de correo asociada a tu cuenta.
        </p>
        <p>
          No incluyas contraseñas ni tokens en el correo. Confirmaremos la identidad de la cuenta antes de
          procesar el pedido. Esta página es el canal público de solicitud para usuarios y revisores de las
          plataformas conectadas.
        </p>
        <p>
          También podés iniciar la eliminación desde la configuración de tu cuenta si esa opción está disponible.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">2. Qué datos se eliminan</h2>
        <ul>
          <li>Tu cuenta de usuario y credenciales de acceso.</li>
          <li>Los videos que subiste y sus transcripciones.</li>
          <li>Los clips generados a partir de tus videos.</li>
          <li>Los tokens y datos de autorización OAuth de Google/YouTube, Meta/Instagram y TikTok.</li>
          <li>Los datos de uso y métricas asociados a tu cuenta.</li>
        </ul>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">3. Datos de Google/YouTube</h2>
        <p>
          Al desconectar YouTube desde ClipsAI o al eliminar tu cuenta, borramos el ID y el título del canal, los
          tokens OAuth de acceso y refresh y cualquier credencial local asociada a la integración. No conservamos
          copias activas de esos datos; las copias de seguridad, si existen, se eliminan dentro del plazo
          indicado en esta página.
        </p>
        <p>
          También podés revocar el acceso directamente desde tu Cuenta de Google, en{' '}
          <strong>Seguridad → Aplicaciones de terceros con acceso a tu cuenta</strong>. La revocación impide
          nuevas operaciones de ClipsAI, pero no elimina los videos que ya se hayan publicado en YouTube; para
          retirarlos, usá YouTube Studio o los controles del canal.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">4. Plazo de eliminación</h2>
        <p>
          Procesamos las solicitudes en un máximo de <strong>30 días</strong> hábiles. Recibirás una
          confirmación por correo electrónico cuando se complete. La eliminación en ClipsAI no borra videos o
          publicaciones ya enviados a YouTube, Instagram o TikTok; para retirarlos, usá los controles de esas
          plataformas.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">5. Datos que podemos conservar</h2>
        <p>
          Algunos datos pueden conservarse de forma anonimizada para cumplir obligaciones legales o resolver
          disputas. Estos datos no te identifican personalmente y no se usan para ningún otro fin.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">6. Revocación de acceso OAuth</h2>
        <p>
          Si solo querés revocar el acceso de ClipsAI a tus redes sociales sin eliminar tu cuenta, desconectá
          cada integración desde la aplicación o revocá ClipsAI desde la configuración de aplicaciones
          autorizadas de Google, Meta o TikTok. La revocación evita futuras operaciones; no elimina los datos
          conservados por la plataforma social ni tus publicaciones previas.
        </p>
      </section>

      <section className="legal-section">
        <h2 className="legal-section-title">7. Contacto</h2>
        <p>
          Si tenés preguntas sobre la eliminación de datos, escribinos a{' '}
          <a href="mailto:privacidad@clipsai.xyz">privacidad@clipsai.xyz</a>.
        </p>
      </section>

      <p className="legal-updated">Última actualización: diciembre de 2026</p>
    </LegalLayout>
  )
}
