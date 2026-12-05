"""Самодиагностика: что именно сломалось, когда «ничего не открывается», — и что с этим сделать.

Быстрые пробы (несколько секунд, без окон и прав администратора):
- можно ли вообще открыть сокет (у Windows кончаются сетевые ресурсы — WSAENOBUFS);
- открываются ли соединения по IP — к зарубежному адресу и к российскому;
- находит ли DNS адреса сайтов.
По ним и по состоянию BypassHub (VPN, kill switch) — понятный диагноз для главной.
"""
from __future__ import annotations

import errno
import socket
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from .log import log

# куда стучимся по IP: зарубежный (Cloudflare) и российский (Яндекс) — второй открывается и при блокировках
IP_TARGETS = (("1.1.1.1", 443), ("77.88.8.8", 443))
DNS_NAMES = ("ya.ru", "www.google.com")
WSAENOBUFS = 10055

# наши программы: если сетевые ресурсы «съели» они, их перезапуск это и исправит
OWN_PROGRAMS = ("sing-box", "amneziawg", "winws", "nfqws", "tgwsproxy", "bypasshub", "python")


@dataclass
class Probes:
    socket_ok: bool = True        # сокет создаётся (нет WSAENOBUFS)
    ip_ok: bool = True            # хотя бы одно соединение по IP открылось
    dns_ok: bool = True           # DNS нашёл хотя бы один адрес
    errors: List[str] = field(default_factory=list)
    top: List[Any] = field(default_factory=list)   # [(pid, имя, соединений)] — когда кончились ресурсы


@dataclass
class Problem:
    kind: str           # no_resources | blocked | vpn_no_traffic | dns | offline
    level: str          # error | warn
    title: str
    detail: str
    fix: str = "repair"         # действие кнопки: repair | vpn (включить VPN) | ""
    fix_label: str = "Починить"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _enobufs(exc: BaseException) -> bool:
    return getattr(exc, "winerror", None) == WSAENOBUFS or getattr(exc, "errno", None) in (errno.ENOBUFS, WSAENOBUFS)


def run_probes(timeout: float = 4.0) -> Probes:
    pr = Probes()
    try:
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).close()
    except OSError as exc:
        pr.socket_ok = pr.ip_ok = pr.dns_ok = False
        pr.errors.append(f"сокет: {exc}")
        if _enobufs(exc):
            pr.top = _top_sockets()
        return pr

    def tcp(target) -> Optional[str]:
        try:
            socket.create_connection(target, timeout=timeout).close()
            return None
        except OSError as exc:
            if _enobufs(exc):
                return "ENOBUFS"
            return f"{target[0]}: {exc.__class__.__name__}"

    def dns(name) -> Optional[str]:
        try:
            socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)
            return None
        except OSError as exc:
            return f"{name}: {exc.__class__.__name__}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        tcp_res = list(pool.map(tcp, IP_TARGETS))
        dns_res = list(pool.map(dns, DNS_NAMES))
    if "ENOBUFS" in tcp_res:
        pr.socket_ok = False
        pr.top = _top_sockets()
    pr.ip_ok = any(r is None for r in tcp_res)
    pr.dns_ok = any(r is None for r in dns_res)
    pr.errors += [r for r in tcp_res + dns_res if r and r != "ENOBUFS"]
    return pr


def _top_sockets() -> List[Any]:
    try:
        from .netwatch import snapshot
        return snapshot()[1][:3]
    except Exception as exc:
        log.debug("соединения по программам: %r", exc)
        return []


def diagnose(pr: Probes, vpn_running: bool, strict_offline: bool) -> Optional[Problem]:
    """Диагноз по пробам и состоянию BypassHub. None — интернет есть (что-то конкретное может не
    открываться — это покажет «Доступность»)."""
    if not pr.socket_ok:
        hog = next(((name, n) for _pid, name, n in pr.top), None)
        who = f" Больше всего соединений у {hog[0]} ({hog[1]})." if hog else ""
        own = bool(hog) and any(o in hog[0].lower() for o in OWN_PROGRAMS)
        return Problem("no_resources", "error", "У Windows кончились сетевые ресурсы",
                       "Какая-то программа открыла слишком много соединений, и новые больше не открываются."
                       + who + (" «Починить» перезапустит её." if own else
                                " «Починить» перезапустит VPN, zapret и прокси; если не поможет — закройте эту "
                                "программу или перезагрузите компьютер."))
    if strict_offline:
        return Problem("blocked", "warn", "Интернет закрыт строгим режимом",
                       "Пока VPN выключен, строгий kill switch не пускает программы в интернет. Включите VPN — "
                       "или выключите строгий режим в быстрых настройках.", fix="vpn", fix_label="Включить VPN")
    if not pr.ip_ok:
        if vpn_running:
            return Problem("vpn_no_traffic", "error", "VPN подключён, но через него ничего не идёт",
                           "Сервер не отвечает или провайдер мешает подключению. «Починить» переподключит VPN; "
                           "если не поможет — выберите другой сервер.")
        return Problem("offline", "error", "Нет подключения к интернету",
                       "Не открывается ни один адрес — проверьте Wi-Fi или кабель и роутер. «Починить» сбросит "
                       "DNS и перезапустит службы BypassHub.")
    if not pr.dns_ok:
        return Problem("dns", "error", "Не работает DNS — адреса сайтов не находятся",
                       "Соединения по адресам открываются, а имена сайтов — нет. «Починить» сбросит кэш DNS, "
                       "уберёт правило DNS прежнего туннеля и переподключит VPN.")
    return None
