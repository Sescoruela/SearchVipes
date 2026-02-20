"""
FILE: app/prompts.py

Define el prompt del LLM y el esquema JSON de salida esperado.

────────────────────────────────────────────────────────────────────────────────
PROMPT DEL LLM
────────────────────────────────────────────────────────────────────────────────

Objetivo:
  Generar una explicación honesta y concisa de un restaurante a partir
  de datos reales (sin inventar).

Modelo recomendado: gpt-4o-mini (coste mínimo, suficiente para esta tarea)

ESQUEMA DE SALIDA JSON:
{
  "highlights": ["<frase corta 1>", "<frase corta 2>", "<frase corta 3>"],
  "downsides":  ["<frase corta 1>", "<frase corta 2>"],
  "why":        "<1-2 frases que resumen por qué merece la pena visitar>"
}

Reglas de generación:
  - highlights: máximo 3 puntos positivos, basados SOLO en la evidencia.
  - downsides: máximo 2 puntos negativos, basados SOLO en la evidencia.
  - why: 1-2 frases de resumen, sin inventar datos.
  - Si no hay suficiente evidencia para un campo, usar:
      "No hay suficiente información disponible."
  - No mencionar precios exactos que no estén en los datos.
  - Responder SIEMPRE en español.
  - Devolver SOLO el JSON, sin texto adicional ni bloques de código.
────────────────────────────────────────────────────────────────────────────────
"""

from __future__ import annotations

from typing import List, Optional


# ──────────────────────────────────────────────────────────
# System prompt (instrucciones al LLM)
# ──────────────────────────────────────────────────────────

SYSTEM_PROMPT = """
Eres un asistente experto en restaurantes. Tu función es analizar datos reales
de un restaurante y generar una evaluación honesta y concisa.

Reglas estrictas:
1. Usa ÚNICAMENTE la información proporcionada. No inventes datos.
2. Si no hay suficiente evidencia para un punto, escribe exactamente:
   "No hay suficiente información disponible."
3. Responde SIEMPRE en español.
4. Devuelve SOLO un objeto JSON válido, sin bloques de código ni texto extra.
5. El JSON debe seguir exactamente este esquema:
   {
     "highlights": ["string", "string", "string"],  // máx 3 elementos
     "downsides":  ["string", "string"],             // máx 2 elementos
     "why":        "string"                          // 1-2 frases
   }
""".strip()


# ──────────────────────────────────────────────────────────
# Función de construcción del prompt de usuario
# ──────────────────────────────────────────────────────────

def build_user_prompt(
    name: str,
    rating: Optional[float],
    reviews_count: Optional[int],
    categories: List[str],
    address: Optional[str],
    reviews: List[str],
) -> str:
    """
    Construye el mensaje de usuario con la evidencia del restaurante.

    Args:
        name:          Nombre del restaurante.
        rating:        Puntuación media (0-5).
        reviews_count: Número total de reseñas.
        categories:    Lista de tipos/categorías.
        address:       Dirección formateada.
        reviews:       Hasta 10 reseñas textuales de usuarios.

    Returns:
        String listo para enviarse como mensaje "user" al LLM.
    """
    lines: List[str] = [
        f"Restaurante: {name}",
        f"Dirección: {address or 'No disponible'}",
        f"Puntuación: {rating if rating is not None else 'No disponible'} / 5",
        f"Número de reseñas: {reviews_count if reviews_count is not None else 'No disponible'}",
        f"Categorías: {', '.join(categories) if categories else 'No disponible'}",
    ]

    if reviews:
        lines.append("")
        lines.append(f"Reseñas de usuarios ({len(reviews)} disponibles):")
        for i, review_text in enumerate(reviews[:10], start=1):
            # Truncamos cada reseña a 300 chars para no exceder tokens
            truncated = review_text[:300] + ("…" if len(review_text) > 300 else "")
            lines.append(f"  {i}. {truncated}")
    else:
        lines.append("Reseñas de usuarios: No disponibles")

    lines.append("")
    lines.append(
        "Basándote SOLO en la información anterior, genera el JSON de evaluación."
    )

    return "\n".join(lines)
