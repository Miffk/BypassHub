"""Куда идёт трафик: свои правила для сайтов и программ — в одном месте — и живой список соединений.

Правила:
- сайт → через VPN (vpn.sites_proxy), напрямую (vpn.sites_direct) или напрямую с обходом zapret
  (vpn.sites_direct + свой список обхода zapret);
- программа → мимо VPN (vpn.exclude_apps — тот же список, что на странице VPN).
Свои правила важнее встроенных («российское — напрямую»).

Соединения: пока работает VPN через sing-box — из его API (сайт, программа, куда пошло и по какому правилу);
иначе — соединения программ из системы (адреса без имён сайтов).
"""
from __future__ import annotations

import collections
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import vpn

ROUTES = {"vpn": "Через VPN", "direct": "Напрямую", "zapret": "Напрямую + zapret", "app_direct": "Мимо VPN"}
SITE_ROUTES = ("vpn", "direct", "zapret")
MAX_CONNS = 80


@dataclass
class Rule:
    target: str
    kind: str    # site | app
    route: str   # vpn | direct | zapret | app_direct


def is_app(target: str) -> bool:
    """«game.exe», «Discord» (без точки) — программа; «discord.com» — сайт."""
    t = target.strip()
    return t.lower().endswith(".exe") or ("." not in t and "/" not in t and bool(t))


def rules(core) -> List[Rule]:
    s = core.settings
    zapret_user = _zapret_user(core)
    out = [Rule(d, "site", "vpn") for d in vpn.clean_domains(s.get("vpn", "sites_proxy") or [])]
    out += [Rule(d, "site", "zapret" if d in zapret_user else "direct")
            for d in vpn.clean_domains(s.get("vpn", "sites_direct") or [])]
    out += [Rule(n, "app", "app_direct") for n in vpn.clean_exe_names(s.get("vpn", "exclude_apps") or [])]
    return out


def _zapret_user(core) -> Set[str]:
    try:
        text = core.zapret.read_user_list("list-general-user.txt")
    except Exception:
        return set()
    return {ln.strip().lower() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")}


def set_rule(core, target: str, route: str) -> Tuple[str, bool, bool]:
    """Добавить или поменять правило. Возвращает (как записано, менять ли VPN, менять ли zapret).
    route для программы: app_direct (мимо VPN) или vpn (через VPN — убрать из исключений)."""
    s = core.settings
    if is_app(target):
        name = vpn.clean_exe_names([target])  # в Windows — с .exe
        if not name:
            raise ValueError("Не похоже на имя программы — например, game.exe")
        name = name[0]
        apps = [a for a in (s.get("vpn", "exclude_apps") or []) if a.lower() != name.lower()]
        custom = list(s.get("vpn", "exclude_custom") or [])
        if route != "vpn":
            apps.append(name)
            if name.lower() not in (c.lower() for c in custom):
                custom.append(name)
        s.set("vpn", "exclude_apps", apps, save=False)
        s.set("vpn", "exclude_custom", custom)
        return name, True, False
    domain = vpn.clean_domain(target)
    if not domain:
        raise ValueError("Не похоже на адрес сайта — например, discord.com")
    if route not in SITE_ROUTES:
        raise ValueError(f"Неизвестный путь: {route}")
    zapret_changed = _drop_site(core, domain)
    key = "sites_proxy" if route == "vpn" else "sites_direct"
    s.set("vpn", key, list(s.get("vpn", key) or []) + [domain])
    if route == "zapret":
        zapret_changed = core.zapret.add_bypass_domain(domain) or zapret_changed
    return domain, True, zapret_changed


def remove_rule(core, target: str) -> Tuple[bool, bool]:
    """Убрать правило. (менять ли VPN, менять ли zapret)."""
    s = core.settings
    if is_app(target):
        apps = s.get("vpn", "exclude_apps") or []
        keep = [a for a in apps if a.lower() != target.lower()]
        s.set("vpn", "exclude_apps", keep)
        return len(keep) != len(apps), False
    domain = vpn.clean_domain(target)
    before = (list(s.get("vpn", "sites_proxy") or []), list(s.get("vpn", "sites_direct") or []))
    zapret_changed = _drop_site(core, domain)
    after = (s.get("vpn", "sites_proxy") or [], s.get("vpn", "sites_direct") or [])
    return before != (list(after[0]), list(after[1])), zapret_changed


def _drop_site(core, domain: str) -> bool:
    s = core.settings
    for key in ("sites_proxy", "sites_direct"):
        items = s.get("vpn", key) or []
        if domain in items:
            s.set("vpn", key, [d for d in items if d != domain], save=False)
    s.save()
    try:
        return core.zapret.remove_bypass_domain(domain)
    except Exception:
        return False


# ------------------------------------------------------------------ готовые наборы

@dataclass
class Preset:
    key: str
    title: str
    about: str
    route: str               # куда: vpn | zapret | app_direct
    items: List[str]


def presets() -> List[Preset]:
    from . import winutil
    launchers = (["steam", "steamwebhelper", "heroic", "lutris", "legendary"] if winutil.IS_LINUX else
                 ["steam.exe", "steamwebhelper.exe", "steamservice.exe", "epicgameslauncher.exe",
                  "epicwebhelper.exe", "riotclientservices.exe", "riot client.exe", "leagueclient.exe",
                  "battle.net.exe", "eadesktop.exe", "upc.exe", "ubisoftconnect.exe"])
    return [
        Preset("ai", "Нейросети через VPN", "ChatGPT, Claude, Gemini, Perplexity, Grok, Copilot, Midjourney — "
               "всегда через VPN (из России они не открываются)", "vpn",
               ["chatgpt.com", "openai.com", "oaistatic.com", "oaiusercontent.com", "sora.com", "claude.ai",
                "anthropic.com", "claudeusercontent.com", "gemini.google.com", "aistudio.google.com",
                "notebooklm.google.com", "generativelanguage.googleapis.com", "perplexity.ai", "grok.com", "x.ai",
                "copilot.microsoft.com", "midjourney.com"]),
        Preset("games", "Игровые лаунчеры мимо VPN", "Steam, Epic Games, Riot (Valorant, LoL), Battle.net, EA, "
               "Ubisoft — напрямую: игры качаются на полной скорости, пинг ниже", "app_direct", launchers),
        Preset("video", "YouTube и Discord мимо VPN, через zapret", "Видео и голос — напрямую с обходом zapret: "
               "VPN не тратит трафик и не тормозит видео", "zapret",
               ["youtube.com", "youtu.be", "googlevideo.com", "ytimg.com", "ggpht.com", "youtube-nocookie.com",
                "discord.com", "discord.gg", "discordapp.com", "discordapp.net", "discord.media",
                "discordcdn.com"]),
    ]


def preset_on(core, p: Preset) -> bool:
    """Набор включён: все его правила на месте и ведут туда же."""
    have = {(r.target, r.route) for r in rules(core)}
    names = vpn.clean_exe_names(p.items) if p.route == "app_direct" else vpn.clean_domains(p.items)
    return all((n, p.route) in have for n in names)


def apply_preset(core, key: str, on: bool) -> Tuple[bool, bool]:
    """Включить или убрать набор. (менять ли VPN, менять ли zapret)."""
    p = next(x for x in presets() if x.key == key)
    vpn_changed = zapret_changed = False
    for item in p.items:
        if on:
            _, v, z = set_rule(core, item, p.route)
        else:
            v, z = remove_rule(core, item)
        vpn_changed, zapret_changed = vpn_changed or v, zapret_changed or z
    return vpn_changed, zapret_changed


# ------------------------------------------------------------------ соединения

@dataclass
class Conn:
    program: str
    host: str
    route: str           # vpn | direct | zapret | local
    via: str = ""        # сервер VPN
    reason: str = ""     # почему так: «российский сайт», «ваше правило»…
    count: int = 1
    down: int = 0
    up: int = 0
    is_domain: bool = False


def matches(host: str, domains: Iterable[str]) -> bool:
    """host — это домен из списка или его поддомен."""
    doms = domains if isinstance(domains, (set, frozenset)) else set(domains)
    parts = host.lower().rstrip(".").split(".")
    return any(".".join(parts[i:]) in doms for i in range(len(parts) - 1))


def _program(path: str) -> str:
    return re.split(r"[\\/]", path)[-1] if path else ""


def _reason(rule: str, host: str, user: Tuple[Set[str], Set[str]]) -> str:
    r = rule or ""
    if "process_path" in r or "process_name" in r:
        return "программа мимо VPN"
    if "ip_is_private" in r:
        return "локальная сеть"
    if host and (matches(host, user[0]) or matches(host, user[1])):
        return "ваше правило"
    if "rule_set" in r:
        return "российский сайт" if "direct" in r else "по базе: только через VPN"
    if "domain_suffix" in r and host.lower().rstrip(".").rsplit(".", 1)[-1] in vpn.RU_SUFFIXES:
        return "российский сайт"
    if "ip_cidr" in r:
        return "сервер VPN"
    return ""


def from_clash(data: Dict[str, Any], names: Dict[str, str], user: Tuple[Set[str], Set[str]],
               zapret: Optional[Tuple[Set[str], Set[str]]] = None) -> List[Conn]:
    """Соединения из API sing-box (/connections). names — id сервера → название; user — свои правила
    (через VPN, напрямую); zapret — (домены обхода, исключения), если zapret работает."""
    groups: Dict[Tuple[str, str], Conn] = {}
    for c in (data or {}).get("connections") or []:
        md = c.get("metadata") or {}
        host = (md.get("host") or md.get("destinationIP") or "").lower()
        if not host:
            continue
        program = _program(md.get("processPath") or "") or "—"
        chains = c.get("chains") or []
        direct = not chains or "direct" in chains
        rule = c.get("rule") or ""
        reason = _reason(rule, md.get("host") or "", user)
        if direct:
            route = "local" if reason == "локальная сеть" else "direct"
            if route == "direct" and zapret and md.get("host") and matches(host, zapret[0]) \
                    and not matches(host, zapret[1]):
                route = "zapret"
            via = ""
        else:
            route = "vpn"
            via = names.get(chains[0], "") if chains[0] not in (vpn.AUTO_TAG, "proxy") else ""
        key = (program, host)
        g = groups.get(key)
        if g is None:
            groups[key] = Conn(program, host, route, via, reason, 1, int(c.get("download") or 0),
                               int(c.get("upload") or 0), bool(md.get("host")))
        else:
            g.count += 1
            g.down += int(c.get("download") or 0)
            g.up += int(c.get("upload") or 0)
    return sorted(groups.values(), key=lambda g: (-(g.down + g.up), -g.count, g.host))[:MAX_CONNS]


def from_system(tunnel: bool) -> List[Conn]:
    """Соединения программ из системы — когда VPN не через sing-box (выключен или AmneziaWG целиком).
    Имён сайтов здесь нет — только адреса. tunnel — весь трафик идёт в туннель AmneziaWG."""
    try:
        import psutil
    except ImportError:  # pragma: no cover
        return []
    names: Dict[int, str] = {}
    groups: Dict[Tuple[str, str], Conn] = collections.OrderedDict()
    for c in psutil.net_connections(kind="inet"):
        if not c.raddr or c.status not in ("ESTABLISHED", "NONE"):
            continue
        ip = c.raddr.ip
        if ip.startswith(("127.", "::1")) or ip == "::":
            continue
        if c.pid not in names:
            try:
                names[c.pid] = psutil.Process(c.pid).name() if c.pid else "—"
            except Exception:
                names[c.pid] = f"pid {c.pid}"
        private = _private(ip)
        key = (names[c.pid], ip)
        if key in groups:
            groups[key].count += 1
        else:
            groups[key] = Conn(names[c.pid], ip, "local" if private else ("vpn" if tunnel else "direct"),
                               reason="локальная сеть" if private else "")
    return sorted(groups.values(), key=lambda g: (-g.count, g.program.lower(), g.host))[:MAX_CONNS]


def _private(ip: str) -> bool:
    import ipaddress
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def summary(conns: List[Conn]) -> Dict[str, int]:
    """Сколько соединений куда: {vpn: …, direct: …, zapret: …, local: …}."""
    out: Dict[str, int] = collections.Counter()
    for c in conns:
        out[c.route] += c.count
    return dict(out)


def user_sites(core) -> Tuple[Set[str], Set[str]]:
    s = core.settings
    return (set(vpn.clean_domains(s.get("vpn", "sites_proxy") or [])),
            set(vpn.clean_domains(s.get("vpn", "sites_direct") or [])))


def snapshot(core, vs) -> Tuple[str, List[Conn]]:
    """(откуда данные, соединения). vs — VpnState."""
    zs = None
    try:
        st = core.zapret.status()
        if st.running or st.service_installed:
            zs = core.zapret.bypass_domains()
    except Exception:
        zs = None
    if vs.running and core.singbox.status().running:
        names = {p.id: p.name for p in core.vpn_profiles()}
        data = core.singbox.api_request("/connections", timeout=2.0)
        return "singbox", from_clash(data, names, user_sites(core), zs)
    return "system", from_system(bool(vs.running))


__all__ = ["ROUTES", "Rule", "Conn", "Preset", "presets", "preset_on", "apply_preset", "rules", "set_rule", "remove_rule", "from_clash", "from_system", "snapshot",
           "summary", "matches", "is_app"]
