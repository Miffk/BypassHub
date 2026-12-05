"""Язык интерфейса для того, что рисует сама программа, а не окно: меню трея и его подсказка.

Перевод берётся из того же словаря, что и у окна (webui/en.js), — фраза целиком. Окно переводит себя само
(webui/i18n.js), а меню трея собирается при запуске, поэтому новый язык виден в нём после перезапуска.
"""
from __future__ import annotations

import json
from typing import Dict, Optional

LANGS = ("ru", "en")
_lang = "ru"
_dict: Optional[Dict[str, str]] = None


def _load() -> Dict[str, str]:
    global _dict
    if _dict is None:
        try:
            from .paths import resource_path
            text = resource_path("bypasshub/webui/en.js").read_text(encoding="utf-8")
            _dict = json.loads(text[text.index("{"):text.rindex("}") + 1])
        except (OSError, ValueError):
            _dict = {}
    return _dict


def set_lang(lang: str) -> None:
    global _lang
    _lang = lang if lang in LANGS else "ru"


def lang() -> str:
    return _lang


def tr(text: str) -> str:
    if _lang == "ru":
        return text
    return _load().get(text.strip(), text)
