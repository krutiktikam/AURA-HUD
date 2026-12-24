import ipaddress
import os
import sys
import urllib.parse
from pathlib import Path
from typing import List, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Ensure default cache paths are local and not pointing to missing drive letters
DEFAULT_CACHE_DIR = str(Path.home() / ".cache" / "huggingface")
if "HF_HOME" not in os.environ or os.environ["HF_HOME"].startswith("E:"):
    os.environ["HF_HOME"] = DEFAULT_CACHE_DIR


def get_default_clipboard_db_path() -> Path:
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg_data = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
    return base / "AURA HUD" / "clipboard.db"


_LOOPBACK_ERROR = "OLLAMA_BASE_URL must be a loopback address"


def validate_loopback_url(url: str) -> str:
    """Validate that a URL uses http/https on a loopback host with no credentials."""
    if not isinstance(url, str):
        raise ValueError(_LOOPBACK_ERROR)

    try:
        parsed = urllib.parse.urlsplit(url)
        _ = parsed.port
    except ValueError:
        raise ValueError(_LOOPBACK_ERROR) from None

    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(_LOOPBACK_ERROR)

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError(_LOOPBACK_ERROR)

    hostname = parsed.hostname
    if not hostname:
        raise ValueError(_LOOPBACK_ERROR)

    if hostname != "localhost":
        try:
            addr = ipaddress.ip_address(hostname)
        except ValueError:
            raise ValueError(_LOOPBACK_ERROR) from None
        if not addr.is_loopback:
            raise ValueError(_LOOPBACK_ERROR)

    return url


class Settings(BaseSettings):
    """Configuration settings for the AI Companion Device."""
    
    # General Settings
    APP_NAME: str = "Hardware AI Companion"
    COMPANION_NAME: str = "J.A.R.V.I.S."
    DEBUG: bool = True
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    LOG_LEVEL: str = "INFO"
    
    # Audio Settings
    AUDIO_INPUT_DEVICE_INDEX: int = 0
    AUDIO_OUTPUT_DEVICE_INDEX: int = 0
    SAMPLE_RATE: int = 16000
    CHANNELS: int = 1
    CHUNK_SIZE: int = 1024
    
    # Speech-to-Text (STT) Settings - 100% Offline with Faster-Whisper
    WHISPER_MODEL_SIZE: str = "tiny.en"
    WHISPER_DEVICE: str = "cpu"
    WHISPER_COMPUTE_TYPE: str = "int8"
    WHISPER_DOWNLOAD_ROOT: str = str(Path.home() / ".cache" / "huggingface" / "hub")
    
    # LLM Settings (Ollama - 100% Offline Local Model)
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "llama3.2:1b"
    # Timeout and retry values are starting defaults, not tuned
    # Windows reports a refused connection to a closed loopback port after about 2 seconds,
    # so a 2.0 second connect timeout turned refusals into 504s; the URL is validated as loopback,
    # so a longer connect timeout has no cost.
    OLLAMA_CONNECT_TIMEOUT: float = 5.0
    OLLAMA_READ_TIMEOUT: float = 60.0
    OLLAMA_HEALTH_TIMEOUT: float = 2.0
    OLLAMA_MAX_RETRIES: int = 2
    OLLAMA_RETRY_BACKOFF: float = 0.25
    
    # Text-to-Speech (TTS) Settings
    TTS_ENGINE: str = "system"  # 'system', 'pyttsx3', or 'mock'
    TTS_RATE: int = 175
    
    # Clipboard Settings
    CLIPBOARD_DB_PATH: Optional[str] = None
    # privacy by default: capture is opt-in; an explicit saved setting always wins
    CLIPBOARD_PAUSED_DEFAULT: bool = True
    # Clipboard privacy limits are starting defaults, not tuned
    CLIPBOARD_MAX_CHARS: int = 10000
    CLIPBOARD_RETENTION_DAYS: int = 30

    # API & WebSocket Settings
    CORS_ORIGINS: List[str] = [
        "http://tauri.localhost",
        "https://tauri.localhost",
        "http://localhost:3000",
    ]

    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    @field_validator("OLLAMA_BASE_URL")
    @classmethod
    def _validate_ollama_base_url(cls, value: str) -> str:
        return validate_loopback_url(value)

settings = Settings()
