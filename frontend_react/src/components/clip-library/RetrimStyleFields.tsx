import type { CaptionAnimation, CaptionStyle, SfxMood, WatermarkAsset, WatermarkPosition } from '@/types/api'

interface RetrimStyleFieldsProps {
  captionStyles: CaptionStyle[]
  captionStyleLabels?: Partial<Record<CaptionStyle, string>>
  captionStyle: CaptionStyle
  captionAnimations: CaptionAnimation[]
  captionAnimationLabels?: Partial<Record<CaptionAnimation, string>>
  captionAnimation: CaptionAnimation
  watermarkAssets: WatermarkAsset[]
  watermarkAssetId: string
  watermarkPosition: WatermarkPosition
  watermarkScale: number
  watermarkOpacity: number
  enableHook: boolean
  sfxMood: SfxMood
  retrimCount: number
  retrimLimit: number
  disabled: boolean
  onChangeCaptionStyle: (value: CaptionStyle) => void
  onChangeCaptionAnimation: (value: CaptionAnimation) => void
  onChangeWatermarkAsset: (value: string) => void
  onChangeWatermarkPosition: (value: WatermarkPosition) => void
  onChangeWatermarkScale: (value: number) => void
  onChangeWatermarkOpacity: (value: number) => void
  onUploadWatermark: (file: File) => Promise<void>
  onChangeHook: (value: boolean) => void
  onChangeSfx: (value: SfxMood) => void
}

const SFX_LABELS: Record<SfxMood, string> = {
  transition: 'Transición',
  tension: 'Tensión',
  impact: 'Impacto',
  none: 'Sin sonido',
}

const ANIMATION_LABELS: Record<CaptionAnimation, string> = {
  none: 'Sin animación',
  word_pop: 'Pop por palabra',
  karaoke: 'Karaoke por palabra',
}

export default function RetrimStyleFields(props: RetrimStyleFieldsProps) {
  const {
    captionStyles, captionStyleLabels, captionStyle, captionAnimations, captionAnimationLabels, captionAnimation,
    watermarkAssets, watermarkAssetId, watermarkPosition, watermarkScale, watermarkOpacity,
    enableHook, sfxMood, retrimCount, retrimLimit, disabled,
    onChangeCaptionStyle, onChangeCaptionAnimation, onChangeWatermarkAsset, onChangeWatermarkPosition, onChangeWatermarkScale,
    onChangeWatermarkOpacity, onUploadWatermark, onChangeHook, onChangeSfx,
  } = props
  const styles = captionStyles
  return (
    <div className="space-y-3">
      <div>
        <label className="form-label-custom" htmlFor="retrim-caption-style">Plantilla de subtítulos</label>
        <select
          id="retrim-caption-style"
          value={captionStyle}
          disabled={disabled || styles.length === 0}
          onChange={(event) => onChangeCaptionStyle(event.target.value as CaptionStyle)}
          className="form-control-custom"
        >
          {styles.map((style) => <option key={style} value={style}>{captionStyleLabels?.[style] ?? style}</option>)}
        </select>
      </div>
      <div>
        <label className="form-label-custom" htmlFor="retrim-caption-animation">Animación de subtítulos</label>
        <select
          id="retrim-caption-animation"
          value={captionAnimation}
          disabled={disabled || captionAnimations.length === 0}
          onChange={(event) => onChangeCaptionAnimation(event.target.value as CaptionAnimation)}
          className="form-control-custom"
        >
          {captionAnimations.map((animation) => (
            <option key={animation} value={animation}>
              {captionAnimationLabels?.[animation] ?? ANIMATION_LABELS[animation]}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label className="form-label-custom" htmlFor="retrim-watermark">Marca de agua (opcional)</label>
        <input
          id="retrim-watermark-upload"
          type="file"
          accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
          disabled={disabled}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0]
            if (file) void onUploadWatermark(file)
            event.currentTarget.value = ''
          }}
          className="form-control-custom"
        />
        <p className="mt-1 text-[11px] text-[var(--text-secondary)]">PNG, JPEG o WebP; máximo 5 MB.</p>
        <select
          id="retrim-watermark"
          value={watermarkAssetId}
          disabled={disabled}
          onChange={(event) => onChangeWatermarkAsset(event.target.value)}
          className="form-control-custom mt-2"
        >
          <option value="">Sin marca de agua</option>
          {watermarkAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
        </select>
        <div className="mt-2 grid grid-cols-2 gap-2">
          <select
            aria-label="Posición de la marca de agua"
            value={watermarkPosition}
            disabled={disabled}
            onChange={(event) => onChangeWatermarkPosition(event.target.value as WatermarkPosition)}
            className="form-control-custom"
          >
            <option value="top_left">Arriba a la izquierda</option>
            <option value="top_right">Arriba a la derecha</option>
            <option value="bottom_left">Abajo a la izquierda</option>
            <option value="bottom_right">Abajo a la derecha</option>
          </select>
          <label className="text-[11px] text-[var(--text-secondary)]">
            Escala {Math.round(watermarkScale * 100)}%
            <input type="range" min="5" max="50" value={Math.round(watermarkScale * 100)} disabled={disabled}
              onChange={(event) => onChangeWatermarkScale(Number(event.target.value) / 100)} className="w-full" />
          </label>
          <label className="col-span-2 text-[11px] text-[var(--text-secondary)]">
            Opacidad {Math.round(watermarkOpacity * 100)}%
            <input type="range" min="0" max="100" value={Math.round(watermarkOpacity * 100)} disabled={disabled}
              onChange={(event) => onChangeWatermarkOpacity(Number(event.target.value) / 100)} className="w-full" />
          </label>
        </div>
      </div>
      <div className="flex items-center justify-between gap-3">
        <label className="flex items-center gap-2 text-xs font-bold text-[var(--text-primary)]">
          <input
            type="checkbox"
            checked={enableHook}
            disabled={disabled}
            onChange={(event) => onChangeHook(event.target.checked)}
            className="accent-[var(--brand-lime)]"
          />
          Mantener gancho inicial
        </label>
        <span className="text-[11px] text-[var(--text-secondary)]">Ediciones: {retrimCount}/{retrimLimit}</span>
      </div>
      <div>
        <label className="form-label-custom" htmlFor="retrim-sfx">Sonido del gancho</label>
        <select
          id="retrim-sfx"
          value={sfxMood}
          disabled={disabled || !enableHook}
          onChange={(event) => onChangeSfx(event.target.value as SfxMood)}
          className="form-control-custom"
        >
          {(Object.keys(SFX_LABELS) as SfxMood[]).map((mood) => (
            <option key={mood} value={mood}>{SFX_LABELS[mood]}</option>
          ))}
        </select>
      </div>
    </div>
  )
}
