"""Бабочки в левом меню нового окна: анимации APNG из assets (butterflies*.png).

Окно само проигрывает их (браузерный движок умеет APNG), а отсюда — только список файлов
и длительность каждой анимации, чтобы вовремя её спрятать и показать следующую."""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Dict, List, Optional

from ..log import log
from ..paths import resource_path

PATTERN = "butterflies*.png"
NAMES = {"butterflies": "Бабочка", "butterflies-2": "Крылья", "butterflies-3": "Звёздный рой"}
OFF, ALL = "off", "all"
OFF_LABEL, ALL_LABEL = "Выключены", "По очереди"
_cache: Optional[List[Dict[str, object]]] = None


def duration_ms(data: bytes) -> int:
    """Длительность одного проигрывания APNG (сумма задержек кадров); 0 — не анимация или файл битый."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return 0
    i, total, frames, animated = 8, 0.0, 0, False
    while i + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[i:i + 8])
        body = data[i + 8:i + 8 + n]
        if len(body) < n:
            return 0  # файл обрезан
        if kind == b"acTL":
            animated = True
        elif kind == b"fcTL" and n >= 26:
            num, den = struct.unpack(">HH", body[20:24])
            total += num / (den or 100)
            frames += 1
        elif kind == b"IEND":
            break
        i += 12 + n
    else:
        return 0  # нет конца файла — не докачался
    return int(total * 1000) if animated and frames > 1 else 0


def animations() -> List[Dict[str, object]]:
    """[{src: путь для страницы, ms: длительность}] — только целые анимации."""
    global _cache
    if _cache is not None:
        return _cache
    out: List[Dict[str, object]] = []
    folder = Path(resource_path("assets"))
    for path in sorted(folder.glob(PATTERN), key=lambda p: (len(p.name), p.name)):  # прежние бабочки — первыми
        try:
            ms = duration_ms(path.read_bytes())
        except OSError as exc:
            log.debug("бабочки: %s: %r", path.name, exc)
            continue
        if ms > 0:
            # страница лежит в bypasshub/webui — ассеты на два уровня выше (как шрифты)
            out.append({"id": path.stem, "name": NAMES.get(path.stem, path.stem), "src": "../../assets/" + path.name,
                        "ms": min(ms, 15000)})
        else:
            log.debug("бабочки: %s — не анимация или файл повреждён", path.name)
    _cache = out
    return out


def choice_labels() -> list:
    """Варианты для переключателя в настройках: «Выключены», названия анимаций, «По очереди»."""
    names = [str(a["name"]) for a in animations()]
    return [OFF_LABEL] + names + ([ALL_LABEL] if len(names) > 1 else [])


def label_to_value(label: str) -> str:
    if label == ALL_LABEL:
        return ALL
    for a in animations():
        if a["name"] == label:
            return str(a["id"])
    return OFF


def value_to_label(value: str) -> str:
    if value == ALL:
        return ALL_LABEL
    for a in animations():
        if a["id"] == value:
            return str(a["name"])
    return OFF_LABEL
