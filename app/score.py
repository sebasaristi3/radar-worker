"""Score v1: qué tan buena oportunidad es un negocio para quien vende servicios digitales.

Suma los puntos que apliquen y limita el total a 100. Son las ponderaciones del plan;
se calibran con los primeros usuarios de la beta. Si cambias una regla, sube SCORE_VERSION.
"""

from __future__ import annotations

SCORE_VERSION = 1


def calcular(
    *,
    website_kind: str,
    tiene_whatsapp: bool,
    rating: float | None,
    review_count: int | None,
    is_mobile: bool | None,
    emails: list[str],
    emails_conocidos: bool,
) -> tuple[int, list[str]]:
    """Devuelve (puntaje de 0 a 100, lista de razones en español).

    `emails_conocidos` es False cuando la búsqueda no pidió correos y el negocio no tenía
    ninguno guardado: ahí no sabemos si tiene correo, así que no se premia su ausencia.
    """
    puntos = 0
    razones: list[str] = []

    if website_kind == "none":
        puntos += 35
        razones.append("Sin sitio web (+35)")
    elif website_kind == "social":
        puntos += 30
        razones.append("Su sitio es solo una red social o link-in-bio (+30)")

    if not tiene_whatsapp:
        puntos += 15
        razones.append("Sin enlace a WhatsApp conocido (+15)")

    if rating is not None and 0 < rating < 4.0:
        puntos += 10
        razones.append("Calificación menor a 4,0 (+10)")

    if (review_count or 0) < 20:
        puntos += 10
        razones.append("Menos de 20 reseñas (+10)")

    if is_mobile:
        puntos += 10
        razones.append("Teléfono móvil (+10)")

    if emails_conocidos and not emails:
        puntos += 5
        razones.append("Sin email público (+5)")

    return min(100, puntos), razones
