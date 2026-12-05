"""История: трафик по дням (сколько через VPN), время с VPN и журнал событий — VPN, сеть, профили, починка."""
from __future__ import annotations

import time

from .. import ui
from .traffic import _size

DAYS = 14
EVENTS = 60
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
KIND_ICONS = {"vpn": "vpn", "network": "wifi", "profile": "layers", "watch": "refresh", "repair": "stethoscope",
              "zapret": "shield"}


def _hours(sec: int) -> str:
    h, m = divmod(int(sec) // 60, 60)
    return f"{h} ч {m} мин" if h else f"{m} мин"


def _when(ts: int) -> str:
    t = time.localtime(ts)
    today = time.localtime()
    if t.tm_yday == today.tm_yday and t.tm_year == today.tm_year:
        return time.strftime("сегодня %H:%M", t)
    return time.strftime("%d.%m %H:%M", t)


def build(app):
    stats = app.core.stats
    days = stats.days(DAYS)
    bars = []
    for d in days:
        t = time.strptime(d["date"], "%Y-%m-%d")
        total = d["down"] + d["up"]
        vpn_total = d["vpn_down"] + d["vpn_up"]
        tip = (f"{time.strftime('%d.%m', t)}: всего {_size(total)}, через VPN {_size(vpn_total)}"
               + (f", с VPN {_hours(d['vpn_sec'])}" if d.get("vpn_sec") else ""))
        bars.append({"label": f"{WEEKDAYS[t.tm_wday]} {t.tm_mday}", "value": total, "part": vpn_total, "tip": tip})
    week = days[-7:]
    total = sum(d["down"] + d["up"] for d in week)
    vpn_total = sum(d["vpn_down"] + d["vpn_up"] for d in week)
    vpn_sec = sum(d.get("vpn_sec", 0) for d in week)
    today = days[-1]
    summary = [
        ui.row("Сегодня", ui.text(f"↓ {_size(today['down'])}  ↑ {_size(today['up'])}"
                                  + (f" · с VPN {_hours(today['vpn_sec'])}" if today.get("vpn_sec") else ""))),
        ui.row("За 7 дней", ui.text(f"{_size(total)}, из них через VPN {_size(vpn_total)}"
                                    + (f" · с VPN {_hours(vpn_sec)}" if vpn_sec else ""))),
    ]
    rows = []
    for e in stats.events(EVENTS):
        rows.append({"id": str(e["t"]), "title": e["text"], "subtitle": _when(e["t"]), "code": "",
                     "icon": KIND_ICONS.get(e.get("kind") or "", "news")})
    blocks = [
        ui.section("Трафик по дням", [
            {"type": "bars", "bars": bars, "legend": ["всего", "через VPN"]},
            *summary,
        ], help="Считается, пока BypassHub запущен: всё, что прошло через подключение к интернету. Хранится "
                "только на этом компьютере, никуда не отправляется.", key="history.days"),
        ui.section("События", [
            dict(ui.listing("events", rows, empty="Пока ничего не случилось."), scroll=520),
        ], help="VPN подключился или отключился, сменилась сеть, включился профиль, служба остановилась и "
                "запущена снова, починка интернета.", key="history.events"),
    ]
    return ui.page("История", blocks, "Сколько трафика и что происходило — за последние две недели",
                   actions=[ui.button("history.clear", "Очистить", icon="trash",
                                      confirm="Удалить всю историю трафика и событий?")])


def _clear(app, _):
    app.core.stats.clear()
    return ui.done("История очищена")


ACTIONS = {"history.clear": _clear}
