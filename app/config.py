import os
import json
import threading
from pathlib import Path

SUPPORTED_STORES = {"amazon", "asda", "tesco", "sainsburys", "morrisons"}

DEFAULT_MODEL = os.getenv("OPENCODE_MODEL", "google/gemini-3.5-flash-lite")
OPENCODE_CONFIG_DIR = Path(os.getenv("OPENCODE_CONFIG_DIR", str(Path.home() / ".config" / "opencode")))
OPENCODE_TIMEOUT = int(os.getenv("OPENCODE_TIMEOUT", "120"))
BROWSER_TIMEOUT = int(os.getenv("BROWSER_TIMEOUT", "30000"))
MAX_CONCURRENCY = int(os.getenv("MAX_CONCURRENCY", "3"))
MAX_AGENT_ITERATIONS = int(os.getenv("MAX_AGENT_ITERATIONS", "15"))
# Tried in order when the active model reports a rate limit / quota error.
FALLBACK_MODELS = [m.strip() for m in os.getenv(
    "OPENCODE_FALLBACK_MODELS", "google/gemini-flash-lite-latest"
).split(",") if m.strip()]

# Thread-safe model storage
_model_lock = threading.Lock()
_current_model: str = DEFAULT_MODEL

def get_current_model() -> str:
    with _model_lock:
        return _current_model

def set_current_model(model: str) -> str:
    global _current_model
    with _model_lock:
        _current_model = model
        return _current_model

def parse_model(model_str: str):
    """Parse provider/model#variant into components"""
    variant = None
    if "#" in model_str:
        model_str, variant = model_str.split("#", 1)
    if "/" in model_str:
        provider, model = model_str.split("/", 1)
    else:
        provider = "unknown"
        model = model_str
    return provider, model, variant

def model_display_name(model_str: str) -> str:
    _, model, _ = parse_model(model_str)
    return model
