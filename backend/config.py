import os
from pathlib import Path
from dotenv import load_dotenv

root_env_path = Path(__file__).resolve().parent.parent / ".env"
local_env_path = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=root_env_path)
if local_env_path.exists():
    load_dotenv(dotenv_path=local_env_path, override=True)

class Settings:
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://postgres:postgrespassword@localhost:5400/aivoa_complaints"
    )
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest")
    GROQ_MODEL_PRIMARY: str = os.getenv("GROQ_MODEL_PRIMARY", "qwen/qwen3.8-27b")
    GROQ_MODEL_CONTEXT: str = os.getenv("GROQ_MODEL_CONTEXT", "qwen/qwen3.8-27b")

settings = Settings()
