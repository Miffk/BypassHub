"""Профили: что включено (zapret, TG прокси, VPN и его настройки) — одной кнопкой; профиль сети включается сам."""
from __future__ import annotations

from ... import profiles
from ...log import log
from .. import ui


def _server(app, pid: str) -> str:
    return next((p.name for p in app.core.vpn_profiles() if p.id == pid), "")


def build(app):
    core = app.core
    s = core.settings
    active = s.get("profiles", "active")
    net = core.network
    busy = app.busy.get("profile")
    rows = []
    for p in profiles.items(s):
        nets = p.get("networks") or []
        on_net = bool(net) and net in nets
        sub = profiles.describe(p.get("state") or {}, lambda pid: _server(app, pid) or "сервер удалён")
        if nets:
            sub += " · сети: " + ", ".join(nets)
        actions = [
            {"id": "profile.apply", "label": "Включён" if p["id"] == active else "Включить",
             "primary": p["id"] != active, "disabled": bool(busy)},
            {"id": "profile.save", "icon": "download", "tip": "Запомнить то, что включено сейчас",
             "confirm": f"Запомнить в профиле «{p['name']}» то, что включено сейчас?"},
        ]
        if net:
            actions.append({"id": "profile.net", "icon": "wifi", "arg": f"{p['id']}|{'off' if on_net else 'on'}",
                            "tip": (f"Не включать в сети «{net}»" if on_net else f"Включать сам в сети «{net}»")})
        actions.append({"id": "profile.remove", "icon": "trash", "tip": "Удалить профиль",
                        "confirm": f"Удалить профиль «{p['name']}»?"})
        right = busy if busy and app.page_state["profiles"].get("applying") == p["id"] else ""
        rows.append({"id": p["id"], "title": p["name"], "subtitle": sub, "code": "", "icon": p.get("icon") or "pin",
                     "active": p["id"] == active, "badge": "в этой сети" if on_net else "",
                     "right": right, "rightColor": "accent" if right else "", "actions": actions})
    net_text = (f"Сейчас сеть «{net}». Кнопка с антенной у профиля — включать его в этой сети самому."
                if net else "Сеть пока не определена.")
    blocks = [
        ui.section("Профили", [
            ui.listing("profiles", rows, empty="Профилей нет — создайте свой ниже."),
            ui.text(net_text, "small"),
        ], help="Профиль помнит, что включено: zapret, TG прокси, VPN (сервер, режим, «российское — напрямую», "
                "kill switch). «Включить» — всё как в профиле. Кнопка со стрелкой — запомнить в профиле то, что "
                "включено сейчас.", key="profiles.list"),
        ui.section("Новый профиль", [
            ui.field("profile.name", app.page_state["profiles"].get("name", ""), placeholder="Например: Дача",
                     buttons=[ui.button("profile.add", "Создать", primary=True, icon="plus",
                                        collect=True)]),
            ui.text("Новый профиль запомнит то, что включено сейчас.", "small"),
        ], key="profiles.new"),
        ui.section("Автоматически", [
            ui.toggle("profiles.auto", "Включать профиль сети сам", s.get("profiles", "auto"),
                      hint="Пришли в сеть, к которой привязан профиль (дома, на работе) — BypassHub включит его."),
        ], key="profiles.auto"),
    ]
    return ui.page("Профили", blocks, "Дом, работа, игры — нужное включается одной кнопкой или само по сети")


def _apply(app, pid):
    p = profiles.find(app.core.settings, str(pid))
    if p is None:
        return ui.error("Такого профиля больше нет.")
    app.page_state["profiles"]["applying"] = p["id"]

    def work():
        return profiles.apply(app.core, p)

    def done(steps):
        app.core.stats.event(f"Профиль «{p['name']}»" + (f": {', '.join(steps)}" if steps else ""), "profile")
        return f"Профиль «{p['name']}» включён"
    app.run("profile", work, done, "Включаю…", f"Профиль «{p['name']}»")
    return {}


def _save(app, pid):
    p = profiles.find(app.core.settings, str(pid))
    if p is None:
        return ui.error("Такого профиля больше нет.")
    profiles.update(app.core.settings, p["id"], state=profiles.current_state(app.core))
    app.core.settings.set("profiles", "active", p["id"])
    log.info("Профиль «%s»: запомнено текущее", p["name"])
    return ui.done(f"«{p['name']}»: запомнено то, что включено сейчас")


def _net(app, arg):
    pid, _, mode = str(arg).partition("|")
    net = app.core.network
    p = profiles.find(app.core.settings, pid)
    if not net or p is None:
        return ui.error("Сеть не определена.")
    on = mode != "off"
    profiles.bind_network(app.core.settings, pid, net, on)
    if on:
        return ui.done(f"В сети «{net}» будет включаться «{p['name']}»")
    return ui.done(f"«{p['name']}» больше не привязан к сети «{net}»")


def _remove(app, pid):
    profiles.remove(app.core.settings, str(pid))
    return ui.done("Профиль удалён")


def _add(app, form):
    form = form if isinstance(form, dict) else {"profile.name": form}
    name = str(form.get("profile.name") or "").strip()
    if not name:
        return ui.info("Впишите название профиля.")
    p = profiles.add(app.core.settings, name, profiles.current_state(app.core))
    app.core.settings.set("profiles", "active", p["id"])
    return ui.done(f"Профиль «{p['name']}» создан", clear=["profile.name"])


def _auto(app, value):
    app.core.settings.set("profiles", "auto", bool(value))
    return {}


ACTIONS = {"profile.apply": _apply, "profile.save": _save, "profile.net": _net, "profile.remove": _remove,
           "profile.add": _add, "profiles.auto": _auto}
