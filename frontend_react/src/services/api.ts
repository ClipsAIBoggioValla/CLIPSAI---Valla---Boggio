import { http, request } from '@/lib/apiClient'
import { buildClipListQuery, normalizeJob, normalizeVideo, triggerBlobDownload, uploadFileToSignedUrl } from 'frontend_common/services/shared'
import type {
  AuthToken,
  AuthUser,
  ClipResponse,
  ClipUpdate,
  JobResponse,
  StatsSummary,
  UserLogin,
  UserRegister,
  VideoUploadResponse,
} from '@/types/api'

const RAW_BASE: string =
  ((import.meta as unknown as { env?: Record<string, string> })?.env?.VITE_API_URL ?? '').trim()
const BASE_URL = (RAW_BASE || 'https://clipsai-backend.onrender.com').replace(/\/$/, '')

export const authService = {
  login(data: UserLogin): Promise<AuthToken> {
    return http.postJson<AuthToken>('/auth/login', data, { noAuth: true })
  },
  register(data: UserRegister): Promise<AuthUser> {
    return http.postJson<AuthUser>('/auth/registro', data, { noAuth: true })
  },
  me(): Promise<AuthUser> {
    return http.get<AuthUser>('/auth/me')
  },
  logout(): Promise<{ detail: string }> {
    return http.postJson<{ detail: string }>('/auth/logout', {})
  },
}

export const videoService = {
  async uploadDirectToStorage(videoFile: File): Promise<{ file_key: string }> {
    const signed = await http.postJson<{ upload_url: string; file_key: string }>(
      '/api/videos/upload-url',
      { file_name: videoFile.name, file_type: videoFile.type },
    )
    if (!signed.upload_url || !signed.file_key) {
      throw new Error('El backend no devolvió upload_url y file_key')
    }

    await uploadFileToSignedUrl(signed.upload_url, videoFile)

    return { file_key: signed.file_key }
  },
  processDirectUpload(fileKey: string): Promise<import('@/types/api').RunPodProcessResponse> {
    return http.postJson<import('@/types/api').RunPodProcessResponse>(
      '/api/videos/process',
      { file_key: fileKey },
      { timeout: 0 },
    )
  },
  async upload(videoFile: File, transcriptFile?: File | null): Promise<VideoUploadResponse> {
    const fd = new FormData()
    fd.append('video', videoFile, videoFile.name)
    if (transcriptFile) fd.append('transcription', transcriptFile, transcriptFile.name)
    const raw = await http.post<VideoUploadResponse>('/videos', fd, { timeout: 0 })
    return normalizeVideo(raw as VideoUploadResponse & { filename?: string; title?: string })
  },
  createFromUrl(url: string): Promise<{ id: string; filename: string; job_id: string; status: string }> {
    return http.postJson('/api/videos/from-url', { url }, { timeout: 0 })
  },
  async list(): Promise<VideoUploadResponse[]> {
    const raws = await http.get<(VideoUploadResponse & { filename?: string; title?: string })[]>('/videos')
    return raws.map(normalizeVideo)
  },
  /** Issue 34: crear job con video de muestra sin subir archivo. */
  async createSampleJob(): Promise<JobResponse> {
    const raw = await http.post<JobResponse & { id?: string; job_id?: string }>('/videos/sample', JSON.stringify({}))
    return normalizeJob(raw as JobResponse & { id?: string; job_id?: string })
  },
}

export const jobService = {
  async createJob(videoId: string): Promise<JobResponse> {
    const raw = await http.post<JobResponse & { id?: string; job_id?: string }>(`/videos/${videoId}/jobs`)
    return normalizeJob(raw as JobResponse & { id?: string; job_id?: string })
  },
  async getJobStatus(jobId: string): Promise<JobResponse> {
    const raw = await http.get<JobResponse & { id?: string; job_id?: string }>(`/jobs/${jobId}`)
    return normalizeJob(raw as JobResponse & { id?: string; job_id?: string })
  },
}

export const statsService = {
  getSummary(): Promise<StatsSummary> {
    return http.get<StatsSummary>('/stats/summary')
  },
}

export const creditService = {
  getCredits(page = 1, pageSize = 20): Promise<import('@/types/api').CreditsPage> {
    return http.get<import('@/types/api').CreditsPage>(`/billing/credits?page=${page}&page_size=${pageSize}`)
  },
}

export const billingService = {
  getPlans(): Promise<import('@/types/api').BillingPlan[]> {
    return http.get<import('@/types/api').BillingPlan[]>('/billing/plans')
  },
  createCheckout(provider: string, plan: string): Promise<import('@/types/api').CheckoutResponse> {
    return request<import('@/types/api').CheckoutResponse>('/billing/checkout', {
      method: 'POST',
      body: JSON.stringify({ provider, plan }),
      headers: { 'Content-Type': 'application/json' },
    })
  },
  getPurchases(): Promise<import('@/types/api').PurchaseRead[]> {
    return http.get<import('@/types/api').PurchaseRead[]>('/billing/purchases')
  },
  getSubscription(): Promise<import('@/types/api').SubscriptionRead | null> {
    return http.get<import('@/types/api').SubscriptionRead | null>('/billing/subscription')
  },
  openPortal(): Promise<import('@/types/api').CheckoutResponse> {
    return request<import('@/types/api').CheckoutResponse>('/billing/portal', { method: 'POST' })
  },
  cancelSubscription(): Promise<{ provider: string; status: string }> {
    return request<{ provider: string; status: string }>('/billing/cancel', { method: 'POST' })
  },
}

export const metricsService = {
  getMetrics(): Promise<import('@/types/api').MetricsResponse> {
    return http.get<import('@/types/api').MetricsResponse>('/metrics')
  },
}

export const userService = {
  getMe(): Promise<import('@/types/api').UserProfile> {
    return http.get<import('@/types/api').UserProfile>('/users/me')
  },
  updateMe(data: { full_name?: string | null; email?: string | null; avatar_url?: string | null; theme_preference?: string | null }): Promise<import('@/types/api').UserProfile> {
    return request<import('@/types/api').UserProfile>('/users/me', { method: 'PUT', body: JSON.stringify(data), headers: { 'Content-Type': 'application/json' } })
  },
  changePassword(data: { current_password: string; new_password: string }): Promise<{ detail: string }> {
    return http.postJson<{ detail: string }>('/users/me/change-password', data)
  },
}

export const clipService = {
  getClips(params?: import('@/types/api').ClipListParams): Promise<import('@/types/api').ClipListResponse> {
    const qs = buildClipListQuery(params)
    return http.get<import('@/types/api').ClipListResponse>(`/clips${qs}`)
  },
  publishClip(clipId: string, data: import('@/types/api').PublishClipPayload): Promise<import('@/types/api').PublishClipResponse> {
    return http.postJson<import('@/types/api').PublishClipResponse>(`/clips/${clipId}/publicar`, data)
  },
  reRenderClip(clipId: string, options: import('@/types/api').ReRenderRequest): Promise<import('@/types/api').ReRenderResponse> {
    return http.postJson<import('@/types/api').ReRenderResponse>(`/clips/${clipId}/re-render`, options)
  },
  retrimClip(clipId: string, data: import('@/types/api').RetrimRequest): Promise<import('@/types/api').RetrimResponse> {
    return http.postJson<import('@/types/api').RetrimResponse>(`/clips/${clipId}/retrim`, data, { timeout: 0 })
  },
  getRetrimOptions(clipId: string): Promise<import('@/types/api').RetrimOptions> {
    return http.get<import('@/types/api').RetrimOptions>(`/clips/${clipId}/retrim/options`)
  },
  listWatermarks(): Promise<import('@/types/api').WatermarkAsset[]> {
    return http.get<import('@/types/api').WatermarkAsset[]>('/clips/watermarks')
  },
  uploadWatermark(image: File): Promise<import('@/types/api').WatermarkAsset> {
    const form = new FormData()
    form.append('image', image, image.name)
    return http.post<import('@/types/api').WatermarkAsset>('/clips/watermarks', form, { timeout: 30000 })
  },

  list(params?: { video_id?: string; status?: string }): Promise<ClipResponse[]> {
    const qs = buildClipListQuery(params)
    return http.get<ClipResponse[]>(`/clips${qs}`)
  },
  get(clipId: string): Promise<ClipResponse> {
    return http.get<ClipResponse>(`/clips/${clipId}`)
  },
  update(clipId: string, data: ClipUpdate): Promise<ClipResponse> {
    return http.patchJson<ClipResponse>(`/clips/${clipId}`, data)
  },
  remove(clipId: string): Promise<void> {
    return http.delete<void>(`/clips/${clipId}`)
  },
  async downloadClip(clip: import('@/types/api').ClipListItem): Promise<void> {
    const url = buildDownloadUrl(clip)
    await tryDownload(url, `${clip.title || clip.id}.mp4`, () => window.open(url, '_blank'))
  },
}

function cacheBustParam(clip: import('@/types/api').ClipListItem): string {
  return `t=${clip.updated_at ? new Date(clip.updated_at as unknown as string).getTime() : Date.now()}`
}

function buildDownloadUrl(clip: import('@/types/api').ClipListItem): string {
  if (clip.stream_url) {
    return clip.stream_url.startsWith('http') ? clip.stream_url : `${BASE_URL}${clip.stream_url}`
  }
  return `${BASE_URL}/clips/${clip.id}/descarga?${cacheBustParam(clip)}`
}

async function tryDownload(url: string, filename: string, openFallback: () => void): Promise<void> {
  try {
    const headers: Record<string, string> = { 'ngrok-skip-browser-warning': 'true' }
    const res = await fetch(url, { headers, credentials: 'include' })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const blob = await res.blob()
    triggerBlobDownload(blob, res.headers.get('Content-Disposition'), filename)
  } catch {
    openFallback()
  }
}

async function errorDetailFromResponse(res: Response, fallback: string): Promise<string> {
  try {
    const j = await res.json()
    return typeof j.detail === 'string' ? j.detail : fallback
  } catch {
    const t = await res.text().catch(() => '')
    if (t) return t.slice(0, 500)
    return fallback
  }
}

async function fetchBlob(url: string): Promise<{ blob: Blob; contentDisposition: string | null }> {
  const res = await fetch(url, {
    credentials: 'include',
    headers: { 'ngrok-skip-browser-warning': 'true' } as HeadersInit,
  })
  if (!res.ok) throw new Error(await errorDetailFromResponse(res, `HTTP ${res.status}`))
  return { blob: await res.blob(), contentDisposition: res.headers.get('Content-Disposition') }
}

export const exportService = {
  async exportJob(jobId: string, format: 'csv' | 'json'): Promise<void> {
    const { blob, contentDisposition } = await fetchBlob(`${BASE_URL}/jobs/${jobId}/export?format=${format}`)
    triggerBlobDownload(blob, contentDisposition, `clips_export.${format}`)
  },
  async exportClips(format: 'csv' | 'json'): Promise<void> {
    const { blob, contentDisposition } = await fetchBlob(`${BASE_URL}/clips/export?format=${format}`)
    triggerBlobDownload(blob, contentDisposition, `clips_export.${format}`)
  },
}
