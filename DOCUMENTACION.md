# ClipsAI — Documentación integral del proyecto

> **Estado del documento:** 5 de diciembre de 2026.
> **Rama de referencia:** `feature/landing-visual-refresh`, basada en `ed2667f` (2-dic-2026); incluye la actualización visual de la landing y ajustes del pipeline de clips.
> **Alcance:** describe la arquitectura, los flujos, el modelo de datos, la API, el motor de clips, el worker GPU, el frontend, la seguridad, el despliegue y la deuda técnica del sistema actual.
>
> Este archivo reemplaza a `SISTEMA.md` como referencia vigente. `SISTEMA.md` se conserva como documentación histórica: contiene detalles de etapas anteriores (stacks Express/Vue, issues cerradas y estimaciones de noviembre de 2026) que ya no reflejan el estado real del repositorio.

---

## Índice

1. [Qué es ClipsAI](#1-qué-es-clipsai)
2. [Arquitectura](#2-arquitectura)
3. [Stack tecnológico](#3-stack-tecnológico)
4. [Estructura del repositorio](#4-estructura-del-repositorio)
5. [Flujos funcionales](#5-flujos-funcionales)
6. [Backend FastAPI](#6-backend-fastapi)
7. [Modelo de datos](#7-modelo-de-datos)
8. [Motor de clips](#8-motor-de-clips)
9. [Worker GPU en RunPod](#9-worker-gpu-en-runpod)
10. [Frontend React](#10-frontend-react)
11. [Almacenamiento y multimedia](#11-almacenamiento-y-multimedia)
12. [Publicación y OAuth](#12-publicación-y-oauth)
13. [Créditos y facturación](#13-créditos-y-facturación)
14. [Seguridad](#14-seguridad)
15. [Configuración y variables de entorno](#15-configuración-y-variables-de-entorno)
16. [Puesta en marcha](#16-puesta-en-marcha)
17. [Tests y CI](#17-tests-y-ci)
18. [Despliegue](#18-despliegue)
19. [Operación y resolución de problemas](#19-operación-y-resolución-de-problemas)
20. [Deuda técnica, limitaciones y roadmap](#20-deuda-técnica-limitaciones-y-roadmap)
21. [Glosario](#21-glosario)
22. [Referencias](#22-referencias)

---

## 1. Qué es ClipsAI

ClipsAI es una aplicación web que convierte videos largos (podcasts, entrevistas, streams, clases) en clips verticales de 15 a 60 segundos, listos para TikTok, Instagram Reels y YouTube Shorts.

El sistema no corta por intervalos fijos: transcribe el audio, analiza el contenido con un modelo de lenguaje, elige los momentos con mayor potencial viral, genera un título y un hook, y renderiza cada clip en formato 9:16 con subtítulos animados, teaser de hook, efectos de sonido, zoom dinámico y marca de agua opcional.

### 1.1 Propuesta de valor

- **Selección semántica:** los clips se eligen por contenido, no por duración ni por energía de audio.
- **Render listo para publicar:** formato vertical 1080×1920, subtítulos quemados, hook teaser, SFX y watermark.
- **Editor ligero:** permite ajustar inicio/fin, estilo y animación de subtítulos sin reprocesar el video completo.
- **Publicación integrada:** TikTok, Instagram Reels, YouTube Shorts y webhook genérico.
- **Créditos por minuto:** el usuario paga por minutos procesados, con 60 créditos de prueba y packs comprables.
- **Procesamiento escalable:** pipeline local en el backend o delegación a un worker GPU serverless en RunPod.

### 1.2 Flujo canónico

```
Usuario
  │
  ├─ se registra / inicia sesión
  │
  ├─ sube un video
  │   ├─ archivo (multipart)
  │   ├─ URL prefirmada a R2 (subida directa)
  │   ├─ URL pública (YouTube / Twitch / R2)
  │   └─ video de muestra
  │
  ├─ crea un Job (se descuentan créditos)
  │
  ├─ el backend procesa
  │   ├─ transcripción (Whisper o transcripción provista)
  │   ├─ selección de clips (Claude / LLM)
  │   ├─ render vertical (FFmpeg + ASS + hook + SFX)
  │   └─ persistencia de clips (local o R2)
  │
  ├─ revisa los clips en la biblioteca
  │   ├─ reproduce / descarga / exporta
  │   ├─ re-renderiza o re-trimmea
  │   └─ publica en redes o webhook
  │
  └─ consulta créditos, planes y estadísticas
```

### 1.3 Estado actual

- Producto funcional de punta a punta: registro, carga, procesamiento, biblioteca, edición, publicación, créditos y facturación.
- Backend FastAPI con 16 routers y servicios desacoplados.
- Motor de clips con dos caminos: local (Whisper + Claude + FFmpeg) y serverless (RunPod + R2).
- Frontend React con landing pública, autenticación, dashboard, carga, estado de job, biblioteca, editor, integraciones, facturación y páginas legales.
- Cobertura de tests amplia en backend (894 tests recolectados en la última medición) y 7 tests de frontend.
- CI de seguridad con tests acotados, `pip-audit`, `npm audit`, build de producción y `gitleaks`.
- Deuda principal: migraciones sin Alembic, rate limiting en memoria, publicación programada y analíticas de plataforma aún no implementadas.

### 1.4 Alcance y límites

**Incluido:**

- Procesamiento de video con audio y transcripción (propia o generada).
- Clips verticales 9:16 con subtítulos ASS.
- Biblioteca, búsqueda, filtros, orden, descarga y exportación CSV/JSON.
- Edición de rango y estilo por clip (máximo 3 re-ediciones por clip).
- Publicación OAuth y webhook.
- Gestión de créditos con ledger auditable.
- Páginas legales requeridas por Meta/Google/TikTok.

**No incluido (o parcial):**

- Programación de publicaciones a futuro (existe el esquema `ScheduledPost`, pero no un scheduler activo).
- Analíticas de rendimiento por red social (views, likes, retención).
- Edición multi-pista o timeline manual avanzado.
- Traducción/doblaje multi-idioma.
- Colaboración multiusuario o roles granulares (solo `is_admin`).
- Facturación recurrente: los planes son compras de créditos, no suscripciones.

---

## 2. Arquitectura

### 2.1 Diagrama de componentes

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                              NAVEGADOR                                        │
│  React 18 + Vite + TypeScript + Tailwind                                      │
│  Landing · Auth · Upload · JobStatus · Dashboard · Clips · Billing · Settings │
└───────────────┬──────────────────────────────────────────────────────────────┘
                │ HTTPS (cookie HttpOnly o Bearer)
                ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         FRONTEND (Vercel / nginx)                            │
│  SPA estática con rewrites a index.html y cabeceras CSP/HSTS                 │
└───────────────┬──────────────────────────────────────────────────────────────┘
                │ REST + SSE
                ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                      BACKEND FastAPI (Render / Docker)                       │
│                                                                              │
│  Routers: auth · users · videos · jobs · clips · retrim · subtitles          │
│           publish · stream · social_auth · billing · stats · metrics         │
│           export · webhooks · sample                                         │
│                                                                              │
│  Servicios: engine · ffmpeg · retrim · watermark · publish · credits         │
│             billing · R2 · RunPod · OAuth · Whisper · yt-dlp · storage       │
│                                                                              │
│  Seguridad: JWT · bcrypt · cookies · rate limit · CORS · TrustedHost         │
│             HMAC · SSRF guard · URLs firmadas · cifrado AESGCM               │
└───────┬───────────────────┬───────────────────┬──────────────────────────────┘
        │                   │                   │
        ▼                   ▼                   ▼
┌───────────────┐   ┌───────────────┐   ┌───────────────────────────────┐
│ PostgreSQL 15 │   │ Cloudflare R2 │   │ RunPod Serverless (GPU)       │
│ usuarios      │   │ uploads/      │   │ worker.Dockerfile             │
│ videos        │   │ runpod-inputs/│   │ handler.py + engine.py        │
│ jobs          │   │ clips/        │   │ Whisper + FFmpeg + NVENC      │
│ clips         │   │               │   │ devuelve URLs R2              │
│ social_...    │   └───────────────┘   └───────────────────────────────┘
│ credit_...    │
│ purchases     │   ┌───────────────┐   ┌───────────────────────────────┐
└───────────────┘   │ Stripe        │   │ OAuth: Google/YouTube, Meta,  │
                    │ MercadoPago   │   │ TikTok                        │
                    └───────────────┘   └───────────────────────────────┘
```

### 2.2 Componentes

| Componente | Responsabilidad | Ubicación |
|---|---|---|
| Frontend SPA | Interfaz de usuario, navegación, estado de sesión, reproducción y edición | `frontend_react/` |
| Backend API | Autenticación, CRUD, orquestación de jobs, créditos, publicación, webhooks | `backend_fastapi/app/` |
| Motor de clips | Transcripción, selección semántica, render vertical | `backend_fastapi/app/services/` + `backend/core/` |
| Worker GPU | Ejecución serverless del motor en RunPod, subida de clips a R2 | `backend/handler.py`, `worker.Dockerfile` |
| Base de datos | Persistencia transaccional | PostgreSQL 15 |
| Storage de objetos | Videos originales, intermedios y clips finales | Cloudflare R2 (S3 compatible) |
| LLM | Selección de clips, títulos, hooks y reporte viral | Anthropic Claude (selección); OpenAI/OpenRouter/DeepSeek para hooks |
| Pagos | Checkout y acreditación de compras | Stripe Checkout + MercadoPago Checkout Pro |
| OAuth | Vinculación de cuentas sociales | Google, Meta, TikTok |

### 2.3 Modos de ejecución

**Modo local (por defecto si RunPod no está configurado):**

1. El backend recibe el video y lo guarda en storage local.
2. `run_clip_engine()` valida las fuentes.
3. Si no hay transcripción válida, ejecuta `faster-whisper` sobre el video.
4. Envía los segmentos a Claude para seleccionar clips.
5. Renderiza cada clip con FFmpeg en el propio contenedor.
6. Persiste los clips en el storage local y en la base de datos.

**Modo RunPod (si `RUNPOD_API_KEY` y `RUNPOD_ENDPOINT_ID` están configurados):**

1. El backend sube el video a R2 (`runpod-inputs/...`) o usa una URL accesible.
2. Invoca el endpoint serverless con `/runsync`.
3. El worker descarga el video, transcribe, selecciona, renderiza y sube los clips a R2 (`clips/<video_id>/<n>_vertical.mp4`).
4. El backend recibe las URLs y persiste los `Clip` sin ejecutar FFmpeg local.
5. Si el worker falla, el job se marca `failed` y se reembolsan los créditos.

La decisión se toma en `engine._intentar_runpod()`: si RunPod no está configurado, continúa el pipeline nativo. No hay fallback silencioso de RunPod a local una vez iniciada la delegación: un fallo del worker se propaga como error del job.

### 2.4 Decisiones de diseño relevantes

- **Un solo backend FastAPI** y un solo frontend React; los stacks Express/Vue fueron archivados.
- **Motor desacoplado** del transporte HTTP: `engine.py` y `handler.py` no dependen de FastAPI ni de PostgreSQL.
- **Contratos Pydantic** compartidos para el render (`RenderConfig`, `ViralClipCandidate`, `ScheduledPost`).
- **Créditos como ledger** idempotente, no como simple contador.
- **Migraciones idempotentes en runtime** para simplificar el despliegue, a costa de no tener versionado formal.
- **R2 como fuente de verdad** de los clips finales en producción; el disco del backend es efímero.
- **SSE** para el estado de publicación, compatible con `EventSource` y cookie HttpOnly.

---

## 3. Stack tecnológico

### 3.1 Backend

| Tecnología | Versión / nota |
|---|---|
| Python | 3.11 en Docker |
| FastAPI | 0.165.0 |
| Starlette | 1.10.0 |
| Uvicorn | 0.32.1 |
| SQLAlchemy | 2.0.36 (síncrono) |
| PostgreSQL | 15-alpine |
| psycopg2 | `psycopg2-binary >= 2.9.9` |
| Pydantic | >= 2.10 |
| Pydantic Settings | >= 2.7 |
| bcrypt | 4.1.2 (rounds 12) |
| PyJWT | 2.15.1 (HS256/384/512) |
| boto3 | >= 1.34, < 2.0 (R2/S3) |
| faster-whisper | 1.1.1 |
| anthropic | 0.64.0 |
| yt-dlp | >= 2024.11.4 |
| FFmpeg | instalado en la imagen; libx264 y filtros ASS |

### 3.2 Frontend

| Tecnología | Versión / nota |
|---|---|
| Node.js | >= 20.19 |
| React | 18.3.1 |
| React Router | 7.18.7 |
| TypeScript | 5.5.3 |
| Vite | 8.4.0 |
| Tailwind CSS | 3.4.7 |
| PostCSS / Autoprefixer | 8.4.40 / 10.4.19 |

### 3.3 Infraestructura y servicios

| Servicio | Uso |
|---|---|
| Docker Compose | DB + backend + frontend + ngrok en desarrollo |
| Render | Backend en producción (`backend_fastapi/render.yaml`) |
| Vercel | Frontend en producción (`frontend_react/vercel.json`) |
| nginx | Alternativa de frontend en Docker |
| Cloudflare R2 | Objetos S3: uploads, inputs de worker y clips |
| RunPod Serverless | Worker GPU con NVENC |
| Stripe | Checkout de packs de créditos |
| MercadoPago | Checkout alternativo para LATAM |
| GitHub Actions | Seguridad, auditorías y build |

### 3.4 Worker GPU

| Componente | Detalle |
|---|---|
| Imagen base | `pytorch/pytorch:2.7.1-cuda12.8-cudnn9-runtime` |
| FFmpeg | Build BtbN linux64-gpl con `h264_nvenc` y `libx264` |
| Fuentes | DejaVu, Noto Sans, Noto Color Emoji |
| SFX | WAV generados con `lavfi` en `/app/sfx` |
| Caché de modelos | `/runpod-volume/hf_cache` (network volume) |
| Imagen publicada | `mfboggio/clipsai-worker` (tag vigente al desplegar) |

---

## 4. Estructura del repositorio

### 4.1 Árbol resumido

```
CLIPSAI---Valla---Boggio/
├── AGENTS.md                     Reglas de trabajo del agente
├── DOCUMENTACION.md              Este documento
├── SISTEMA.md                    Documentación histórica (previa a dic-2026)
├── NOTAS.md                      Notas operativas breves (desactualizadas)
├── README.md                     Badges de calidad
├── docker-compose.yml            DB + backend + frontend + ngrok
├── start-dev.ps1                 Orquestación local (Docker o híbrida)
├── worker.Dockerfile             Imagen del worker RunPod
├── init-scripts/                 DDL inicial, rol de app, purchases
│   ├── 01-init-schema.sql
│   ├── 02-social-accounts.sql
│   ├── 03-app-role.sh
│   └── 04-purchases.sql
├── backend/
│   ├── handler.py                Handler RunPod
│   ├── core/                     Schemas, caption catalog, SSRF guard
│   └── api/routes/               Rutas legacy retrim/stream (compatibilidad)
├── backend_fastapi/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── render.yaml
│   ├── app/
│   │   ├── main.py               Entrada FastAPI, lifespan, routers
│   │   ├── config.py             Settings y validaciones
│   │   ├── database.py           Engine, sesión, disponibilidad
│   │   ├── deps.py               Dependencias de auth y DB
│   │   ├── models/               ORM SQLAlchemy
│   │   ├── schemas/              Pydantic de request/response
│   │   ├── routers/              16 routers REST
│   │   ├── services/             Lógica de negocio y media
│   │   ├── security/             JWT y hashing
│   │   └── core/                 CORS, sesión, rate limit, vault, logs
│   └── tests/                    Suite de backend
├── frontend_react/
│   ├── Dockerfile                Build + nginx
│   ├── vercel.json               Rewrites y cabeceras
│   ├── src/
│   │   ├── App.tsx               Rutas
│   │   ├── pages/                Vistas
│   │   ├── components/           UI por dominio
│   │   ├── context/              AuthContext
│   │   ├── hooks/                SSE y utilidades
│   │   ├── services/             Capa API
│   │   ├── lib/                  Cliente HTTP
│   │   └── styles/               Estilos
│   └── tests/                    Tests de frontend
├── frontend_common/              Paquete compartido (público, tipos)
├── docs/                         Evaluación, seguridad, OAuth
├── scripts/                      Utilidades (edit_lab.py, etc.)
├── storage/                      Volumen local de desarrollo (si se configura)
├── video_processor.py            Procesador legacy usado por el motor
└── archive/                      Stacks legacy Express/Vue — NO leer ni usar
```

> **Regla del proyecto:** `archive/` está prohibido para lectura, búsqueda o modificación. Contiene el código Express/Vue anterior y no forma parte del sistema vigente.

### 4.2 ¿Dónde está X?

| Necesito… | Archivo / carpeta |
|---|---|
| Registrar rutas y middlewares | `backend_fastapi/app/main.py` |
| Agregar una variable de entorno | `backend_fastapi/app/config.py` y `.env.example` |
| Cambiar la lógica de créditos | `backend_fastapi/app/services/credits_service.py` |
| Cambiar planes o precios | `backend_fastapi/app/services/stripe_service.py` y `config.py` |
| Tocar el render FFmpeg | `backend_fastapi/app/services/ffmpeg_service.py` |
| Tocar subtítulos ASS | `backend_fastapi/app/services/ass_generator.py` |
| Tocar estilos de subtítulos | `backend/core/caption_catalog.py` |
| Tocar el re-trim | `backend_fastapi/app/services/retrim_service.py` |
| Tocar la publicación | `backend_fastapi/app/services/publish_service.py` |
| Tocar R2 | `backend_fastapi/app/services/r2_service.py` |
| Tocar RunPod | `backend_fastapi/app/services/runpod_service.py` |
| Tocar el worker | `backend/handler.py`, `worker.Dockerfile` |
| Tocar OAuth | `backend_fastapi/app/services/{youtube,instagram,tiktok}_service.py` |
| Tocar la landing | `frontend_react/src/pages/LandingPage.tsx` y `components/landing/` |
| Tocar la biblioteca | `frontend_react/src/pages/ClipLibraryPage.tsx` |
| Tocar la subida | `frontend_react/src/pages/UploadPage.tsx` |
| Tocar el estado del job | `frontend_react/src/pages/JobStatusPage.tsx` |
| Tocar facturación | `frontend_react/src/pages/BillingPage.tsx` |

---

## 5. Flujos funcionales

### 5.1 Registro, sesión y prueba gratuita

1. `POST /auth/registro` crea el usuario con contraseña hasheada con bcrypt (12 rondas).
2. Se otorgan **60 créditos de prueba** y se registra un movimiento `free_trial` en el ledger.
3. El registro y el login tienen rate limit de **5 solicitudes por minuto por IP**.
4. `POST /auth/login` devuelve un JWT y setea la cookie `clipsai_session` (HttpOnly, `SameSite=Lax` por defecto, `Secure` obligatorio en producción).
5. El frontend usa `credentials: 'include'`; también se acepta `Authorization: Bearer`.
6. `POST /auth/logout` elimina la cookie.
7. Al cambiar la contraseña se incrementa `token_version`, invalidando los JWT anteriores.

**Datos de sesión:**

- Algoritmo: HS256 por defecto (HS384/HS512 permitidos).
- Expiración: 480 minutos por defecto.
- Claim `ver`: versión del token para revocación.
- Secreto: `JWT_SECRET` (mínimo 16 caracteres; valor seguro obligatorio en producción).

### 5.2 Subida de video

Existen cuatro caminos:

#### A. Archivo multipart

- `POST /videos` con `video` (obligatorio) y `transcription` (opcional).
- Extensiones de video aceptadas: `.mp4`, `.mov`, `.avi`.
- Extensiones de transcripción: `.txt`, `.srt`.
- Tamaño máximo: **500 MB** por video.
- El archivo se guarda en `UPLOAD_DIR` (por defecto `/tmp/clipsai/uploads`).
- Se valida espacio libre antes de escribir (`ensure_disk_space`).

#### B. Subida directa a R2

1. `POST /api/videos/upload-url` devuelve una URL prefirmada `PUT` (15 minutos) y un `file_key` bajo `uploads/`.
2. El navegador sube el archivo directamente a R2.
3. `POST /api/videos/process` recibe `file_key` (o `video_url`) y dispara el procesamiento vía RunPod.
4. Este camino no persiste un `Video`/`Job` en la base: es un procesamiento directo tipo “una sola llamada”.

#### C. Importación desde URL

- `POST /api/videos/from-url` descarga el video con `yt-dlp`.
- Dominios permitidos: YouTube, Twitch y el host público de R2 configurado (`R2_PUBLIC_URL`).
- Límite: **500 MB**.
- Protección SSRF: resolución DNS y validación de IP pública antes de descargar; redirects máximos controlados.
- Si la descarga falla, se devuelve un mensaje accionable (video privado, URL inválida, límite excedido).

#### D. Video de muestra

- `POST /videos/sample` crea un job con un video de muestra incluido en el proyecto.
- Sirve para probar el pipeline sin subir archivos.

### 5.3 Procesamiento de un job

1. `POST /videos/{video_id}/jobs` crea el `Job` en estado `pending`.
2. Se resuelve la duración con `ffprobe` si no está en la base.
3. Se calculan los créditos: `ceil(duración_segundos / 60)`.
4. Se debita el saldo y se registra `usage:<job_id>` en el ledger.
5. Se agenda `run_job_safely()` como `BackgroundTask`.
6. El job pasa a `processing` y avanza por hitos de progreso (0 → 35 → … → 100).
7. `run_clip_engine()`:
   - Valida video y transcripción.
   - Si RunPod está configurado, delega y espera el resultado.
   - Si no, obtiene segmentos con Whisper o con la transcripción provista.
   - Envía los segmentos a Claude para seleccionar clips.
8. Se normalizan los clips candidatos (inicio, fin, score, título, hook, reporte viral).
9. Se renderiza cada clip (local) o se persisten las URLs de R2 (RunPod).
10. El job pasa a `completed` con `result_metadata`.
11. Ante cualquier error, el job pasa a `failed` con mensaje descriptivo y se reembolsan los créditos (`refund:<job_id>`).
12. Al finalizar, se limpia el storage local con `cleanup_storage()`.

**Estados del job:** `pending`, `processing`, `completed`, `failed`.

**Límites de render:** duración de clip 15–60 s; el hook teaser apunta a 5 s (banda 4,5–5,5 s); si el rango está fuera de los límites de FFmpeg se aplica un clamp y un fallback de 30 s.

### 5.4 Render vertical

El render produce un MP4 1080×1920 a 30 fps (configurable) con:

- **Reencuadre 9:16** con detección de rostro (OpenCV Haar cascade) y crop centrado como fallback.
- **Layouts:** `single_9_16` (por defecto), `podcast_split` y `gameplay_split` (cámara + panel de juego).
- **Subtítulos ASS** quemados, con estilos y animaciones del catálogo.
- **Hook teaser:** primeros 5 s del clip, en blanco y negro, con zoom leve, para enganchar.
- **SFX por mood:** `tension`, `impact`, `transition` o `none`; volumen aproximado de -18 dB.
- **Zoom dinámico:** picos RMS detectados en el audio, hasta 10 por clip, con rampa de 200 ms.
- **Watermark opcional:** posición, escala y opacidad configurables.
- **Loudness normalization** opcional.
- **Outro** opcional.
- **Códec:** `h264_nvenc` en GPU con fallback a `libx264` en CPU.

### 5.5 Biblioteca y editor

- `GET /clips` lista los clips del usuario con búsqueda por título/transcripción, score mínimo, orden y paginación.
- `GET /clips/{id}` devuelve el detalle.
- `PATCH /clips/{id}` actualiza título y tags.
- `DELETE /clips/{id}` elimina el clip (y su archivo cuando corresponde).
- `GET /clips/{id}/descarga` descarga el archivo; es público para permitir que los crawlers de Meta accedan al contenido.
- `POST /clips/{id}/re-render` re-renderiza con opciones de ASS/hook.
- `POST /clips/{id}/subtitles` dispara el subtitulado burned-in.
- `GET /clips/{id}/subtitles/status` consulta el estado.
- `GET /clips/{id}/retrim/options` devuelve los datos para precargar el editor.
- `POST /clips/{id}/retrim` aplica un nuevo rango, subtítulos y estilo.
- Límite de re-ediciones: `RETRIM_MAX_PER_CLIP` (3 por defecto).

El editor no reprocesa Whisper/LLM: reutiliza los segmentos y el video fuente, y vuelve a cortar/renderizar el clip.

### 5.6 Publicación

- `POST /clips/{id}/publicar` y `POST /clips/{id}/publish` inician la publicación.
- Plataformas: `tiktok`, `instagram`, `youtube`, `webhook`.
- Si la plataforma es una red social, se usa la cuenta OAuth vinculada.
- Si es `webhook`, se envía a `PUBLISH_WEBHOOK_URL`; si no hay webhook, se genera un resultado sintético legacy.
- El clip pasa a `PUBLISHING` y luego a `PUBLISHED` o `FAILED`.
- Se guardan `social_post_id`, `social_post_url` y `published_at`.
- `GET /clips/{id}/publish-stream` expone SSE con el estado cada 2 segundos, hasta estado terminal o 90 segundos.
- El frontend consume SSE con `EventSource` y cookie HttpOnly (`withCredentials: true`).

Detalle de plataformas en la sección 12.

### 5.7 Créditos y facturación

- 1 crédito = 1 minuto de video, redondeado hacia arriba.
- Trial: 60 créditos.
- Plan Free: 15 créditos (precio 0).
- Plan Creator: 150 créditos (USD 9,99 por defecto).
- Plan Pro: 500 créditos (USD 29,99 por defecto).
- Los precios y créditos son configurables por variables de entorno.
- El checkout es de **pago único** (`mode=payment`), no una suscripción.
- Los webhooks de Stripe y MercadoPago acreditan los créditos de forma idempotente.
- Los usuarios exentos (`credits_exempt`) y los administradores no consumen créditos.

### 5.8 Estadísticas y exportación

- `GET /stats/summary`: resumen de videos, clips, score promedio, distribución por rango y último job.
- `GET /metrics` y `GET /api/metrics`: métricas para el dashboard.
- `GET /jobs/{id}/export`: exporta los clips de un job en CSV o JSON.
- `GET /clips/export`: exporta todos los clips del usuario.
- Alias ocultos: `GET /api/v1/jobs/{id}/export`.

### 5.9 Limpieza y ciclo de vida

- Limpieza al arrancar el backend (`lifespan`).
- Limpieza después de cada job.
- Limpieza antes de guardar un nuevo upload si falta espacio.
- Regla de lifecycle de 24 h para `uploads/` en R2 (si está configurada).
- Jobs en `processing` al reiniciar se marcan como `failed` y se reembolsan.

---

## 6. Backend FastAPI

### 6.1 Entrada y ciclo de vida

`backend_fastapi/app/main.py`:

- Crea la app FastAPI con `redirect_slashes=False`.
- Ejecuta `_migrar_esquema()` en el `lifespan`.
- Limpia storage al arrancar.
- Registra middlewares de CORS, TrustedHost, seguridad y preflight.
- Monta los routers.
- Define `/health`.
- Redacta errores HTTP y errores internos para no filtrar tokens, rutas ni stack traces.
- Loguea las rutas registradas al iniciar.

### 6.2 Migraciones de runtime

No se usa Alembic. Al iniciar:

1. `Base.metadata.create_all()` crea las tablas faltantes.
2. `_agregar_columnas()` agrega columnas con `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` (PostgreSQL) o inspección para SQLite.
3. `_preparar_restricciones()` recrea CHECKs de estados y redes.
4. `_migrar_creditos()`, `_migrar_admins()` y `_migrar_purchases()` completan el esquema.
5. `_marcar_jobs_huerfanos()` marca jobs interrumpidos y reembolsa.

El DDL usa `migration_engine` (rol owner) si `APP_DATABASE_URL` está configurado; la app usa el rol limitado.

**Implicación:** el arranque requiere permisos DDL sobre la base. En producción conviene que el rol de migración sea distinto del rol de runtime.

### 6.3 Middlewares y hardening HTTP

- **CORS:** orígenes explícitos y regex; por defecto `https://*.clipsai.xyz`; credenciales habilitadas.
- **TrustedHost:** lista explícita en producción (`ALLOWED_HOSTS`).
- **Rate limit global:** 120 req/min por IP en producción, 5000 en desarrollo.
- **Rate limit de auth:** 5 req/min por IP.
- **Rate limit de upload-url:** 10 req/min por IP.
- **Request ID:** `X-Request-ID` validado o generado.
- **Límite de body JSON:** 1 MB.
- **Cabeceras de seguridad:** CSP, HSTS, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, COOP/CORP.
- **Redacción de logs:** filtro para tokens y URLs sensibles.
- **Errores:** respuesta genérica `{"detail": "Error interno"}` con `X-Request-ID`.

### 6.4 Routers

| Router | Prefijo | Responsabilidad |
|---|---|---|
| `auth` | `/auth` | Registro, login, logout, me |
| `users` | sin prefijo (montado también en `/api`) | Perfil y contraseña |
| `videos` | `/videos` | Subida multipart, listado |
| `videos.upload_url_router` | `/api/videos` | Upload URL, process, from-url |
| `sample` | `/videos` | Video de muestra |
| `jobs` | sin prefijo | Crear job y consultar estado |
| `clips` | `/clips` | Biblioteca, metadata, watermark, descarga |
| `retrim` | `/clips` | Re-trim y opciones del editor |
| `subtitles` | `/clips` | Subtitulado y estado |
| `publish` | `/clips` | Publicación |
| `stream` | `/clips` | SSE de publicación |
| `social_auth` | `/auth/social` | OAuth de YouTube, Instagram y TikTok |
| `billing` | `/billing` | Créditos, planes, checkout, compras |
| `stats` | `/stats` | Resumen para dashboard |
| `metrics` | sin prefijo | Métricas y alias `/api/metrics` |
| `export` | sin prefijo | Exportación CSV/JSON |
| `webhooks` | `/webhooks` | RunPod, Stripe, MercadoPago |

### 6.5 Catálogo de endpoints

#### Autenticación y usuarios

| Método | Ruta | Descripción |
|---|---|---|
| POST | `/auth/registro` | Registrar usuario |
| POST | `/auth/login` | Login JSON |
| POST | `/auth/login/form` | Login form-urlencoded (Swagger) |
| POST | `/auth/logout` | Cerrar sesión |
| GET | `/auth/me` | Usuario autenticado |
| POST | `/login` | Alias compat (oculto) |
| POST | `/registro` | Alias compat (oculto) |
| GET | `/users/me`, `/me` | Perfil |
| PUT | `/users/me`, `/me` | Actualizar perfil |
| PATCH | `/me` | Actualización parcial |
| POST | `/users/me/change-password`, `/me/change-password` | Cambiar contraseña |
| PUT | `/me/password` | Alias de cambio de contraseña |

#### Videos y jobs

| Método | Ruta | Descripción |
|---|---|---|
| POST | `/videos` | Subir video + transcripción |
| GET | `/videos` | Listar videos |
| POST | `/videos/sample` | Job con video de muestra |
| POST | `/api/videos/upload-url` | URL prefirmada para R2 |
| POST | `/api/videos/process` | Procesar archivo de R2 vía RunPod |
| POST | `/api/videos/from-url` | Importar desde YouTube/Twitch/R2 |
| POST | `/videos/{video_id}/jobs` | Crear job |
| GET | `/jobs/{job_id}` | Estado del job |

#### Clips, edición y publicación

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/clips` | Biblioteca con búsqueda y filtros |
| GET | `/clips/{id}` | Detalle |
| PATCH | `/clips/{id}` | Título/tags |
| DELETE | `/clips/{id}` | Eliminar |
| POST | `/clips/{id}/re-render` | Re-render |
| GET | `/clips/{id}/descarga` | Descarga pública |
| GET | `/clips/watermarks` | Listar marcas de agua |
| POST | `/clips/watermarks` | Subir marca de agua |
| POST | `/clips/{id}/subtitles` | Disparar subtitulado |
| GET | `/clips/{id}/subtitles/status` | Estado de subtitulado |
| POST | `/clips/{id}/retrim` | Re-trim |
| GET | `/clips/{id}/retrim/options` | Opciones del editor |
| POST | `/clips/{id}/publicar` | Publicar |
| POST | `/clips/{id}/publish` | Alias de publicar |
| GET | `/clips/{id}/publish-stream` | SSE de publicación |

#### Integraciones, facturación y datos

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/auth/social/status` | Estado de integraciones |
| GET | `/auth/social/accounts` | Alias de estado |
| DELETE | `/auth/social/{platform}` | Desconectar cuenta |
| GET | `/auth/social/youtube/connect` | URL de autorización |
| GET | `/auth/social/youtube/callback` | Callback |
| GET | `/auth/social/instagram/connect` | URL de autorización |
| GET | `/auth/social/instagram/callback` | Callback |
| GET | `/auth/social/tiktok/connect` | URL de autorización |
| GET | `/auth/social/tiktok/callback` | Callback |
| GET | `/billing/credits` | Saldo e historial |
| GET | `/billing/plans` | Planes |
| POST | `/billing/checkout` | Crear checkout |
| GET | `/billing/purchases` | Historial de compras |
| GET | `/stats/summary` | Resumen |
| GET | `/metrics`, `/api/metrics` | Métricas |
| GET | `/jobs/{id}/export`, `/api/v1/jobs/{id}/export` | Exportar job |
| GET | `/clips/export` | Exportar todos los clips |
| POST | `/webhooks/runpod` | Callback del worker |
| POST | `/webhooks/stripe` | Webhook de Stripe |
| POST | `/webhooks/mercadopago` | Webhook de MercadoPago |
| GET | `/health` | Healthcheck |

La documentación interactiva está en `/docs` y el esquema OpenAPI en `/openapi.json`.

### 6.6 Autenticación y dependencias

- `deps.py` resuelve el usuario desde la cookie o el header `Authorization: Bearer`.
- Verifica firma, expiración y `ver` contra `token_version`.
- `CurrentUser` y `DbSession` son dependencias reutilizables.
- Si la base no está disponible, el backend entra en modo API-only y lo registra en logs.

### 6.7 Manejo de errores

- `HTTPException` se redacta con `redact_detail()`.
- Errores no controlados devuelven 500 genérico y `X-Request-ID`.
- Los fallos de job se persisten con estado `failed`, mensaje descriptivo y metadata de diagnóstico.
- Los fallos de publicación se guardan en `clip.error_log`.

---

## 7. Modelo de datos

### 7.1 Diagrama relacional

```
usuarios 1───N videos 1───N jobs 1───N clips
    │                         │
    │                         └──N credit_transactions (job_id nullable)
    ├──N social_accounts
    ├──N credit_transactions
    └──N purchases
```

### 7.2 Tablas

#### `usuarios`

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID | PK, `gen_random_uuid()` |
| `email` | VARCHAR(255) | único, indexado |
| `hashed_password` | VARCHAR(255) | bcrypt |
| `full_name` | VARCHAR(100) | opcional |
| `avatar_url` | VARCHAR(500) | opcional |
| `theme_preference` | VARCHAR(20) | default `dark` |
| `token_version` | INTEGER | revocación de JWT |
| `credits_balance` | INTEGER | >= 0 |
| `credits_exempt` | BOOLEAN | usuario exento |
| `is_admin` | BOOLEAN | privilegios |
| `created_at`, `updated_at` | TIMESTAMPTZ | auditoría |

#### `videos`

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID | PK |
| `usuario_id` | UUID | FK a `usuarios`, cascade |
| `original_filename` | VARCHAR(255) | nombre original |
| `file_path` | TEXT | ruta local o key de R2 |
| `transcription_filepath` | TEXT | archivo de transcripción |
| `transcript` | TEXT | texto plano |
| `duration_seconds` | DOUBLE | duración |
| `created_at`, `updated_at` | TIMESTAMPTZ | auditoría |

#### `jobs`

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID | PK |
| `video_id` | UUID | FK a `videos`, cascade |
| `status` | VARCHAR(50) | `pending`, `processing`, `completed`, `failed` |
| `progress` | INTEGER | 0–100 con CHECK |
| `error_message` | TEXT | diagnóstico |
| `result_metadata` | JSONB | configuración y resultado |
| `created_at`, `updated_at` | TIMESTAMPTZ | auditoría |

#### `clips`

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID | PK |
| `video_id` | UUID | FK nullable |
| `job_id` | UUID | FK a `jobs`, cascade |
| `title` | VARCHAR(255) | título sugerido |
| `start_time`, `end_time` | FLOAT | segundos |
| `score` | FLOAT | 0–100 |
| `tags` | JSONB | metadata de render, ASS, hook, retrim |
| `file_path` | TEXT | archivo local o key |
| `status` | VARCHAR(50) | estado del clip |
| `publication_status` | VARCHAR(50) | `draft`, `scheduled`, `published`, `failed`, `not_published`, `publishing` |
| `social_network` | VARCHAR(50) | red |
| `published_platform` | VARCHAR(50) | plataforma efectiva |
| `social_post_id` | VARCHAR(255) | ID en la red |
| `social_post_url` | TEXT | URL pública |
| `published_at` | TIMESTAMPTZ | fecha |
| `error_log` | TEXT | error de publicación |
| `created_at`, `updated_at` | TIMESTAMPTZ | auditoría |

#### `social_accounts`

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK a `usuarios` |
| `platform` | VARCHAR(20) | `youtube`, `instagram`, `tiktok` |
| `platform_account_id` | VARCHAR(255) | ID en la plataforma |
| `platform_username` | VARCHAR(255) | usuario |
| `account_name` | VARCHAR(255) | nombre visible |
| `access_token` | TEXT | cifrado AESGCM |
| `refresh_token` | TEXT | cifrado AESGCM |
| `token_expires_at` | TIMESTAMPTZ | expiración |
| `created_at`, `updated_at` | TIMESTAMPTZ | auditoría |

Restricción única: `(user_id, platform)`.

#### `credit_transactions`

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK a `usuarios` |
| `job_id` | UUID | FK nullable, `ON DELETE SET NULL` |
| `transaction_type` | VARCHAR(20) | `free_trial`, `usage`, `refund`, `purchase` |
| `amount` | INTEGER | distinto de 0 |
| `idempotency_key` | VARCHAR(100) | único |
| `created_at` | TIMESTAMPTZ | fecha |

Claves de idempotencia: `trial:<user_id>`, `usage:<job_id>`, `refund:<job_id>`, `purchase:<provider>:<payment_id>`.

#### `purchases`

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK a `usuarios` |
| `provider` | VARCHAR(20) | `stripe`, `mercadopago` |
| `plan` | VARCHAR(20) | `free`, `creator`, `pro` |
| `credits` | INTEGER | créditos acreditados |
| `amount_cents` | INTEGER | monto |
| `currency` | VARCHAR(10) | default `usd` |
| `status` | VARCHAR(20) | `pending`, `paid`, `failed`, `refunded` |
| `external_id` | VARCHAR(255) | único |
| `idempotency_key` | VARCHAR(100) | único |
| `created_at`, `updated_at` | TIMESTAMPTZ | auditoría |

### 7.3 Migraciones

- Esquema inicial: `init-scripts/01-init-schema.sql`, `02-social-accounts.sql`, `04-purchases.sql`.
- Rol de runtime: `init-scripts/03-app-role.sh` crea `clipsai_app` con permisos mínimos.
- Migraciones posteriores: `main.py` en el arranque (idempotentes).
- No hay versionado de migraciones ni rollback automático.
- Para bases nuevas, el DDL inicial y las migraciones de runtime deben converger; para bases existentes, las migraciones cubren columnas y constraints.

---

## 8. Motor de clips

### 8.1 Entrada y salida

**Entrada:**

- Ruta o URL del video.
- Ruta o texto de transcripción (opcional).
- `RenderConfig` (opcional): estilo de subtítulos, animación, watermark, resolución, fps, hook teaser, SFX.
- Callback de progreso.

**Salida:**

- Lista de clips candidatos con `start_time`, `end_time`, `score`, `title`, `hook`, `viral_report`.
- Segmentos de transcripción con timestamps de palabra (para ASS y hook).
- Metadatos de render.

### 8.2 Obtención de transcripción

Prioridad:

1. **Whisper** sobre el video (`faster-whisper`, idioma `es` por defecto).
2. **Archivo de transcripción** provisto (`.txt`, `.srt`; el worker también acepta `.vtt`).
3. **Transcripción en base** (`videos.transcript`).

Si no hay timestamps de palabra, el motor aplica su parser y, si es necesario, recurre a Whisper. Si no se obtienen segmentos, el job falla con un diagnóstico explícito (no hay fallback heurístico silencioso).

### 8.3 Selección semántica

- La selección de clips usa **Anthropic Claude** (`ANTHROPIC_API_KEY`) de forma obligatoria.
- La detección de hooks (`hook_service.py`) admite además proveedores OpenAI-compatible: OpenAI, OpenRouter y DeepSeek.
- El prompt pide clips con:
  - `start_time`, `end_time`
  - `score` 0–100
  - `headline` / título
  - `viral_report`: `hook_strength`, `emotional_trigger`, `trend_alignment`, `clarity`, `viral_reason`, `suggested_hashtags`, `call_to_action`
- El contrato está en `backend/core/schemas.py` (`ViralClipCandidate`, `ViralReport`).
- Si Claude falla o falta la API key, el job queda `failed` con mensaje `Error en API de Claude: ...`. No se inventan clips.

### 8.4 Catálogo de subtítulos

`backend/core/caption_catalog.py` define estilos ASS canónicos. Estilos actuales:

- `karaoke_yellow` (default)
- `neon_green`
- `minimal_white`

Cada estilo define fuente, tamaño, colores, borde, sombra, alineación y márgenes. Las animaciones se validan contra un catálogo de IDs y se aplican al generar el ASS.

### 8.5 Render con FFmpeg

`ffmpeg_service.py` concentra:

- Corte de segmentos.
- Reencuadre 9:16.
- Generación y quema de ASS.
- Hook teaser (B&W + zoom).
- SFX por mood.
- Zoom dinámico por RMS.
- Watermark.
- Loudness normalization.
- Outro.
- Fallback de encoder.

`video_processor.py` (raíz) contiene lógica de procesamiento usada por el motor y por pruebas; comparte criterios con el worker.

### 8.6 Re-trim

`retrim_service.py`:

- Valida el rango contra la duración real del video.
- Reutiliza segmentos y video fuente.
- Permite cambiar estilo/animación y subtítulos.
- Preserva metadata y estado de publicación.
- Guarda el contador en `clip.tags["_retrim"]` (sin migración).
- Límite configurable (`RETRIM_MAX_PER_CLIP`, 3 por defecto).

### 8.7 Formatos y límites

| Elemento | Límite |
|---|---|
| Video (multipart / URL) | 500 MB |
| Transcripción | 10 MB en worker; 50.000 caracteres al leer `.txt` en backend |
| Duración de clip | 15–60 s |
| Hook teaser | 5 s objetivo (4,5–5,5 s) |
| Re-trims por clip | 3 |
| Extensiones de video backend | `.mp4`, `.mov`, `.avi` |
| Extensiones de video worker | `.mp4`, `.mov`, `.avi`, `.mkv`, `.webm` |
| Extensiones de transcripción backend | `.txt`, `.srt` |
| Extensiones de transcripción worker | `.txt`, `.srt`, `.vtt` |

---

## 9. Worker GPU en RunPod

### 9.1 Rol

El worker es un handler serverless que ejecuta el motor sin FastAPI ni PostgreSQL. Recibe un payload con video, transcripción y configuración; devuelve clips renderizados y subidos a R2.

### 9.2 Imagen

`worker.Dockerfile`:

- Base PyTorch 2.7.1 + CUDA 12.8 + cuDNN 9.
- FFmpeg BtbN con `h264_nvenc` y `libx264`.
- Fuentes DejaVu, Noto Sans y Noto Color Emoji.
- SFX generados con `lavfi`.
- Checks de build: `h264_nvenc`, `libx264`, fuentes y versiones.
- Caché de Hugging Face en `/runpod-volume/hf_cache`.

### 9.3 Handler

`backend/handler.py`:

- Valida límites de tamaño y extensiones.
- Descarga video y transcripción con protección SSRF y redirects controlados.
- Ejecuta `engine.py` para obtener clips.
- Renderiza cada clip vertical con FFmpeg.
- Sube cada clip a R2 con key `clips/<video_id>/<n>_vertical.mp4`.
- Devuelve `url_r2`, título, hook, score, tiempos, duración y motivo.
- En fallo, devuelve `status: FAILED` con `error_tipo` y detalle.

### 9.4 Integración con el backend

`runpod_service.py`:

- `is_runpod_configured()`: requiere `RUNPOD_API_KEY` y `RUNPOD_ENDPOINT_ID`.
- `process_local_video_via_runpod()`: sube el video local a `runpod-inputs/` y llama al endpoint.
- `process_video_via_runpod()`: usa URLs públicas o prefirmadas.
- Llama a `/runsync`; si el job queda en curso, hace polling a `/status/{id}`.
- Timeouts: `RUNPOD_REQUEST_TIMEOUT_SECONDS` (95 s), `RUNPOD_TIMEOUT_SECONDS` (1800 s), `RUNPOD_POLL_INTERVAL_SECONDS` (2 s).
- Normaliza la respuesta y valida que haya segmentos de transcripción.

### 9.5 Consideraciones operativas

- **Cold start:** la primera invocación puede tardar por carga de imagen y modelo Whisper.
- **Network volume:** recomendado para cachear modelos y evitar descargas repetidas.
- **GPU:** se requiere NVENC para el camino rápido; si no está disponible, el render cae a CPU.
- **Concurrencia:** el worker procesa un payload por invocación; la concurrencia se configura en RunPod.
- **Costo:** se cobra por tiempo de GPU; el backend no reintenta indefinidamente.
- **Versionado:** cada cambio del motor requiere reconstruir y publicar la imagen del worker.

---

## 10. Frontend React

### 10.1 Rutas

| Ruta | Página | Acceso |
|---|---|---|
| `/` | Landing | Público |
| `/auth` | Login / registro | Público |
| `/login` | Redirección a `/auth` | Público |
| `/politica-de-privacidad` | Privacidad | Público |
| `/terminos-y-condiciones` | Términos | Público |
| `/eliminacion-de-datos` | Eliminación de datos | Público |
| `/dashboard` | Dashboard | Protegido |
| `/upload` | Subida | Protegido |
| `/jobs/:jobId` | Estado del job | Protegido |
| `/clips` | Biblioteca | Protegido |
| `/billing` | Facturación y créditos | Protegido |
| `/credits` | Redirección a `/billing` | Protegido |
| `/dashboard/integrations` | Integraciones | Protegido |
| `/integrations` | Redirección | Protegido |
| `*` | Redirección a `/dashboard` | Protegido |

`ProtectedLayout` espera la carga de `AuthContext`; si no hay usuario, redirige a `/auth`. Existe `VITE_ALLOW_ANONYMOUS=true` para pruebas de layout sin sesión.

### 10.2 Páginas

- **LandingPage:** nueva experiencia visual Dala, marca animada, fondo con partículas esféricas, muestra de línea de tiempo, proceso y CTA.
- **AuthPage:** login y registro.
- **UploadPage:** pestañas archivo/URL, dropzone, transcripción opcional, subida directa a R2, video de muestra, banner de job activo.
- **JobStatusPage:** progreso, estados, clips completados, SSE y enlaces de descarga.
- **DashboardPage:** resumen de actividad y métricas.
- **ClipLibraryPage:** grilla, búsqueda, filtros, orden, acciones, exportación.
- **BillingPage:** saldo, historial, planes y checkout.
- **IntegrationsPage:** estado de YouTube, Instagram y TikTok, conectar/desconectar.
- **SettingsPage:** perfil, avatar, tema y contraseña.
- **Legal:** privacidad, términos y eliminación de datos.

### 10.3 Componentes principales

- `Layout`, `Navbar`, `Sidebar`, `Footer`, `ProfileMenu`, `Avatar`.
- `ProtectedRoute`.
- `ExportDropdown`.
- Componentes por dominio: `landing/`, `upload/`, `job-status/`, `clip-library/`, `billing/`, `dashboard/`, `integrations/`, `settings/`, `auth/`, `legal/`.

### 10.4 Capa de datos

- `src/lib/apiClient.ts`: cliente HTTP con timeout, `AbortController`, `credentials: 'include'`, manejo de errores y parseo JSON.
- `src/services/api.ts`: servicios por dominio (`authService`, `videoService`, `jobService`, `statsService`, `creditService`, `billingService`, `metricsService`, `userService`, `clipService`, `exportService`).
- `VITE_API_URL`: base de la API. Si no está definida, se usa el origen actual o el fallback de producción en algunos componentes.
- SSE: `usePublishSSE` usa `EventSource` con `withCredentials`.

### 10.5 Estilos y build

- Tailwind CSS con utilidades y clases propias (`btn-custom`, `alert-custom`, `dropzone-neon`).
- Tema oscuro con acentos verde lima.
- `vite.config.ts` define alias `@` y `frontend_common`, puerto 3000 y proxy `/api` en desarrollo.
- Build: `npm run build` ejecuta `tsc -b && vite build`.
- `vercel.json` reescribe todo a `index.html` y aplica cabeceras de seguridad.
- `nginx.conf` hace lo mismo para la imagen Docker.

---

## 11. Almacenamiento y multimedia

### 11.1 Storage local

- Directorio base por defecto: `/tmp/clipsai` (Linux) o equivalente.
- Uploads: `UPLOAD_DIR` (default `/tmp/clipsai/uploads`).
- Clips renderizados: `STORAGE_CLIPS_DIR` (default `/tmp/clipsai/clips`).
- Limpieza: `STORAGE_DIR` / `STORAGE_PATH` (default `/tmp/clipsai`).
- Es **efímero**: en Render/Koyeb/Cloud Run se pierde al reiniciar.
- `docker-compose.yml` monta `./storage` en `/app/storage` y `/storage`, pero el código solo lo usa si se configuran las variables correspondientes.

### 11.2 Cloudflare R2

- Cliente S3 con `boto3`, firma `s3v4`.
- Variables: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL`, `AWS_REGION`, `BUCKET_NAME`, `R2_PUBLIC_URL`.
- Prefijos gestionados:
  - `uploads/`: subidas directas del usuario.
  - `runpod-inputs/`: videos temporales para el worker.
  - `clips/`: clips finales.
- URL pública: `https://videos.clipsai.xyz` por defecto.
- Purga y lifecycle de 24 h para `uploads/` (si se configura en R2).
- `r2_object_key_from_url()` permite mapear URLs a keys para eliminar objetos.

### 11.3 URLs firmadas

- `media_signing.py` genera `?exp=<timestamp>&sig=<hmac>`.
- Firma HMAC-SHA256 sobre `clip_id:exp`.
- Secreto: `STORAGE_SIGN_KEY` o `JWT_SECRET` como fallback.
- TTL: `MEDIA_URL_TTL_SECONDS` (3600 s por defecto).
- La descarga `/clips/{id}/descarga` es pública para crawlers de Meta; el resto de accesos usa la sesión o la URL firmada.

### 11.4 Límites y validaciones

- Tamaño máximo de video: 500 MB.
- Tamaño máximo de transcripción: 10 MB en worker.
- Validación de extensión y tipo.
- Validación de espacio libre antes de escribir (500 MB mínimos).
- Limpieza de archivos temporales al finalizar el job.

---

## 12. Publicación y OAuth

### 12.1 Plataformas

| Plataforma | Servicio | Flujo |
|---|---|---|
| YouTube | `youtube_service.py` | OAuth Google, subida de video |
| Instagram | `instagram_service.py` | OAuth Meta, contenedor + publish |
| TikTok | `tiktok_service.py` | OAuth TikTok, subida/publicación |
| Webhook | `publish_service.py` | POST a `PUBLISH_WEBHOOK_URL` |

### 12.2 OAuth

- **YouTube:** Google OAuth 2.0, scopes `youtube.readonly` y `youtube.upload`.
- **Instagram:** Meta Graph, scopes `instagram_basic`, `instagram_content_publish`, `pages_show_list`.
- **TikTok:** scopes `user.info.basic`, `video.upload`, `video.publish`, con PKCE.
- Callbacks:
  - `https://api.clipsai.xyz/auth/social/youtube/callback`
  - `https://api.clipsai.xyz/auth/social/instagram/callback`
  - `https://api.clipsai.xyz/auth/social/tiktok/callback`
- Los callbacks que apunten a túneles temporales se normalizan a `PUBLIC_BACKEND_URL`.
- Los tokens se guardan cifrados con AESGCM (`VAULT_KEY`).
- Al desconectar una cuenta se eliminan sus tokens.

### 12.3 Flujo de publicación

1. El usuario elige clip, plataforma y caption.
2. Se valida ownership del clip.
3. Se busca la cuenta social del usuario.
4. Se refresca el token si está por expirar.
5. Se sube el archivo a la plataforma.
6. Se guarda `post_id`, URL y fecha.
7. Se emite el estado por SSE.
8. Si falla, se marca `FAILED` y se registra el error.

### 12.4 Webhook genérico

- Si `PUBLISH_WEBHOOK_URL` está configurado, se envía un POST con los datos del clip.
- Si no, se genera un resultado sintético para no bloquear el flujo de desarrollo.
- El webhook permite integrar Zapier, Make, n8n u otro automatizador.

---

## 13. Créditos y facturación

### 13.1 Reglas

- 1 crédito = 1 minuto, `ceil(duración / 60)`.
- La duración se obtiene de la base o con `ffprobe`.
- Sin duración válida, el job no se crea (HTTP 422).
- Si el saldo es insuficiente, se devuelve HTTP 402.
- El débito y el job se confirman en la misma transacción.
- Si el job falla, se reembolsa el `usage` una sola vez.
- Los administradores y usuarios exentos no consumen créditos.

### 13.2 Ledger

`credit_transactions` es la fuente de verdad:

- `free_trial`: +60 al registrarse.
- `usage`: negativo al crear el job.
- `refund`: positivo al fallar.
- `purchase`: positivo al acreditar una compra.

Cada movimiento tiene `idempotency_key` único, lo que evita dobles cobros o dobles reembolsos.

### 13.3 Planes

| Plan | Créditos | Precio por defecto |
|---|---:|---:|
| Free | 15 | USD 0 |
| Creator | 150 | USD 9,99 |
| Pro | 500 | USD 29,99 |

Los valores se configuran con `BILLING_FREE_CREDITS`, `BILLING_CREATOR_CREDITS`, `BILLING_PRO_CREDITS`, `BILLING_CREATOR_PRICE_CENTS`, `BILLING_PRO_PRICE_CENTS` y `BILLING_CURRENCY`.

### 13.4 Checkout

- `POST /billing/checkout` acepta `plan` y `provider` (`stripe` o `mercadopago`).
- Stripe: crea una sesión Checkout `mode=payment` con metadata `user_id`, `plan` y `credits`.
- MercadoPago: crea una preferencia Checkout Pro.
- El frontend redirige a la URL devuelta.
- Al volver, el frontend consulta el estado en `/billing/purchases`.

### 13.5 Webhooks de pago

- **Stripe:** valida `Stripe-Signature` con HMAC SHA-256 sobre `timestamp.body`.
- **MercadoPago:** valida firma y consulta el pago.
- Ambos acreditan créditos de forma idempotente y registran `purchases`.
- En producción, los secretos son obligatorios; en desarrollo se permite modo permisivo para pruebas.

---

## 14. Seguridad

### 14.1 Autenticación

- bcrypt con 12 rondas.
- Límite de 72 bytes en contraseña (comportamiento nativo de bcrypt).
- JWT HS256/384/512; no se permiten algoritmos `none` ni asimétricos.
- Cookie HttpOnly, `SameSite` configurable, `Secure` forzado en producción.
- Revocación por `token_version`.
- Rate limit de 5 req/min por IP en registro/login.

### 14.2 Autorización

- Cada recurso se valida contra `current_user.id`.
- Los clips, videos y jobs ajenos devuelven 404/403 sin filtrar existencia.
- `is_admin` habilita privilegios acotados.
- `credits_exempt` evita el débito.

### 14.3 Secretos y cifrado

- `VAULT_KEY` (32 bytes en base64 o texto) cifra tokens OAuth con AESGCM.
- Si `VAULT_KEY` falta, se genera una clave aleatoria en cada llamada: los tokens cifrados no se pueden descifrar de forma consistente. **Configurarla siempre en producción y respaldarla.**
- `STORAGE_SIGN_KEY` firma URLs de clips; si falta, usa `JWT_SECRET`.
- `RUNPOD_WEBHOOK_SECRET` autentica callbacks del worker con HMAC.
- Los logs redactan tokens y URLs sensibles.

### 14.4 Red y HTTP

- CORS con orígenes explícitos y regex.
- TrustedHost en producción.
- Rate limit global por IP.
- Límite de body JSON de 1 MB.
- Validación de `Origin`/`Referer` para métodos mutables cuando hay cookie de sesión (mitigación CSRF).
- Cabeceras de seguridad y CSP.
- Preflight OPTIONS controlado.
- `X-Request-ID` para trazabilidad.

### 14.5 SSRF y descargas

- `backend/core/security/ssrf_guard.py` valida URLs.
- Se resuelve DNS y se rechazan IPs privadas, loopback, link-local y metadata.
- Los redirects se siguen manualmente con validación por hop (máximo 5).
- La importación desde URL tiene whitelist de dominios (YouTube, Twitch, R2 público).
- El worker aplica la misma protección al descargar video/transcripción.

### 14.6 Webhooks

- RunPod: firma HMAC sobre el body crudo.
- Stripe: firma `Stripe-Signature`.
- MercadoPago: validación de firma y consulta del pago.
- Idempotencia para no aplicar dos veces el mismo callback.

### 14.7 Base de datos

- Rol de runtime con privilegios mínimos (`APP_DATABASE_URL`).
- Rol owner para DDL/migraciones (`DATABASE_URL`).
- `init-scripts/03-app-role.sh` crea el rol limitado.
- CHECKs de estado, progreso, saldo y plataformas.

### 14.8 Riesgos y pendientes

- **Secreto histórico expuesto:** `docs/SECURITY_HARDENING.md` documenta una clave que debe rotarse y purgarse del historial. El CI de gitleaks lo trata como deuda conocida.
- Rate limiter en memoria: no se comparte entre instancias.
- Sin WAF ni protección DDoS propia (se delega en el proveedor).
- Sin auditoría de accesos a nivel de fila.
- Sin MFA.
- Sin bloqueo de cuenta por intentos fallidos (solo rate limit por IP).

---

## 15. Configuración y variables de entorno

> Copiar `.env.example` a `.env` y completar. Nunca commitear valores reales.

### 15.1 App y base de datos

| Variable | Default / nota |
|---|---|
| `APP_ENV` | `development`; en producción `production` |
| `APP_NAME` | `clipsai — FastAPI backend` |
| `DATABASE_URL` | PostgreSQL; acepta `postgres://`, `postgresql://` |
| `APP_DATABASE_URL` | Rol de runtime con privilegios mínimos |
| `POSTGRES_USER` | `clipsai` |
| `POSTGRES_PASSWORD` | obligatoria en Docker |
| `POSTGRES_DB` | `clipsai` |
| `POSTGRES_PORT` | `5432` |
| `POSTGRES_TZ` | `UTC` |
| `APP_DB_USER` | `clipsai_app` |
| `APP_DB_PASSWORD` | password del rol de runtime |

### 15.2 Autenticación y sesión

| Variable | Default / nota |
|---|---|
| `JWT_SECRET` | mínimo 16 chars; obligatorio seguro en producción |
| `JWT_ALGORITHM` | `HS256` (HS384/HS512 permitidos) |
| `JWT_EXPIRE_MINUTES` | `480` |
| `SESSION_COOKIE_NAME` | `clipsai_session` |
| `SESSION_COOKIE_SAMESITE` | `lax` |
| `SESSION_COOKIE_SECURE` | `true` en producción |
| `SESSION_COOKIE_DOMAIN` | opcional, para subdominios |
| `VAULT_KEY` | 32 bytes; cifra tokens OAuth |
| `STORAGE_SIGN_KEY` | HMAC de URLs de clips |
| `MEDIA_URL_TTL_SECONDS` | `3600` |

### 15.3 LLM

| Variable | Default / nota |
|---|---|
| `ANTHROPIC_API_KEY` | principal |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` en config; el ejemplo usa otro valor |
| `ANTHROPIC_VERSION` | `2023-06-01` |
| `OPENAI_API_KEY` | opcional |
| `OPENROUTER_API_KEY` | opcional |
| `OPENROUTER_MODEL` | `anthropic/claude-3.5-sonnet` |
| `OPENROUTER_ENDPOINT` | `https://openrouter.ai/api/v1/chat/completions` |
| `DEEPSEEK_API_KEY` | opcional |
| `MODEL` | `deepseek-chat` |
| `API_ENDPOINT` | `https://api.deepseek.com/v1/chat/completions` |

### 15.4 Media y storage

| Variable | Default / nota |
|---|---|
| `UPLOAD_DIR` | `/tmp/clipsai/uploads` |
| `STORAGE_CLIPS_DIR` | `/tmp/clipsai/clips` |
| `STORAGE_DIR` / `STORAGE_PATH` | base de limpieza; `/tmp/clipsai` |
| `RETRIM_MAX_PER_CLIP` | `3` |
| `AWS_ACCESS_KEY_ID` | R2 |
| `AWS_SECRET_ACCESS_KEY` | R2 |
| `AWS_ENDPOINT_URL` | endpoint R2 |
| `AWS_REGION` | `auto` |
| `BUCKET_NAME` | `clipsai-videos` |
| `R2_PUBLIC_URL` | `https://videos.clipsai.xyz` (default del worker) |

### 15.5 RunPod

| Variable | Default / nota |
|---|---|
| `RUNPOD_API_KEY` | obligatoria para delegar |
| `RUNPOD_ENDPOINT_ID` | obligatoria para delegar |
| `RUNPOD_WEBHOOK_SECRET` | obligatoria en producción |
| `RUNPOD_REQUEST_TIMEOUT_SECONDS` | `95` |
| `RUNPOD_TIMEOUT_SECONDS` | `1800` |
| `RUNPOD_POLL_INTERVAL_SECONDS` | `2` |

### 15.6 Billing

| Variable | Default / nota |
|---|---|
| `STRIPE_SECRET_KEY` | Stripe |
| `STRIPE_PUBLISHABLE_KEY` | Stripe |
| `STRIPE_WEBHOOK_SECRET` | Stripe |
| `MERCADOPAGO_ACCESS_TOKEN` | MercadoPago |
| `MERCADOPAGO_WEBHOOK_SECRET` | MercadoPago |
| `BILLING_CURRENCY` | `usd` |
| `BILLING_FRONTEND_URL` | URL de retorno |
| `BILLING_FREE_CREDITS` | `15` |
| `BILLING_CREATOR_CREDITS` | `150` |
| `BILLING_PRO_CREDITS` | `500` |
| `BILLING_CREATOR_PRICE_CENTS` | `999` |
| `BILLING_PRO_PRICE_CENTS` | `2999` |

### 15.7 OAuth

| Variable | Default / nota |
|---|---|
| `GOOGLE_CLIENT_ID` | YouTube |
| `GOOGLE_CLIENT_SECRET` | YouTube |
| `GOOGLE_REDIRECT_URI` | callback de YouTube |
| `INSTAGRAM_CLIENT_ID` | Meta |
| `INSTAGRAM_CLIENT_SECRET` | Meta |
| `INSTAGRAM_REDIRECT_URI` | callback de Instagram |
| `FACEBOOK_CLIENT_ID` | alias Meta |
| `FACEBOOK_CLIENT_SECRET` | alias Meta |
| `TIKTOK_CLIENT_KEY` | TikTok |
| `TIKTOK_CLIENT_SECRET` | TikTok |
| `TIKTOK_REDIRECT_URI` | callback de TikTok |
| `TIKTOK_SCOPES` | `user.info.basic,video.upload,video.publish` |
| `PUBLIC_BACKEND_URL` | `https://api.clipsai.xyz` |
| `FRONTEND_URL` | `https://clipsai.xyz` |
| `FRONTEND_REDIRECT_URL` | `https://clipsai.xyz` |
| `PRIVACY_POLICY_URL` | URL legal |
| `TERMS_OF_SERVICE_URL` | URL legal |
| `DATA_DELETION_URL` | URL legal |

### 15.8 Red y seguridad HTTP

| Variable | Default / nota |
|---|---|
| `CORS_ORIGIN_REGEX` | `https://.*\.clipsai\.xyz` |
| `CORS_EXTRA_ORIGINS` | orígenes adicionales separados por comas |
| `ALLOWED_HOSTS` | lista separada por comas |
| `SECURITY_RATE_LIMIT` | `120` producción / `5000` desarrollo |
| `PUBLISH_WEBHOOK_URL` | opcional |
| `NGROK_AUTHTOKEN` | solo desarrollo |
| `NGROK_DOMAIN` | `api.clipsai.xyz` |

### 15.9 Frontend

| Variable | Default / nota |
|---|---|
| `VITE_API_URL` | base de la API |
| `VITE_ALLOW_ANONYMOUS` | `true` para layout sin sesión (solo pruebas) |

> **Gap conocido:** `.env.example` no incluye algunas variables nuevas (billing, `R2_PUBLIC_URL`, timeouts de RunPod, storage). La lista completa y vigente es la de `config.py` y los servicios que leen `os.getenv`.

---

## 16. Puesta en marcha

### 16.1 Requisitos

- Docker Desktop + Docker Compose.
- Node.js >= 20.19 (si se ejecuta el frontend fuera de Docker).
- Python 3.11 (si se ejecuta el backend fuera de Docker).
- FFmpeg (si se ejecuta el motor local fuera de Docker).
- Cuenta de Cloudflare R2 (para producción).
- Cuenta de RunPod (opcional, para GPU).
- Credenciales OAuth (opcional, para publicación).

### 16.2 Opción A — Docker Compose completo

```powershell
Copy-Item .env.example .env
# Completar JWT_SECRET, POSTGRES_PASSWORD, VAULT_KEY y credenciales opcionales
docker compose up -d --build
docker compose ps
```

Servicios:

- `db`: PostgreSQL 15 en `localhost:5432`.
- `backend_fastapi`: `http://localhost:8000` (`/health`, `/docs`).
- `frontend_react`: `http://localhost:3000`.
- `ngrok`: túnel al backend.

### 16.3 Opción B — Híbrida

```powershell
.\start-dev.ps1
```

Levanta DB y backend en Docker, y el frontend con Vite en local. También abre ngrok.

### 16.4 Opción C — Manual

Backend:

```powershell
cd backend_fastapi
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Frontend:

```powershell
cd frontend_react
npm install
npm run dev
```

Base de datos:

```powershell
docker compose up -d db
```

### 16.5 Tests

```powershell
# Backend (usar el venv del proyecto en Windows)
.\.venv\Scripts\python.exe -m pytest -q -x --tb=short

# Frontend
npm --prefix frontend_react run test:unit
```

> En Windows, el Python del sistema puede fallar por Application Control al cargar una DLL de Pydantic. Usar `.venv\Scripts\python.exe`. El comando `pytest` del `AGENTS.md` asume el entorno activado.

### 16.6 Worker

```powershell
docker build -f worker.Dockerfile -t mfboggio/clipsai-worker:local .
docker push mfboggio/clipsai-worker:local
```

Luego actualizar la imagen en el endpoint de RunPod y configurar las variables de entorno del worker (R2, `R2_PUBLIC_URL`, `HF_HOME`, etc.).

---

## 17. Tests y CI

### 17.1 Backend

- Suite en `backend_fastapi/tests/`.
- **894 tests recolectados** en la última medición.
- Cobertura reportada: 76,9 % (por debajo del objetivo de 80 % de la cátedra).
- Incluye tests de:
  - Pipeline E2E.
  - Motor y cobertura de ramas.
  - Seguridad y hardening.
  - Jobs, DB y reconexión.
  - RunPod (normalización, polling, fallos).
  - Retrim, watermark, subtítulos y hooks.
  - Billing, créditos e idempotencia.
  - Publicación, SSE y redes.
  - Importación desde URL y SSRF.
  - Routers y servicios.

Comando:

```powershell
.\.venv\Scripts\python.exe -m pytest -q -x --tb=short
```

### 17.2 Frontend

- 7 tests en `frontend_react/tests/` (`node --test`).
- Cubren lógica de billing UI y copys de publicación.
- Comando: `npm --prefix frontend_react run test:unit`.

### 17.3 CI

`.github/workflows/security.yml`:

- **backend-security:** instala `requirements-test.txt`, ejecuta un subconjunto de tests de seguridad y `pip-audit` (excluyendo torch).
- **frontend-security:** `npm ci`, `npm audit --audit-level=high` y `npm run build`.
- **secrets-history:** `gitleaks` sobre commits nuevos en PR y sobre todo el historial en push (informativo por la deuda histórica).

**Limitación:** el CI no ejecuta la suite completa de backend ni los tests de frontend. La cobertura y la regresión se verifican localmente.

---

## 18. Despliegue

### 18.1 Backend en Render

- Blueprint: `backend_fastapi/render.yaml`.
- Runtime: Docker.
- Root y contexto: raíz del repositorio.
- Dockerfile: `backend_fastapi/Dockerfile`.
- Healthcheck: `/health`.
- Variables: las de la sección 15, cargadas en el panel de Render.
- La base puede ser Render PostgreSQL, Neon u otro proveedor compatible.
- El storage local es efímero; los clips finales deben estar en R2.

### 18.2 Frontend en Vercel

- `frontend_react/vercel.json`.
- Framework: Vite.
- Build: `npm run build`.
- Output: `dist`.
- Rewrites: todo a `index.html`.
- Cabeceras: HSTS, CSP, X-Frame-Options, etc.
- `VITE_API_URL` debe apuntar al backend público.

### 18.3 Frontend con nginx

- `frontend_react/Dockerfile` construye con Node 20 y sirve con nginx.
- `nginx.conf` incluye rewrites SPA y cabeceras de seguridad.
- Útil para despliegues en VPS o Kubernetes.

### 18.4 Dominios

| Servicio | URL |
|---|---|
| Frontend | `https://clipsai.xyz` |
| API | `https://api.clipsai.xyz` |
| Fallback backend | `https://clipsai-backend.onrender.com` |
| R2 público | `https://videos.clipsai.xyz` |

### 18.5 Base de datos

- PostgreSQL 15.
- En Docker: volumen `clipsai_postgres_data`.
- En producción: servicio gestionado con backups.
- Aplicar `init-scripts/` en la primera inicialización.
- Ejecutar `03-app-role.sh` como owner si el volumen ya existe.
- Las migraciones de runtime se aplican solas al arrancar el backend.

### 18.6 Worker

- Construir `worker.Dockerfile`.
- Publicar en Docker Hub o registry privado.
- Crear endpoint serverless en RunPod con GPU.
- Configurar network volume para `HF_HOME`.
- Configurar variables R2 y `R2_PUBLIC_URL`.
- Ajustar concurrencia, timeout y presupuesto.
- Actualizar `RUNPOD_ENDPOINT_ID` en el backend.

### 18.7 Checklist de producción

- [ ] `APP_ENV=production`.
- [ ] `JWT_SECRET` seguro y distinto del default.
- [ ] `VAULT_KEY` de 32 bytes configurada y respaldada.
- [ ] `POSTGRES_PASSWORD` y `APP_DB_PASSWORD` seguras.
- [ ] `DATABASE_URL` y `APP_DATABASE_URL` con roles separados.
- [ ] `RUNPOD_WEBHOOK_SECRET` configurado.
- [ ] `ALLOWED_HOSTS` y CORS restringidos.
- [ ] `SESSION_COOKIE_SECURE=true`.
- [ ] R2 con lifecycle para `uploads/`.
- [ ] Bucket R2 con dominio público correcto.
- [ ] Stripe/MercadoPago con webhooks apuntando al backend.
- [ ] OAuth callbacks registrados en Google/Meta/TikTok.
- [ ] Backups de base de datos.
- [ ] Rotación del secreto histórico expuesto.
- [ ] Monitoreo de logs y alertas de errores 5xx.

---

## 19. Operación y resolución de problemas

| Síntoma | Causa probable | Solución |
|---|---|---|
| El backend arranca en “API-only” | DB inaccesible o credenciales malas | Revisar `DATABASE_URL`, red y healthcheck de `db` |
| Job queda en `processing` para siempre | Proceso interrumpido o worker colgado | Reiniciar backend (marca huérfanos y reembolsa) o revisar RunPod |
| `[Errno 28] No space left on device` | Storage efímero lleno | Limpiar `/tmp/clipsai`, montar volumen o usar R2 |
| Los subtítulos no se ven | Faltan fuentes en la imagen | Verificar DejaVu/Noto en el contenedor |
| `h264_nvenc` no disponible | GPU o driver sin NVENC | Usar `libx264` o revisar el host |
| Error 402 al crear job | Créditos insuficientes | Comprar créditos o usar cuenta exenta |
| Error 422 “no se pudo determinar la duración” | `ffprobe` falló | Verificar que el video tenga audio/video válido |
| OAuth vuelve a `localhost` | Callback desactualizado | Configurar `PUBLIC_BACKEND_URL` y los redirect URIs |
| SSE no conecta | Cookie bloqueada o CORS | Revisar `withCredentials`, `SameSite`, CORS y HTTPS |
| Webhook de pago no acredita | Firma inválida o secreto malo | Revisar `STRIPE_WEBHOOK_SECRET` / `MERCADOPAGO_WEBHOOK_SECRET` |
| Clips no aparecen en producción | Se guardaron en disco efímero | Configurar R2 y procesar vía worker |
| Worker tarda mucho la primera vez | Cold start | Mantener warm pool o reducir imagen |
| `VAULT_KEY` ausente | Tokens OAuth indescifrables | Configurar y respaldar `VAULT_KEY` |
| CI falla por gitleaks | Secreto histórico | Rotar y purgar; el PR solo escanea commits nuevos |

### Logs útiles

- Backend: `docker compose logs -f backend_fastapi`.
- DB: `docker compose logs -f db`.
- Worker: panel de RunPod.
- Seguridad: logs con prefijo `clipsai.security`.
- Jobs: prefijo `[JOB <id>]`.
- Publicación: prefijo `[publish]`.
- RunPod: prefijo `[runpod]`.

---

## 20. Deuda técnica, limitaciones y roadmap

### 20.1 Deuda técnica

| Área | Deuda | Impacto |
|---|---|---|
| Migraciones | Sin Alembic; DDL idempotente en runtime | Riesgo de divergencia y arranques lentos |
| Rate limiting | En memoria, por proceso | No sirve con múltiples instancias |
| Storage | Disco efímero por defecto | Pérdida de archivos si no se usa R2 |
| Tests | Suite completa fuera del CI | Regresiones pueden pasar |
| Cobertura | 76,9 % (< 80 %) | Falta cubrir ramas |
| Configuración | `.env.example` incompleto | Errores de despliegue |
| Créditos | Emails exentos hardcodeados en `credits_policy.py` | Cambios requieren deploy |
| Secretos | Clave histórica expuesta | Riesgo de seguridad |
| Worker | Cold start y versionado manual | Latencia y deriva |
| Frontend | Sin tests E2E de navegador | Flujos críticos sin cobertura |
| Observabilidad | Solo logs | Sin trazas ni métricas agregadas |
| Accesibilidad | Parcial | Falta auditoría formal |
| i18n | Solo español | Sin multi-idioma |

### 20.2 Limitaciones funcionales

- No hay publicación programada activa: existen `ScheduledPost` y stubs en `backend/`, pero no un scheduler conectado a la API.
- No hay analíticas de rendimiento por red.
- No hay editor de timeline multipista integrado (sí existe un laboratorio experimental en `scripts/edit_lab.py`).
- No hay traducción ni doblaje.
- No hay colaboración multiusuario.
- No hay suscripciones recurrentes.
- No hay aplicación móvil.

### 20.3 Roadmap sugerido

1. **Corto plazo:** Alembic, completar `.env.example`, rotar secreto histórico, rate limiter con Redis, tests completos en CI.
2. **Mediano plazo:** publicación programada, analíticas de plataformas, editor de timeline, warm pool de workers, observabilidad (Sentry/OpenTelemetry).
3. **Largo plazo:** multi-idioma, colaboración de equipos, suscripciones, app móvil, marketplace de plantillas.

---

## 21. Glosario

| Término | Significado |
|---|---|
| **Clip** | Fragmento vertical de 15–60 s generado a partir de un video largo. |
| **Job** | Ejecución del pipeline sobre un video. |
| **RenderConfig** | Configuración de render: estilo, animación, watermark, fps, hook, SFX. |
| **Hook teaser** | Teaser de 5 s al inicio del clip, en B&W y con zoom. |
| **ASS** | Formato de subtítulos avanzado usado por FFmpeg/libass. |
| **R2** | Cloudflare R2, storage de objetos compatible con S3. |
| **RunPod** | Plataforma de GPU serverless que ejecuta el worker. |
| **SSE** | Server-Sent Events, usado para el estado de publicación. |
| **Retrim** | Re-edición de rango y estilo de un clip existente. |
| **Watermark** | Marca de agua opcional sobre el clip. |
| **Ledger** | Registro auditable de movimientos de créditos. |
| **SSRF** | Server-Side Request Forgery; se mitiga validando URLs y IPs. |
| **HMAC** | Firma simétrica usada en webhooks y URLs firmadas. |
| **AESGCM** | Cifrado autenticado usado para tokens OAuth. |

---

## 22. Referencias

### Documentos del repositorio

- `README.md` — badges de calidad.
- `SISTEMA.md` — documentación histórica (previa a diciembre de 2026).
- `NOTAS.md` — notas operativas breves (desactualizadas).
- `docs/EVALUACION.md` — informe de calidad de la cátedra.
- `docs/SECURITY_HARDENING.md` — hardening y deuda de secretos.
- `docs/OAUTH_PRODUCCION_REVISION.md` — revisión de OAuth en producción.
- `docs/design-reference.md` — referencia de diseño.
- `init-scripts/README.md` — inicialización de la base.
- `.env.example` — plantilla de variables (incompleta; ver sección 15).
- `AGENTS.md` — reglas de trabajo del agente.

### Documentación en runtime

- Swagger UI: `http://localhost:8000/docs` (o el host de producción).
- OpenAPI: `http://localhost:8000/openapi.json`.
- Healthcheck: `http://localhost:8000/health`.

### Comandos rápidos

```powershell
# Estado del repo
git status -s
git diff --stat

# Backend
.\.venv\Scripts\python.exe -m pytest -q -x --tb=short

# Frontend
npm --prefix frontend_react run build -- --silent
npm --prefix frontend_react run test:unit

# Docker
docker compose up -d --build
docker compose logs -f backend_fastapi
docker compose down
```

---

**Fin del documento.** Para cambios de arquitectura, actualizar este archivo y, si corresponde, agregar una nota en `docs/`.
