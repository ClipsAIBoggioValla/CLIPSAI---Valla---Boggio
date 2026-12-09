import { useEffect, useState } from 'react'
import { clipService } from '@/services/api'
import { ApiError } from '@/types/api'
import type {
  CaptionStyle,
  CaptionAnimation,
  ClipListItem,
  RetrimOptions,
  RetrimRequest,
  RetrimResponse,
  RetrimSubtitleCue,
  SfxMood,
  WatermarkAsset,
  WatermarkPosition,
} from '@/types/api'

export const RETRIM_MIN_DURATION = 5
export const RETRIM_MAX_DURATION = 90
const DEFAULT_STYLE: CaptionStyle = 'karaoke_yellow'

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value))
}

function clampCueToWindow(cue: RetrimSubtitleCue, start: number, end: number): RetrimSubtitleCue {
  const cueStart = Math.max(cue.start, start)
  const cueEnd = Math.min(cue.end, end)
  const words = cue.words?.filter((word) => word.end > cueStart && word.start < cueEnd).map((word) => ({
    ...word,
    start: Math.max(word.start, cueStart),
    end: Math.min(word.end, cueEnd),
  }))
  return { start: cueStart, end: cueEnd, text: cue.text, ...(words?.length ? { words } : {}) }
}

function cuesForWindow(cues: RetrimSubtitleCue[], start: number, end: number): RetrimSubtitleCue[] {
  return cues
    .map((cue) => clampCueToWindow(cue, start, end))
    .filter((cue) => cue.text.trim().length > 0 && cue.end - cue.start > 0.05)
}

function subtitlePayload(
  options: RetrimOptions | null,
  subtitlesText: string,
  start: number,
  end: number,
): Pick<RetrimRequest, 'subtitles_text' | 'subtitle_cues'> {
  const text = subtitlesText.trim()
  if (text !== (options?.subtitles_text ?? '').trim()) {
    return { subtitles_text: text || null, subtitle_cues: null }
  }
  const cues = cuesForWindow(options?.subtitles ?? [], start, end)
  return { subtitles_text: null, subtitle_cues: cues.length ? cues : null }
}

export default function useRetrimEditor(clip: ClipListItem) {
  const [options, setOptions] = useState<RetrimOptions | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [start, setStart] = useState(clip.start_time)
  const [end, setEnd] = useState(clip.end_time)
  const [subtitlesText, setSubtitlesText] = useState('')
  const [captionStyle, setCaptionStyle] = useState<CaptionStyle>(DEFAULT_STYLE)
  const [captionAnimation, setCaptionAnimation] = useState<CaptionAnimation>('none')
  const [watermarkAssets, setWatermarkAssets] = useState<WatermarkAsset[]>([])
  const [watermarkAssetId, setWatermarkAssetId] = useState('')
  const [watermarkPosition, setWatermarkPosition] = useState<WatermarkPosition>('bottom_right')
  const [watermarkScale, setWatermarkScale] = useState(0.204)
  const [watermarkOpacity, setWatermarkOpacity] = useState(0.6)
  const [uploadingWatermark, setUploadingWatermark] = useState(false)
  const [enableHook, setEnableHook] = useState(false)
  const [sfxMood, setSfxMood] = useState<SfxMood>('transition')

  useEffect(() => {
    let active = true
    setLoading(true)
    Promise.all([clipService.getRetrimOptions(clip.id), clipService.listWatermarks()])
      .then(([opts, assets]) => {
        if (!active) return
        setOptions(opts)
        setWatermarkAssets(assets)
        setStart(opts.start_time)
        setEnd(opts.end_time)
        setSubtitlesText(opts.subtitles_text)
        setCaptionStyle(opts.default_caption_style)
        setCaptionAnimation(opts.default_caption_animation)
        setWatermarkAssetId(opts.watermark_asset_id ?? '')
        setWatermarkPosition(opts.watermark_position)
        setWatermarkScale(opts.watermark_scale)
        setWatermarkOpacity(opts.watermark_opacity)
        setEnableHook(opts.has_hook)
        setSfxMood(opts.sfx_mood)
      })
      .catch(() => {
        if (active) setError('No pudimos cargar el editor del clip.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
  }, [clip.id])

  const maxTime = Math.max(end, options?.source_duration ?? end)

  function changeStart(value: number) {
    setStart(clamp(value, 0, end - RETRIM_MIN_DURATION))
  }

  function changeEnd(value: number) {
    setEnd(clamp(value, start + RETRIM_MIN_DURATION, maxTime))
  }

  async function uploadWatermark(file: File): Promise<void> {
    const validMime = ['image/png', 'image/jpeg', 'image/webp'].includes(file.type)
    const validExtension = /\.(png|jpe?g|webp)$/i.test(file.name)
    if (!validMime || !validExtension || file.size > 5 * 1024 * 1024) {
      setError('Elegí una imagen PNG, JPEG o WebP de hasta 5 MB.')
      return
    }
    setUploadingWatermark(true)
    setError(null)
    try {
      const asset = await clipService.uploadWatermark(file)
      setWatermarkAssets((current) => [...current.filter((item) => item.id !== asset.id), asset])
      setWatermarkAssetId(asset.id)
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'No pudimos subir la marca de agua.')
    } finally {
      setUploadingWatermark(false)
    }
  }

  async function submit(): Promise<RetrimResponse | null> {
    const duration = end - start
    if (duration < RETRIM_MIN_DURATION || duration > RETRIM_MAX_DURATION) {
      setError(`El clip debe durar entre ${RETRIM_MIN_DURATION} y ${RETRIM_MAX_DURATION} segundos.`)
      return null
    }
    if (options && options.retrim_count >= options.retrim_limit) {
      setError('Este clip alcanzó el límite de ediciones.')
      return null
    }
    setSaving(true)
    setError(null)
    try {
      const response = await clipService.retrimClip(clip.id, {
        start_time: start,
        end_time: end,
        ...subtitlePayload(options, subtitlesText, start, end),
        render_config: {
          caption_style: captionStyle,
          caption_animation: captionAnimation,
          watermark_asset_id: watermarkAssetId || null,
          watermark_position: watermarkPosition,
          watermark_scale: watermarkScale,
          watermark_opacity: watermarkOpacity,
          enable_hook_teaser: enableHook,
          sfx_mood: sfxMood,
        },
      })
      return response
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'No pudimos editar el clip.')
      return null
    } finally {
      setSaving(false)
    }
  }

  return {
    options,
    loading,
    saving,
    error,
    start,
    end,
    maxTime,
    subtitlesText,
    captionStyle,
    captionAnimation,
    watermarkAssets,
    watermarkAssetId,
    watermarkPosition,
    watermarkScale,
    watermarkOpacity,
    uploadingWatermark,
    enableHook,
    sfxMood,
    changeStart,
    changeEnd,
    setSubtitlesText,
    setCaptionStyle,
    setCaptionAnimation,
    setWatermarkAssetId,
    setWatermarkPosition,
    setWatermarkScale,
    setWatermarkOpacity,
    uploadWatermark,
    setEnableHook,
    setSfxMood,
    submit,
  }
}
