"""Very small translation helper with sample phrases."""

from typing import Dict

_TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "en": {
        "greet": "Hello, {user}!",
        "lang_set": "Language set to English.",
        "unknown_command": "I didn't understand that.",
    },
    "es": {
        "greet": "¡Hola, {user}!",
        "lang_set": "Idioma configurado a español.",
        "unknown_command": "No entendí eso.",
    },
}


def translate(lang: str, key: str, **kwargs: str) -> str:
    phrases = _TRANSLATIONS.get(lang) or _TRANSLATIONS["en"]
    template = phrases.get(key) or _TRANSLATIONS["en"].get(key, key)
    return template.format(**kwargs)
