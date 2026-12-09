FROM mfboggio/clipsai-worker:v3

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    HF_HUB_DOWNLOAD_TIMEOUT=60 \
    HF_HUB_ETAG_TIMEOUT=60 \
    HUGGINGFACE_HUB_CACHE=/tmp/huggingface_cache

WORKDIR /app

# Noto fonts are SIL OFL; DejaVu Sans remains for compatibility with emoji overrides.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fontconfig fonts-noto-core fonts-noto-color-emoji fonts-dejavu-core \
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

# Install the same application dependencies as FastAPI plus the RunPod SDK.
COPY backend/requirements.txt backend/requirements.txt
COPY backend_fastapi/requirements.txt backend_fastapi/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Cache the Whisper model in the image; inference uses the available CUDA GPU.
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('deepdml/faster-whisper-large-v3-turbo-ct2', device='cpu', compute_type='int8')" \
    && chmod -R a+rX /tmp/huggingface_cache

# CUDA 12 runtime para CTranslate2/faster-whisper en GPU: cuDNN 8 aporta
# libcudnn_ops_infer.so.8 y cuBLAS/cuda-runtime los sonames CUDA 12 (la base trae CUDA 11.8).
RUN pip install --no-cache-dir "nvidia-cudnn-cu12==8.*" "nvidia-cublas-cu12==12.*" \
    && ls /usr/local/lib/python3.10/dist-packages/nvidia/cudnn/lib/libcudnn_ops_infer.so.8

ENV LD_LIBRARY_PATH="/usr/local/lib/python3.10/dist-packages/nvidia/cudnn/lib:/usr/local/lib/python3.10/dist-packages/nvidia/cublas/lib:/usr/local/lib/python3.10/dist-packages/nvidia/cuda_runtime/lib:${LD_LIBRARY_PATH}"

# Copy only runtime code and the marker used to locate the repository root.
COPY backend/ backend/
COPY backend_fastapi/app/ backend_fastapi/app/
COPY SISTEMA.md docker-compose.yml ./

CMD ["python", "-u", "backend/handler.py"]
