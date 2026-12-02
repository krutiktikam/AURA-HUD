import os
import sys
from pathlib import Path
from typing import List, Optional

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
    OLLAMA_CONNECT_TIMEOUT: float = 2.0
    OLLAMA_READ_TIMEOUT: float = 60.0
    OLLAMA_HEALTH_TIMEOUT: float = 2.0
    OLLAMA_MAX_RETRIES: int = 2
    OLLAMA_RETRY_BACKOFF: float = 0.25
    
    # Text-to-Speech (TTS) Settings
    TTS_ENGINE: str = "system"  # 'system', 'pyttsx3', or 'mock'
    TTS_RATE: int = 175
    
    # Clipboard Settings
    CLIPBOARD_DB_PATH: Optional[str] = None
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
        extra="ignore"
    )

settings = Settings()
