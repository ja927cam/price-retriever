FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# System deps + Node.js for opencode + Chromium deps
# Only what the app and the CLI need; Playwright installs the browser libraries itself,
# version-matched to the distro (hardcoding them breaks when the base image moves to trixie).
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl gnupg ca-certificates git \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y nodejs \
    && npm install -g opencode-ai@latest \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium firefox \
    && playwright install chromium firefox

COPY app ./app

# Create non-root user (opencode needs home)
RUN useradd -m appuser && chown -R appuser:appuser /app
USER appuser

# Ensure opencode config dir exists
RUN mkdir -p /home/appuser/.config/opencode

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=5).read()" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
