"""Настройки самого менеджера (settings.json).

Настройки zapret (Game Filter, IPSet, фейки, пользовательские списки) хранятся
в файлах папки zapret — так же, как их хранит service.bat, — а настройки
tg-ws-proxy в его собственном config.json. Здесь только то, что относится к
менеджеру: выбранная стратегия, режим запуска, обновления, автозапуск.
"""
from __future__ import annotations

import json
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict

from .hotkeys import DEFAULT_BINDINGS
from .log import log

DEFAULTS: Dict[str, Any] = {
    "zapret": {
        "enabled": False,          # состояние переключателя (восстанавливается при запуске)
        "strategy": "general.bat",
        "mode": "process",         # process — winws.exe запускается программой; service — служба Windows
        "installed_version": "",
        "pinned_version": "",      # выбранная вручную версия: не обновлять до новой («» — всегда последняя)
        "networks": {},            # сеть (имя Wi-Fi / подключения) → {"strategy": …, "youtube_ws": …}
        "learn_apps": False,       # экспериментально: исключать IP, к которым подключаются выбранные программы
    },
    "tg": {
        "enabled": False,
        "asset": "auto",           # какой exe скачивать из релиза; auto — по системе
        "installed_version": "",
    },
    "vpn": {
        "enabled": False,
        "mode": "tun",             # tun — весь трафик; proxy — системный прокси (только для VLESS)
        "ru_direct": True,         # российские сайты — напрямую (только для VLESS)
        "killswitch": False,       # без VPN — без интернета (режим «Весь трафик», пока открыт BypassHub)
        "killswitch_strict": False,  # строгий режим: интернет закрыт и когда VPN выключен (пока открыт BypassHub)
        "lockdown": False,         # сверхстрогий режим (режим разработчика): интернет закрыт и без BypassHub
        "lan_access": True,        # устарело (до 1.11.0): выключено — kill switch клиента AmneziaWG
        "proxy_port": 2080,
        "profiles": [],            # [{"id", "kind": "vless"|"awg", "name", "data", "sub"}]
        "active": "",              # id выбранного сервера
        "subscriptions": [],       # ссылки на подписки
        "subs_meta": {},           # {ссылка: {"checked": время обновления, "hours": интервал}}
        "exclude_apps": [],        # программы мимо VPN (имена .exe), только режим «Весь трафик»
        "exclude_custom": [],      # свои программы в списке «мимо VPN» (отмеченные и нет)
        "sites_proxy": [],         # свои правила: сайты всегда через VPN (с поддоменами)
        "sites_direct": [],        # свои правила: сайты всегда напрямую (мимо VPN)
        "awg_failover": True,      # AmneziaWG: сервер не отвечает — переключиться на следующий AmneziaWG
        "hwid": "",                # код устройства для подписок с лимитом устройств (создаётся сам)
    },
    "profiles": {
        "items": None,             # [{"id", "name", "icon", "state": {...}, "networks": [...]}]; None — три готовых
        "active": "",              # id включённого профиля
        "auto": True,              # включать профиль, привязанный к сети, при переходе в эту сеть
    },
    "updates": {
        "check_on_start": True,
        "interval_hours": 6,       # 0 — только при запуске
        "auto_install": True,
        "self_update": True,       # проверять обновления самого BypassHub
        "last_check": 0,
    },
    "app": {
        "autostart": False,
        "start_minimized": False,
        "close_to_tray": True,
        "restore_state": True,     # при запуске включать то, что было включено
        "stop_on_exit": True,      # выключать zapret (режим process) и прокси при выходе
        "last_boot": 0,            # время включения ПК при прошлом запуске (VPN после перезагрузки выключается)
        "ui": "web",               # окно: web — новое (HTML), qt — прежнее
        "seen_changelog": "",      # версия, «Что нового» которой уже открывали (иначе — точка в меню)
        "window_size": [],         # размер нового окна при прошлом закрытии [ширина, высота]
        "dev_mode": False,         # режим разработчика (10 нажатий на «Настройки»)
        "wizard_done": None,       # мастер первого запуска: None — ещё не решено, False — показать, True — пройден
        "lang": "ru",              # язык интерфейса: ru или en
    },
    "ui": {
        "expanded": [],            # раскрытые сворачиваемые разделы окна
    },
    "hotkeys": {
        "enabled": True,
        "bindings": dict(DEFAULT_BINDINGS),  # действие → "Ctrl+Alt+Z"; пустая строка — без сочетания
    },
    "appearance": {
        "mode": "dark",            # dark | light | system
        "preset": "Океан",         # имя набора цветов или "custom"
        "colors": ["#2b7fff", "#00c6ff"],  # 1–3 акцентных цвета; несколько — градиентный фон
        "tint": 70,                # насыщенность фона цветами темы, %
        "saved": [],               # «Мои темы»: [{"name": "Тема 1", "colors": [...]}, ...]
        "butterflies": True,       # анимация бабочек на главном экране
        "flutter": "off",          # бабочки в меню нового окна: off | all | имя анимации (butterflies, butterflies-2…)
    },
}


def _merge(defaults: dict, data: dict) -> dict:
    out = deepcopy(defaults)
    for key, value in data.items():
        if isinstance(out.get(key), dict) and isinstance(value, dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _migrate(raw: dict, data: dict) -> None:
    vpn = raw.get("vpn") if isinstance(raw.get("vpn"), dict) else {}
    # до 1.11.0 kill switch был только у AmneziaWG: «доступ к локальной сети» выключен
    if "killswitch" not in vpn and vpn.get("lan_access") is False:
        data["vpn"]["killswitch"] = True


class Settings:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = _merge(DEFAULTS, raw)
                    _migrate(raw, self.data)
            except Exception as exc:
                log.warning("Не удалось прочитать %s: %r — используются значения по умолчанию",
                            self.path, exc)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)

    def get(self, section: str, key: str) -> Any:
        with self._lock:
            return self.data.get(section, {}).get(key, DEFAULTS[section][key])

    def set(self, section: str, key: str, value: Any, save: bool = True) -> None:
        with self._lock:
            self.data.setdefault(section, {})[key] = value
            if save:
                self.save()
