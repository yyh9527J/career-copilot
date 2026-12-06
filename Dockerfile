FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 系统依赖：PDF/图片解析与中文字体
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-noto-cjk libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY career_copilot ./career_copilot
COPY web ./web
COPY eval ./eval
COPY assets ./assets
COPY pyproject.toml README.md ./

# 数据、上传模板、导出与会话产物都挂载到 /data
ENV SEARCH_WORKSPACE_ROOT=/data \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000

RUN mkdir -p /data/data /data/exports /data/uploads
VOLUME ["/data"]
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "web.main:app", "--host", "0.0.0.0", "--port", "8000"]
