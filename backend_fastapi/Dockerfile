FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HUGGINGFACE_HUB_CACHE=/tmp/huggingface_cache

WORKDIR /app

# ffmpeg/fontconfig, Noto (SIL OFL) y DejaVu Sans para compatibilidad con emojis históricos.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl fontconfig fonts-noto-core fonts-noto-color-emoji fonts-dejavu-core \
    && ffmpeg -version \
    && ffprobe -version \
    && fc-cache -f \
    && fc-match -f '%{family}\n' 'Noto Sans' | grep -q '^Noto Sans' \
    && fc-match -f '%{family}\n' 'Noto Color Emoji' | grep -q 'Noto Color Emoji' \
    && fc-match -f '%{family}\n' 'DejaVu Sans' | grep -q '^DejaVu Sans' \
    && printf '%s\n' \
        '[Script Info]' 'ScriptType: v4.00+' 'PlayResX: 320' 'PlayResY: 568' \
        '[V4+ Styles]' \
        'Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding' \
        'Style: Default,Noto Sans,24,&H00FFFFFF,&H00000000,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,2,1,2,10,10,30,1' \
        '[Events]' 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text' \
        'Dialogue: 0,0:00:00.00,0:00:00.90,Default,,0,0,0,,FONT TEST' > /tmp/font-smoke.ass \
    && ffmpeg -hide_banner -loglevel error -f lavfi -i color=c=black:s=320x568:d=1 -vf 'subtitles=/tmp/font-smoke.ass' -frames:v 1 -f null - \
    && rm /tmp/font-smoke.ass \
    && rm -rf /var/lib/apt/lists/*

# Verificar que ffmpeg tenga libx264 (necesario para editor.py y ffmpeg_service.py)
RUN ffmpeg -encoders 2>/dev/null | grep libx264 || (echo "ERROR: libx264 no disponible" && exit 1)

COPY backend_fastapi/requirements.txt ./
RUN pip install -r requirements.txt

# El modelo Whisper se descarga en el primer arranque si no está cacheado

COPY backend_fastapi/app ./app
COPY backend ./backend

# Storage efímero stateless (Koyeb / Google Cloud Run): clips y uploads en /tmp.
# Sin disco persistente — los archivos finales viven en R2 (videos.clipsai.xyz).
RUN mkdir -p /tmp/clipsai/clips /tmp/clipsai/uploads \
    && chmod -R 777 /tmp/clipsai

EXPOSE 8000

# Usuario no-root
RUN useradd --create-home --shell /bin/bash appuser \
    && chown -R appuser:appuser /app
USER appuser

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
