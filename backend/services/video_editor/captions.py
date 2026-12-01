from __future__ import annotations

from pathlib import Path

from backend.core.caption_catalog import (
    CAPTION_STYLE_IDS,
    DEFAULT_CAPTION_STYLE,
    ass_style_row,
    get_caption_style,
)
from backend.core.schemas import TranscriptData

STYLE_MAP = {style_id: ass_style_row(style_id) for style_id in CAPTION_STYLE_IDS}


def words_to_ass(transcript: TranscriptData, style: str = DEFAULT_CAPTION_STYLE) -> str:
    style_id = style if style in STYLE_MAP else DEFAULT_CAPTION_STYLE
    template = get_caption_style(style_id)
    s = STYLE_MAP[style_id]
    header = (
        "[Script Info]\n"
        f"Title: {transcript.video_id}\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\nPlayResY: 1920\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
        f"Style: Default,{s}\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    def _fmt(t: float) -> str:
        h = int(t // 3600); m = int((t % 3600) // 60); s_ = t % 60
        return f"{h}:{m:02d}:{s_:05.2f}"
    lines = []
    for w in transcript.words:
        text = w.word.upper() if template.uppercase else w.word
        lines.append(f"Dialogue: 0,{_fmt(w.start)},{_fmt(w.end)},Default,,0,0,0,,{text}")
    return header + "\n".join(lines)


def write_ass(transcript: TranscriptData, out_path: str, style: str = DEFAULT_CAPTION_STYLE) -> str:
    Path(out_path).write_text(words_to_ass(transcript, style), encoding="utf-8")
    return out_path
