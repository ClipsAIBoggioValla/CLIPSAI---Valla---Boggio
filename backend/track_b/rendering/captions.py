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
    header = (
        f"[Script Info]\nTitle: {transcript.video_id}\nScriptType: v4.00+\n"
        "PlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,"
        "Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,"
        "Alignment,MarginL,MarginR,MarginV,Encoding\n"
        f"Style: Default,{STYLE_MAP[style_id]}\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    for w in transcript.words:
        s = f"{int(w.start//3600):02}:{int((w.start%3600)//60):02}:{w.start%60:05.2f}"
        e = f"{int(w.end//3600):02}:{int((w.end%3600)//60):02}:{w.end%60:05.2f}"
        text = w.word.upper() if template.uppercase else w.word
        lines.append(f"Dialogue: 0,{s},{e},Default,,0,0,0,,{text}")
    return header + "\n".join(lines)


def write_ass(transcript: TranscriptData, out_path: str, style: str = DEFAULT_CAPTION_STYLE) -> str:
    Path(out_path).write_text(words_to_ass(transcript, style), encoding="utf-8")
    return out_path
