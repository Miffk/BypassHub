"""Какая сеть сейчас: имя Wi-Fi или подключения — чтобы помнить рабочую стратегию zapret для каждой сети
(дома одна, на мобильном интернете другая) и сама переключаться на неё.

Windows — профиль сети (Get-NetConnectionProfile: для Wi-Fi это имя сети), Linux — активное подключение
NetworkManager, иначе — шлюз по умолчанию. Свои туннели (VPN) не считаются. "" — не удалось узнать.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from typing import Iterable, List

from . import winutil
from .log import log

_PS = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "  # имя сети по-русски — без «кракозябр»
       "Get-NetConnectionProfile | Where-Object { $_.IPv4Connectivity -eq 'Internet' -or "
       "$_.IPv6Connectivity -eq 'Internet' } | ForEach-Object { $_.InterfaceAlias + '|' + $_.Name }")


def _own_ifaces() -> List[str]:
    from . import awg, vpn
    return [vpn.INTERFACE_NAME.lower(), awg.TUNNEL_NAME.lower()]


def pick_windows(lines: Iterable[str], own: Iterable[str]) -> str:
    """Строки «интерфейс|имя сети» → имя первой сети, которая не наш туннель."""
    own = [o.lower() for o in own]
    for line in lines:
        alias, _, name = line.strip().partition("|")
        if name and alias.strip().lower() not in own:
            return name.strip()
    return ""


def pick_nmcli(lines: Iterable[str], own: Iterable[str]) -> str:
    """nmcli -t -f NAME,TYPE,DEVICE connection show --active → имя первого подключения, которое не наш туннель."""
    own = [o.lower() for o in own]
    for line in lines:
        parts = re.split(r"(?<!\\):", line.strip())
        if len(parts) < 3:
            continue
        name, ctype, dev = parts[0].replace("\\:", ":"), parts[1], parts[2]
        if dev.lower() in own or dev == "lo" or ctype in ("loopback", "bridge", "tun", "wireguard"):
            continue
        return name
    return ""


def current_network() -> str:
    try:
        if winutil.IS_WINDOWS:
            res = winutil.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS],
                              timeout=15, encoding="utf-8")
            return pick_windows(res.stdout.splitlines(), _own_ifaces())
        if shutil.which("nmcli"):
            out = subprocess.run(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"],
                                 capture_output=True, text=True, timeout=10).stdout
            name = pick_nmcli(out.splitlines(), _own_ifaces())
            if name:
                return name
        if shutil.which("ip"):
            out = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True,
                                 timeout=10).stdout
            for line in out.splitlines():
                m = re.search(r"via (\S+) dev (\S+)", line)
                if m and m.group(2).lower() not in _own_ifaces():
                    return f"шлюз {m.group(1)}"
    except Exception as exc:
        log.debug("сеть: %r", exc)
    return ""
