"""
FILE: app/llm.py

Orquestador de llamadas al LLM (OpenAI).
Se ejecuta SOLO para los top 3 resultados cuando LLM_ENABLED=True.

Manejo de errores:
  - Si el LLM falla (timeout, JSON inválido, error de API),
    el resultado se devuelve sin highlights/downsides (degradación elegante).
  - No lanza excepción hacia el endpoint; registra el error en logs.

Flujo por restaurante:
  1. Construir mensajes (system + user) con prompts.py
  2. Llamar a OpenAI con response_format=json_object
  3. Parsear y validar el JSON con Pydantic
  4. Escribir highlights, downsides y why en el RestaurantResult
"""

from __future__ import annotations

import json
import logging
from typing import List, Optional

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.prompts import SYSTEM_PROMPT, build_user_prompt
from app.schemas import RestaurantResult
from app.settings import settings

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────
# Esquema de salida del LLM (validación interna)
# ──────────────────────────────────────────────────────────

class LLMOutput(BaseModel):
    """
    Esquema esperado en la respuesta JSON del LLM.
    Coincide exactamente con lo definido en prompts.py.
    """
    highlights: List[str] = Field(default_factory=list, max_length=3)
    downsides: List[str] = Field(default_factory=list, max_length=2)
    why: str = Field(default="")

    def truncate(self) -> "LLMOutput":
        """Asegura que los límites de longitud se respetan."""
        return LLMOutput(
            highlights=self.highlights[:3],
            downsides=self.downsides[:2],
            why=self.why,
        )


# ──────────────────────────────────────────────────────────
# Llamada a la API de OpenAI
# ──────────────────────────────────────────────────────────

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"


async def _call_openai(system_msg: str, user_msg: str) -> Optional[LLMOutput]:
    """
    Realiza una llamada a la API de OpenAI y devuelve el JSON parseado.

    Returns:
        LLMOutput si la llamada fue exitosa y el JSON es válido.
        None en caso de error (se loguea, no se propaga).
    """
    if not settings.OPENAI_API_KEY:
        logger.warning("LLM_ENABLED=True pero OPENAI_API_KEY está vacío.")
        return None

    payload = {
        "model": settings.OPENAI_MODEL,
        "response_format": {"type": "json_object"},
        "temperature": 0.3,
        "max_tokens": 400,
        "messages": [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
    }

    headers = {
        "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=settings.HTTP_TIMEOUT_SECONDS) as client:
            response = await client.post(OPENAI_CHAT_URL, json=payload, headers=headers)
    except httpx.TimeoutException:
        logger.error("Timeout al llamar a OpenAI para enriquecer resultados.")
        return None
    except httpx.RequestError as exc:
        logger.error("Error de red llamando a OpenAI: %s", exc)
        return None

    if response.status_code == 429:
        logger.warning("Rate limit de OpenAI superado.")
        return None

    if response.status_code != 200:
        logger.error("OpenAI devolvió %d: %s", response.status_code, response.text[:200])
        return None

    # Extraer texto de la respuesta
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError) as exc:
        logger.error("Respuesta de OpenAI inesperada: %s", exc)
        return None

    # Parsear y validar JSON
    try:
        raw_dict = json.loads(content)
        llm_output = LLMOutput(**raw_dict).truncate()
    except (json.JSONDecodeError, ValidationError) as exc:
        logger.error("JSON inválido del LLM: %s | contenido: %s", exc, content[:200])
        return None

    return llm_output


# ──────────────────────────────────────────────────────────
# Función pública
# ──────────────────────────────────────────────────────────

async def enrich_top3_with_llm(results: List[RestaurantResult]) -> List[RestaurantResult]:
    """
    Enriquece los primeros 3 elementos de la lista con highlights, downsides y why
    generados por el LLM.

    - Solo se ejecuta si settings.LLM_ENABLED es True.
    - Los errores se manejan de forma silenciosa (degradación elegante).
    - El resto de la lista (posiciones 4-10) no se modifica.

    Args:
        results: Lista de RestaurantResult ya ordenada por score.

    Returns:
        La misma lista con los top 3 enriquecidos (si es posible).
    """
    if not settings.LLM_ENABLED:
        logger.debug("LLM desactivado (LLM_ENABLED=False) — se omite enriquecimiento.")
        return results

    for item in results[:3]:
        # Recuperar reseñas almacenadas en el dict interno por formatter.py
        raw_reviews: List[str] = item.__dict__.get("_raw_reviews", [])

        user_msg = build_user_prompt(
            name=item.name,
            rating=item.rating,
            reviews_count=item.reviews_count,
            categories=item.categories,
            address=item.address,
            reviews=raw_reviews,
        )

        logger.info("Llamando al LLM para enriquecer: %s", item.name)
        llm_output = await _call_openai(SYSTEM_PROMPT, user_msg)

        if llm_output:
            item.highlights = llm_output.highlights or None
            item.downsides = llm_output.downsides or None
            # Sobrescribir why SOLO si el LLM devuelve texto
            if llm_output.why.strip():
                item.why = llm_output.why
        else:
            logger.warning("No se pudo enriquecer '%s' con LLM.", item.name)

    return results
