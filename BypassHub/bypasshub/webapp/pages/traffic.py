"""Трафик: свои правила «куда идёт» для сайтов и программ — в одном месте — и соединения прямо сейчас."""
from __future__ import annotations

import time
from typing import Any, Dict, List

from ... import traffic
from ...log import log
from .. import ui

REFRESH = 3.0     # с: как часто обновлять список соединений, пока страница открыта
SHOW = 60         # соединений на странице
ROUTE_LABELS = ["Через VPN", "Напрямую", "Напрямую + zapret"]
LABEL_ROUTE = {"Через VPN": "vpn", "Напрямую": "direct", "Напрямую + zapret": "zapret"}
COLORS = {"vpn": "accent", "direct": "muted", "zapret": "green", "app_direct": "muted", "local": "muted"}
CONN_LABELS = {"vpn": "VPN", "direct": "напрямую", "zapret": "напрямую · zapret", "local": "локальная сеть"}
SLD = {"com", "co", "org", "net", "gov", "edu", "ac"}


def base_domain(host: str) -> str:
    """rr3---sn-abc.googlevideo.com → googlevideo.com; news.bbc.co.uk → bbc.co.uk — правило на весь сайт."""
    parts = host.lower().rstrip(".").split(".")
    if len(parts) >= 3 and parts[-2] in SLD and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _show(host: str) -> str:
    """xn--80aswg.xn--p1ai → сайт.рф"""
    try:
        return host.encode("ascii").decode("idna") if "xn--" in host else host
    except UnicodeError:
        return host


def _size(n: int) -> str:
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} ГБ"
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f} МБ"
    if n >= 1 << 10:
        return f"{n / 1024:.0f} КБ"
    return f"{n} Б"


def _refresh(app) -> None:
    st = app.page_state["traffic"]
    if "conns" in app.busy or time.time() - st.get("at", 0) < REFRESH:
        return
    st["at"] = time.time()

    def done(res):
        st["source"], st["conns"] = res
        st.pop("error", None)

    def work():
        try:
            return traffic.snapshot(app.core, app.vs)
        except Exception as exc:
            st["error"] = str(exc)
            log.debug("соединения: %r", exc)
            return st.get("source", ""), st.get("conns", [])
    app.run("conns", work, done, "", "")


def build(app):
    core, st = app.core, app.page_state["traffic"]
    _refresh(app)
    rows = []
    for r in traffic.rules(core):
        rows.append({"id": r.target, "title": _show(r.target),
                     "subtitle": "программа" if r.kind == "app" else "сайт и все его поддомены",
                     "right": traffic.ROUTES[r.route], "rightColor": COLORS[r.route],
                     "actions": [{"id": "rule.remove", "icon": "trash", "tip": "Убрать правило"}]})
    ru = core.settings.get("vpn", "ru_direct")
    builtin = ("Встроенные правила: локальная сеть — напрямую" + (", российские сайты — напрямую" if ru else "")
               + ", остальное — через VPN, когда он включён. Свои правила важнее встроенных.")
    sets = []
    for pr in traffic.presets():
        on = traffic.preset_on(core, pr)
        sets.append({"id": pr.key, "title": pr.title, "subtitle": pr.about, "right": "включён" if on else "",
                     "rightColor": "green", "active": on,
                     "actions": [{"id": "preset", "arg": f"{pr.key}|{'off' if on else 'on'}",
                                  "label": "Убрать" if on else "Включить", "primary": not on}]})
    blocks = [ui.section("Готовые наборы", [ui.listing("presets", sets)],
                         help="Правила для популярных сайтов и программ — одной кнопкой. Включённый набор виден "
                              "ниже, в своих правилах: там любое из них можно убрать по одному.",
                         key="traffic.presets"),
              ui.section("Свои правила", [
        ui.field("rule.target", st.get("target", ""), placeholder="discord.com, game.exe…",
                 buttons=[ui.button("rule.add", "Добавить", primary=True, icon="plus", collect=True)]),
        ui.segmented("rule.route", ROUTE_LABELS, st.get("route", ROUTE_LABELS[0]), local=True),
        dict(ui.listing("rules", rows, empty="Своих правил пока нет — добавьте сайт или программу выше, включите "
                                             "готовый набор или нажмите кнопку у соединения ниже."), scroll=320),
        ui.text(builtin, "small"),
    ], help="Сайт — вместе со всеми поддоменами. «Напрямую + zapret» — мимо VPN, но с обходом блокировок zapret "
            "(сайт добавляется и в свой список zapret). Программа: «Напрямую» — мимо VPN (как список «Мимо VPN» на "
            "странице VPN).<br><br>Правила для сайтов работают, пока включён VPN; zapret обходит блокировки и без "
            "него.", key="traffic.rules")]
    blocks.append(_connections(app, st))
    return ui.page("Трафик", blocks, "Куда идут сайты и программы — через VPN, напрямую или с zapret",
                   actions=[ui.button("conns.refresh", "Обновить", icon="refresh")])


def _connections(app, st) -> Dict[str, Any]:
    conns: List[traffic.Conn] = st.get("conns") or []
    source = st.get("source", "")
    vs = app.vs
    if source == "singbox":
        hint = ("Соединения через VPN (sing-box): сайт, программа и куда пошло." if vs.mode == "tun" else
                "Режим «Прокси»: видно только то, что идёт через прокси VPN.")
    elif source == "system":
        hint = ("VPN выключен — всё идёт напрямую. Видны адреса, но не имена сайтов: имена появятся, когда VPN "
                "включён." if not vs.running else
                "AmneziaWG без раздельного туннелирования — всё идёт через VPN. Имена сайтов здесь не видны.")
    else:
        hint = "Собираю соединения…"
    if st.get("error"):
        hint += f" Не удалось обновить: {st['error']}"
    counts = traffic.summary(conns)
    note = " · ".join(f"{CONN_LABELS[k]}: {counts[k]}" for k in ("vpn", "zapret", "direct", "local") if counts.get(k))
    rows = []
    for c in conns[:SHOW]:
        sub = c.program + (f" · соединений: {c.count}" if c.count > 1 else "")
        if c.down or c.up:
            sub += f" · ↓ {_size(c.down)} ↑ {_size(c.up)}"
        if c.reason:
            sub += f" · {c.reason}"
        right = CONN_LABELS[c.route] + (f" · {c.via}" if c.via else "")
        actions = []
        if c.is_domain and c.route in ("vpn", "direct", "zapret") and vs.running \
                and c.reason != "программа мимо VPN":  # её правило важнее — правило для сайта не поможет
            dom = base_domain(c.host)
            to = "direct" if c.route == "vpn" else "vpn"
            actions.append({"id": "conn.route", "arg": f"{dom}|{to}", "label": "Напрямую" if to == "direct" else
                            "Через VPN", "tip": f"Правило: {_show(dom)} — {'напрямую' if to == 'direct' else 'через VPN'}"})
        if source == "singbox" and vs.mode == "tun" and c.route == "vpn" and c.program not in ("—", ""):
            actions.append({"id": "conn.app", "arg": c.program, "label": "Программу мимо VPN",
                            "tip": f"{c.program} — всегда напрямую"})
        rows.append({"id": f"{c.program}|{c.host}", "title": _show(c.host), "subtitle": sub, "right": right,
                     "rightColor": COLORS[c.route], "actions": actions})
    items = [ui.text(hint, "muted")]
    items.append({"type": "list", "id": "conns", "rows": rows, "scroll": 520,
                  "empty": "Соединений пока нет." if source else "Загрузка…"})
    return ui.section("Соединения сейчас", items, note=note, key="traffic.conns")


# ------------------------------------------------------------------ действия

def _apply(app, vpn_changed: bool, zapret_changed: bool) -> None:
    if vpn_changed:
        app.apply_vpn()
    if zapret_changed:
        app.apply_zapret("свой список")
    app.page_state["traffic"]["at"] = 0  # и сразу обновить соединения


def _add(app, form):
    form = form if isinstance(form, dict) else {"rule.target": form}
    target = str(form.get("rule.target") or "").strip()
    label = str(form.get("rule.route") or app.page_state["traffic"].get("route") or ROUTE_LABELS[0])
    app.page_state["traffic"]["route"] = label
    if not target:
        return ui.info("Впишите сайт (например, discord.com) или программу (например, game.exe).")
    route = LABEL_ROUTE.get(label, "vpn")
    if traffic.is_app(target):
        route = "vpn" if route == "vpn" else "app_direct"
    try:
        name, vpn_changed, zapret_changed = traffic.set_rule(app.core, target, route)
    except ValueError as exc:
        return ui.error(str(exc), "Правило")
    log.info("Правило: %s — %s", name, traffic.ROUTES[route])
    _apply(app, vpn_changed, zapret_changed)
    return ui.done(f"{_show(name)} — {traffic.ROUTES[route].lower()}", clear=["rule.target"])


def _remove(app, target):
    vpn_changed, zapret_changed = traffic.remove_rule(app.core, str(target))
    log.info("Правило убрано: %s", target)
    _apply(app, vpn_changed, zapret_changed)
    return ui.done(f"Правило для {_show(str(target))} убрано")


def _conn_route(app, arg):
    domain, _, route = str(arg).partition("|")
    name, vpn_changed, zapret_changed = traffic.set_rule(app.core, domain, route or "vpn")
    log.info("Правило: %s — %s", name, traffic.ROUTES[route])
    _apply(app, vpn_changed, zapret_changed)
    return ui.done(f"{_show(name)} — {traffic.ROUTES[route].lower()}")


def _conn_app(app, program):
    name, vpn_changed, _ = traffic.set_rule(app.core, str(program), "app_direct")
    log.info("Правило: %s — мимо VPN", name)
    _apply(app, vpn_changed, False)
    return ui.done(f"{name} — мимо VPN")


def _preset(app, arg):
    key, _, mode = str(arg).partition("|")
    pr = next((p for p in traffic.presets() if p.key == key), None)
    if pr is None:
        return ui.error(f"Нет такого набора: {key}")
    on = mode != "off"
    vpn_changed, zapret_changed = traffic.apply_preset(app.core, key, on)
    log.info("Набор «%s» %s", pr.title, "включён" if on else "убран")
    _apply(app, vpn_changed, zapret_changed)
    return ui.done(f"{pr.title}: {'включено' if on else 'убрано'}")


def _conns_refresh(app, _):
    app.page_state["traffic"]["at"] = 0


ACTIONS = {"preset": _preset, "rule.add": _add, "rule.remove": _remove, "conn.route": _conn_route, "conn.app": _conn_app,
           "conns.refresh": _conns_refresh}
