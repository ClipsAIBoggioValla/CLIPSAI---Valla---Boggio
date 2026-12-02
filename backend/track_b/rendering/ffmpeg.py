from __future__ import annotations

from pathlib import Path

from backend.services.video_editor.renderer import render_clip
from backend.core.interfaces import IRenderer
from backend.core.schemas import RenderConfig, TranscriptData, ViralClipCandidate


class FFmpegRenderer(IRenderer):
    """Stub Track B — Kinetic Captions + Auto-Crop 9:16 + Brand Kit + loudnorm."""

    async def render(
        self,
        video_path: str,
        candidate: ViralClipCandidate,
        transcript: TranscriptData,
        config: RenderConfig,
        output_path: str,
    ) -> str:
        return await render_clip(
            video_path,
            candidate,
            config,
            transcript,
            output_dir=str(Path(output_path).parent),
            output_path=output_path,
        )
