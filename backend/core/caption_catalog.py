"""Catálogo canónico de plantillas ASS y compatibilidad de IDs históricos."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CaptionStyleTemplate:
    id: str
    label: str
    font_name: str
    font_size: int
    primary_colour: str
    secondary_colour: str
    outline_colour: str
    back_colour: str
    bold: int
    italic: int
    underline: int
    strike_out: int
    scale_x: int
    scale_y: int
    spacing: int
    angle: int
    border_style: int
    outline: int
    shadow: int
    alignment: int
    margin_l: int
    margin_r: int
    margin_v: int
    encoding: int
    uppercase: bool = True


DEFAULT_CAPTION_STYLE = "karaoke_yellow"
CAPTION_STYLE_CATALOG = (
    CaptionStyleTemplate(
        id="karaoke_yellow", label="Karaoke amarillo", font_name="Noto Sans", font_size=70,
        primary_colour="&H00F1F105", secondary_colour="&H00000000", outline_colour="&H00000000",
        back_colour="&H80000000", bold=1, italic=0, underline=0, strike_out=0, scale_x=100,
        scale_y=100, spacing=0, angle=0, border_style=1, outline=4, shadow=2,
        alignment=2, margin_l=40, margin_r=40, margin_v=280, encoding=1,
    ),
    CaptionStyleTemplate(
        id="neon_green", label="Neón verde", font_name="Noto Sans", font_size=70,
        primary_colour="&H0000FF00", secondary_colour="&H00000000", outline_colour="&H00000000",
        back_colour="&H80000000", bold=1, italic=0, underline=0, strike_out=0, scale_x=100,
        scale_y=100, spacing=0, angle=0, border_style=1, outline=4, shadow=2,
        alignment=2, margin_l=40, margin_r=40, margin_v=280, encoding=1,
    ),
    CaptionStyleTemplate(
        id="minimal_white", label="Minimal blanco", font_name="Noto Sans", font_size=58,
        primary_colour="&H00FFFFFF", secondary_colour="&H00000000", outline_colour="&H00000000",
        back_colour="&H80000000", bold=0, italic=0, underline=0, strike_out=0, scale_x=100,
        scale_y=100, spacing=0, angle=0, border_style=1, outline=2, shadow=0,
        alignment=2, margin_l=48, margin_r=48, margin_v=240, encoding=1,
    ),
)
CAPTION_STYLE_BY_ID = {template.id: template for template in CAPTION_STYLE_CATALOG}
CAPTION_STYLE_IDS = tuple(CAPTION_STYLE_BY_ID)
CAPTION_STYLE_LABELS = {template.id: template.label for template in CAPTION_STYLE_CATALOG}
CAPTION_STYLE_ALIASES = {
    **{style_id: style_id for style_id in CAPTION_STYLE_IDS},
    "default": DEFAULT_CAPTION_STYLE,
    "vertical": DEFAULT_CAPTION_STYLE,
}

DEFAULT_CAPTION_ANIMATION = "none"
CAPTION_ANIMATION_CATALOG = (
    ("none", "Sin animación"),
    ("word_pop", "Pop por palabra"),
    ("karaoke", "Karaoke por palabra"),
)
CAPTION_ANIMATION_IDS = tuple(animation_id for animation_id, _ in CAPTION_ANIMATION_CATALOG)
CAPTION_ANIMATION_LABELS = dict(CAPTION_ANIMATION_CATALOG)


def canonical_caption_animation(
    animation: str | None, fallback: str | None = DEFAULT_CAPTION_ANIMATION
) -> str | None:
    """Resuelve animaciones conocidas; los payloads antiguos conservan el modo plano."""
    if not animation:
        return fallback
    return animation if animation in CAPTION_ANIMATION_IDS else fallback


def canonical_caption_style(style: str | None, fallback: str | None = DEFAULT_CAPTION_STYLE) -> str | None:
    """Resuelve IDs actuales y alias antiguos, o entrega el fallback solicitado."""
    if not style:
        return fallback
    return CAPTION_STYLE_ALIASES.get(style, fallback)


def get_caption_style(style: str | None) -> CaptionStyleTemplate:
    style_id = canonical_caption_style(style) or DEFAULT_CAPTION_STYLE
    return CAPTION_STYLE_BY_ID[style_id]


def ass_style_row(style: str | None) -> str:
    """Serializa todos los atributos compartidos a una fila ASS V4+."""
    template = get_caption_style(style)
    values = (
        template.font_name, template.font_size, template.primary_colour, template.secondary_colour,
        template.outline_colour, template.back_colour, template.bold, template.italic,
        template.underline, template.strike_out, template.scale_x, template.scale_y,
        template.spacing, template.angle, template.border_style, template.outline,
        template.shadow, template.alignment, template.margin_l, template.margin_r,
        template.margin_v, template.encoding,
    )
    return ",".join(str(value) for value in values)


CAPTION_STYLE_BY_ASS_ROW = {
    ass_style_row(template.id): template for template in CAPTION_STYLE_CATALOG
}


def get_caption_style_for_ass_row(style_row: str) -> CaptionStyleTemplate:
    """Recupera los metadatos de un estilo serializado para renderizar su texto."""
    return CAPTION_STYLE_BY_ASS_ROW.get(style_row, CAPTION_STYLE_BY_ID[DEFAULT_CAPTION_STYLE])
