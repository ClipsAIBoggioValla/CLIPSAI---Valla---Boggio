from __future__ import annotations

import pytest

from backend.core.caption_catalog import (
    CAPTION_ANIMATION_IDS,
    CAPTION_ANIMATION_LABELS,
    CAPTION_STYLE_IDS,
    DEFAULT_CAPTION_ANIMATION,
    CAPTION_STYLE_LABELS,
    DEFAULT_CAPTION_STYLE,
    canonical_caption_style,
)
from backend.core.schemas import RenderConfig, TranscriptData, WordToken
from backend_fastapi.app.services.retrim_service import _persisted_render_updates
from backend.services.video_editor.captions import words_to_ass as video_editor_ass
from backend.track_b.rendering.captions import words_to_ass as track_b_ass
from backend_fastapi.app.services.ass_generator import ass_style_for, generate_ass_content
from backend_fastapi.app.services.runpod_service import _normalize_transcription_segments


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


def test_animation_catalog_validates_config_and_persisted_value() -> None:
    assert CAPTION_ANIMATION_IDS == ("none", "word_pop", "karaoke")
    assert set(CAPTION_ANIMATION_LABELS) == set(CAPTION_ANIMATION_IDS)
    assert RenderConfig().caption_animation == DEFAULT_CAPTION_ANIMATION
    assert RenderConfig(caption_animation="word_pop").caption_animation == "word_pop"
    assert _persisted_render_updates({"caption_animation": "karaoke"})["caption_animation"] == "karaoke"
    assert "caption_animation" not in _persisted_render_updates({"caption_animation": "unknown"})
    with pytest.raises(ValueError, match="caption_animation"):
        RenderConfig(caption_animation="inventado")


def test_ass_animation_uses_word_times_and_falls_back_to_segment() -> None:
    timed = generate_ass_content(
        [{
            "start": 1.0,
            "end": 3.0,
            "text": "hola mundo",
            "words": [
                {"start": 1.2, "end": 1.7, "text": "hola"},
                {"start": 2.1, "end": 2.6, "text": "mundo"},
            ],
        }],
        animation="word_pop",
    )
    dialogues = [line for line in timed.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogues) == 2
    assert ",0:00:01.20,0:00:01.70," in dialogues[0]
    assert "\\fscx75" in dialogues[1]

    fallback = generate_ass_content(
        [{"start": 1.0, "end": 3.0, "text": "hola mundo"}], animation="karaoke"
    )
    fallback_dialogues = [line for line in fallback.splitlines() if line.startswith("Dialogue:")]
    assert len(fallback_dialogues) == 2
    assert ",0:00:01.00,0:00:02.00," in fallback_dialogues[0]
    assert "{\\kf100}HOLA" in fallback_dialogues[0]


def test_word_renderers_add_animation_only_when_selected() -> None:
    transcript = TranscriptData(
        video_id="animation-test",
        words=[WordToken(word="hola", start=0, end=0.4)],
    )
    for render in (track_b_ass, video_editor_ass):
        plain = render(transcript)
        animated = render(transcript, animation="word_pop")
        assert "\\fscx75" not in plain
        assert "\\fscx75" in animated


def test_runpod_normalization_preserves_valid_word_timestamps() -> None:
    segments = _normalize_transcription_segments([
        {
            "start": 1,
            "end": 3,
            "text": "hola mundo",
            "words": [
                {"start": 1.2, "end": 1.7, "text": "hola"},
                {"start": 2.1, "end": 2.6, "text": "mundo"},
                {"start": 3.1, "end": 3.3, "text": "fuera"},
            ],
        },
    ])
    assert segments[0]["words"] == [
        {"start": 1.2, "end": 1.7, "text": "hola"},
        {"start": 2.1, "end": 2.6, "text": "mundo"},
    ]
