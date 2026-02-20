"""
FILE: app/settings.py

Configuración centralizada de la aplicación mediante pydantic-settings.
Lee las variables desde el archivo .env en la raíz del proyecto.
"""

from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    # ──────────────────────────────────────────────
    # Proveedor de datos (Google Places API)
    # ──────────────────────────────────────────────
    GOOGLE_PLACES_API_KEY: str = Field(default="", description="API Key de Google Places")

    # Nombre del proveedor activo: "google" | "serpapi"  (desacoplado)
    PROVIDER: str = Field(default="google", description="Proveedor activo de búsqueda")

    # ──────────────────────────────────────────────
    # LLM (OpenAI)
    # ──────────────────────────────────────────────
    OPENAI_API_KEY: str = Field(default="", description="API Key de OpenAI (opcional)")
    OPENAI_MODEL: str = Field(default="gpt-4o-mini", description="Modelo OpenAI a usar")
    LLM_ENABLED: bool = Field(default=False, description="Activa las explicaciones LLM para top 3")

    # ──────────────────────────────────────────────
    # HTTP / Timeouts
    # ──────────────────────────────────────────────
    HTTP_TIMEOUT_SECONDS: float = Field(default=10.0, description="Timeout para llamadas HTTP externas")

    # ──────────────────────────────────────────────
    # Parámetros de búsqueda por defecto
    # ──────────────────────────────────────────────
    DEFAULT_RADIUS_M: int = Field(default=2500, description="Radio de búsqueda por defecto en metros")
    MAX_RESULTS: int = Field(default=10, description="Número máximo de resultados devueltos al front")

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


# Instancia singleton – se importa desde el resto de módulos
settings = Settings()
