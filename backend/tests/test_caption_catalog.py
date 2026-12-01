from __future__ import annotations

import pytest

from backend.core.caption_catalog import (
    CAPTION_STYLE_IDS,
    CAPTION_STYLE_LABELS,
    DEFAULT_CAPTION_STYLE,
    canonical_caption_style,
)
from backend.core.schemas import RenderConfig, TranscriptData, WordToken
from backend_fastapi.app.services.retrim_service import _persisted_render_updates
from backend.services.video_editor.captions import words_to_ass as video_editor_ass
from backend.track_b.rendering.captions import words_to_ass as track_b_ass
from backend_fastapi.app.services.ass_generator import ass_style_for, generate_ass_content


def _style_line(content: str) -> str:
    return next(line for line in content.splitlines() if line.startswith("Style: Default,"))


def test_catalog_is_shared_by_all_ass_renderers() -> None:
    transcript = TranscriptData(video_id="catalog-test", words=[WordToken(word="hola", start=0, end=1)])
    segments = [{"start": 0, "end": 1, "text": "hola"}]

    for style_id in CAPTION_STYLE_IDS:
        outputs = (
            track_b_ass(transcript, style_id),
            video_editor_ass(transcript, style_id),
            generate_ass_content(segments, style=ass_style_for(style_id)),
        )
        assert len({_style_line(content) for content in outputs}) == 1
        assert all("HOLA" in content for content in outputs)


def test_catalog_preserves_ids_and_normalizes_legacy_values() -> None:
    assert CAPTION_STYLE_IDS == ("karaoke_yellow", "neon_green", "minimal_white")
    assert set(CAPTION_STYLE_LABELS) == set(CAPTION_STYLE_IDS)
    assert RenderConfig().caption_style == DEFAULT_CAPTION_STYLE
    assert RenderConfig(caption_style="vertical").caption_style == DEFAULT_CAPTION_STYLE
    assert RenderConfig(caption_style="default").caption_style == DEFAULT_CAPTION_STYLE
    assert _persisted_render_updates({"caption_style": "vertical"})["caption_style"] == DEFAULT_CAPTION_STYLE
    assert _persisted_render_updates({}) == {}
    assert canonical_caption_style("unknown", fallback=None) is None
    assert canonical_caption_style("unknown") == DEFAULT_CAPTION_STYLE
    with pytest.raises(ValueError, match="caption_style"):
        RenderConfig(caption_style="inventado")
