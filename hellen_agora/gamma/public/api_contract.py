"""Контракт API v1: версия и перечень маршрутов как данные."""

from __future__ import annotations

from typing import Final

from packaging.specifiers import InvalidSpecifier, SpecifierSet

#: Версия HTTP API (не версия продукта и не версия контракта модели).
API_VERSION: Final = "1"

#: Заголовок, которым клиент объявляет свою версию API.
API_HEADER: Final = "X-Agora-Api"

#: Открытые маршруты вне `/api/v1`.
OPEN_PATHS: Final[frozenset[str]] = frozenset({"/health"})

#: Маршруты v1: метод, шаблон пути, назначение.
ENDPOINTS: Final[tuple[tuple[str, str, str], ...]] = (
    ("GET", "/api/v1", "версия API, маршруты и провайдеры"),
    ("GET", "/api/v1/schema", "схема модели провайдера"),
    ("GET", "/api/v1/providers", "принятые и отклонённые плагины"),
    ("GET", "/api/v1/entities", "список объектов: kind/text/limit/offset"),
    ("GET", "/api/v1/entities/{id}", "карточка объекта и ETag"),
)


def accepts_api(declared: str) -> bool:
    """Совместим ли объявленный клиентом диапазон с этой версией API."""
    text = declared.strip()
    if not text:
        return False
    if text.isdigit():
        return text == API_VERSION
    try:
        return SpecifierSet(text).contains(API_VERSION)
    except InvalidSpecifier:
        return False


__all__ = ["API_HEADER", "API_VERSION", "ENDPOINTS", "OPEN_PATHS", "accepts_api"]
