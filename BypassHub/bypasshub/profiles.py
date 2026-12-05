"""Профили («Дом», «Работа», «Игры») и статистика.

Профиль — что включено и как: zapret, TG прокси, VPN (сервер, режим, «российское — напрямую», kill switch).
Профиль можно привязать к сетям (имя Wi-Fi или подключения): в такой сети BypassHub включает его сам.

Статистика — трафик и время с VPN по дням и журнал событий (VPN, сеть, профиль, починка): stats.json
в папке данных.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .log import log

STATE_KEYS = ("zapret", "tg", "vpn", "server", "mode", "ru_direct", "killswitch")
DEFAULTS: List[Dict[str, Any]] = [
    {"id": "home", "name": "Дом", "icon": "home",
     "state": {"zapret": True, "tg": True, "vpn": False}, "networks": []},
    {"id": "work", "name": "Работа", "icon": "lock",
     "state": {"zapret": False, "tg": True, "vpn": True, "mode": "tun", "ru_direct": True}, "networks": []},
    {"id": "games", "name": "Игры", "icon": "play",
     "state": {"zapret": True, "tg": True, "vpn": False}, "networks": []},
]
KEEP_DAYS = 60
KEEP_EVENTS = 300


# ------------------------------------------------------------------ профили

def items(settings) -> List[Dict[str, Any]]:
    got = settings.get("profiles", "items")
    if got is None:  # ещё не настраивали — три готовых
        return [json.loads(json.dumps(p)) for p in DEFAULTS]
    return list(got)


def save_items(settings, profiles: List[Dict[str, Any]]) -> None:
    settings.set("profiles", "items", profiles)


def find(settings, pid: str) -> Optional[Dict[str, Any]]:
    return next((p for p in items(settings) if p["id"] == pid), None)


def current_state(core) -> Dict[str, Any]:
    """Что включено сейчас — для «Запомнить текущее»."""
    s = core.settings
    st = core.zapret.status()
    return {"zapret": bool(st.running or st.service_installed), "tg": bool(core.tg.status().running),
            "vpn": bool(core.vpn_running()), "server": s.get("vpn", "active") or "",
            "mode": s.get("vpn", "mode"), "ru_direct": bool(s.get("vpn", "ru_direct")),
            "killswitch": bool(s.get("vpn", "killswitch"))}


def describe(state: Dict[str, Any], server_name: Callable[[str], str] = lambda x: x) -> str:
    on = [name for key, name in (("zapret", "zapret"), ("tg", "TG прокси")) if state.get(key)]
    if state.get("vpn"):
        vpn = "VPN"
        if state.get("server"):
            vpn += f" ({server_name(state['server'])})"
        if state.get("mode") == "proxy":
            vpn += ", только прокси"
        on.append(vpn)
    return ("Включено: " + ", ".join(on)) if on else "Всё выключено"


def add(settings, name: str, state: Dict[str, Any]) -> Dict[str, Any]:
    p = {"id": uuid.uuid4().hex[:8], "name": name.strip()[:40] or "Профиль", "icon": "pin",
         "state": {k: v for k, v in state.items() if k in STATE_KEYS}, "networks": []}
    save_items(settings, items(settings) + [p])
    return p


def update(settings, pid: str, **changes: Any) -> None:
    profiles = items(settings)
    for p in profiles:
        if p["id"] == pid:
            p.update(changes)
    save_items(settings, profiles)


def remove(settings, pid: str) -> None:
    save_items(settings, [p for p in items(settings) if p["id"] != pid])
    if settings.get("profiles", "active") == pid:
        settings.set("profiles", "active", "")


def bind_network(settings, pid: str, network: str, on: bool = True) -> None:
    """Привязать профиль к сети (сеть может быть только у одного профиля)."""
    profiles = items(settings)
    for p in profiles:
        nets = [n for n in p.get("networks") or [] if n != network]
        if on and p["id"] == pid:
            nets.append(network)
        p["networks"] = nets
    save_items(settings, profiles)


def for_network(settings, network: str) -> Optional[Dict[str, Any]]:
    return next((p for p in items(settings) if network and network in (p.get("networks") or [])), None)


def apply(core, profile: Dict[str, Any], progress=None) -> List[str]:
    """Включить профиль: настройки VPN, затем службы. Возвращает, что сделано (для сообщения)."""
    s, st = core.settings, profile.get("state") or {}
    done: List[str] = []
    vpn_settings_changed = False
    for key in ("mode", "ru_direct", "killswitch"):
        if key in st and s.get("vpn", key) != st[key]:
            s.set("vpn", key, st[key], save=False)
            vpn_settings_changed = True
    if st.get("server") and any(p.id == st["server"] for p in core.vpn_profiles()) \
            and s.get("vpn", "active") != st["server"]:
        s.set("vpn", "active", st["server"], save=False)
        vpn_settings_changed = True
    s.set("profiles", "active", profile["id"])

    zs = core.zapret.status()
    if "zapret" in st and bool(zs.running or zs.service_installed) != bool(st["zapret"]):
        if st["zapret"] and core.zapret.is_installed():
            core.zapret_enable()
            done.append("zapret включён")
        elif not st["zapret"]:
            core.zapret_disable()
            done.append("zapret выключен")
    if "tg" in st and bool(core.tg.status().running) != bool(st["tg"]):
        if st["tg"] and core.tg.is_installed():
            core.tg_enable()
            done.append("TG прокси запущен")
        elif not st["tg"]:
            core.tg_disable()
            done.append("TG прокси остановлен")
    running = core.vpn_running()
    if "vpn" in st:
        if st["vpn"] and core.vpn_profiles():
            if not running:
                core.vpn_enable(progress)
                done.append("VPN подключён")
            elif vpn_settings_changed:
                core.vpn_apply()
                done.append("VPN переподключён")
        elif not st["vpn"] and running:
            core.vpn_disable()
            done.append("VPN отключён")
    elif vpn_settings_changed and running:
        core.vpn_apply()
    log.info("Профиль «%s»%s", profile["name"], (": " + ", ".join(done)) if done else "")
    return done


# ------------------------------------------------------------------ статистика

class Stats:
    """Трафик и время с VPN по дням, журнал событий. Пишется на диск не чаще раза в минуту."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._dirty = False
        self._saved = time.monotonic()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("days", {})
        self.data.setdefault("events", [])

    def _day(self, ts: Optional[float] = None) -> Dict[str, int]:
        key = time.strftime("%Y-%m-%d", time.localtime(ts or time.time()))
        return self.data["days"].setdefault(key, {"down": 0, "up": 0, "vpn_down": 0, "vpn_up": 0, "vpn_sec": 0})

    def add_traffic(self, down: int, up: int, via_vpn: bool, seconds: float = 0.0) -> None:
        with self._lock:
            d = self._day()
            d["down"] += int(down)
            d["up"] += int(up)
            if via_vpn:
                d["vpn_down"] += int(down)
                d["vpn_up"] += int(up)
                d["vpn_sec"] = d.get("vpn_sec", 0) + int(round(seconds))
            self._dirty = True
        self.maybe_save()

    def event(self, text: str, kind: str = "") -> None:
        with self._lock:
            self.data["events"].append({"t": int(time.time()), "text": text, "kind": kind})
            del self.data["events"][:-KEEP_EVENTS]
            self._dirty = True
        self.maybe_save(force=True)

    def days(self, n: int = 14) -> List[Dict[str, Any]]:
        """Последние n дней (сегодня — последним), включая дни без трафика."""
        out = []
        now = time.time()
        with self._lock:
            for i in range(n - 1, -1, -1):
                ts = now - i * 86400
                key = time.strftime("%Y-%m-%d", time.localtime(ts))
                row = dict(self.data["days"].get(key) or {"down": 0, "up": 0, "vpn_down": 0, "vpn_up": 0,
                                                           "vpn_sec": 0})
                row["date"] = key
                out.append(row)
        return out

    def events(self, n: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list(reversed(self.data["events"][-n:]))

    def clear(self) -> None:
        with self._lock:
            self.data = {"days": {}, "events": []}
            self._dirty = True
        self.maybe_save(force=True)

    def maybe_save(self, force: bool = False) -> None:
        if not self._dirty or (not force and time.monotonic() - self._saved < 60):
            return
        with self._lock:
            cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - KEEP_DAYS * 86400))
            for key in [k for k in self.data["days"] if k < cutoff]:
                del self.data["days"][key]
            text = json.dumps(self.data, ensure_ascii=False)
            self._dirty = False
            self._saved = time.monotonic()
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.debug("статистика: %r", exc)
