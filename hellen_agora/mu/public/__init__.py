"""Публичный API модуля mu: версии продукта и контрактов."""

__version__ = "0.1.0"

#: Версия публичной поверхности шлюза.
CONTRACT_VERSION = 1

#: Версия контракта модели, с которым работает продукт.
CORE_CONTRACT = "9"
CORE_CONTRACT_RANGE = ">=9,<10"

__all__ = [
    "CONTRACT_VERSION",
    "CORE_CONTRACT",
    "CORE_CONTRACT_RANGE",
    "__version__",
]
