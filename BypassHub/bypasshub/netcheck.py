"""Проверка доступности сайтов: HTTPS-запрос с заданной версией TLS.

Используется индикаторами «Discord / YouTube / Telegram» и автоподбором
стратегии zapret (аналог проверок curl из utils/test zapret.ps1).
"""
from __future__ import annotations

import base64
import os
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence
from urllib.parse import urlsplit

from . import tls as tlsctx

TLS12 = "TLS1.2"
TLS13 = "TLS1.3"
TLS_AUTO = "auto"   # версию выбирают клиент и сервер сами — как обычное приложение


@dataclass
class Probe:
    url: str
    tls: str
    ok: bool
    ms: float = 0.0
    error: str = ""


def _context(tls: str) -> ssl.SSLContext:
    # с теми же корневыми сертификатами, что и для GitHub: иначе без нужного корневого в хранилище Windows
    # любой сайт выглядел бы как «подмена сертификата»
    if tls == TLS_AUTO:
        return tlsctx.context()
    return tlsctx.context(ssl.TLSVersion.TLSv1_3 if tls == TLS13 else ssl.TLSVersion.TLSv1_2)


def probe(url: str, tls: str = TLS12, timeout: float = 5.0, ip: str = "", ws: bool = False) -> Probe:
    """TCP + TLS + HEAD-запрос. Успех — получен любой HTTP-ответ. ip — подключаться к этому адресу, а имя сайта
    передавать только в TLS (как TG WS Proxy: адрес из настройки DC → IP). ws — вместо HEAD открыть WebSocket,
    как это делает TG WS Proxy."""
    parts = urlsplit(url)
    host, port = parts.hostname or "", parts.port or 443
    path = parts.path or "/"
    start = time.monotonic()
    try:
        with socket.create_connection((ip or host, port), timeout=min(3.0, timeout)) as raw:
            raw.settimeout(timeout)
            with _context(tls).wrap_socket(raw, server_hostname=host) as s:
                if ws:
                    key = base64.b64encode(os.urandom(16)).decode()
                    s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
                              f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                              f"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: binary\r\n\r\n".encode())
                else:
                    s.sendall(f"HEAD {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: Mozilla/5.0\r\n"
                              f"Connection: close\r\n\r\n".encode())
                head = s.recv(64)
        ok = head.startswith(b"HTTP/")
        return Probe(url, tls, ok, (time.monotonic() - start) * 1000, "" if ok else "нет HTTP-ответа")
    except ssl.SSLCertVerificationError:
        return Probe(url, tls, False, 0, "подмена сертификата (DNS/DPI)")
    except (socket.timeout, TimeoutError):
        return Probe(url, tls, False, 0, "таймаут")
    except socket.gaierror:
        return Probe(url, tls, False, 0, "DNS не находит адрес")
    except ConnectionResetError:
        return Probe(url, tls, False, 0, "соединение сброшено (похоже на DPI)")
    except ConnectionRefusedError:
        return Probe(url, tls, False, 0, "соединение отклонено")
    except ssl.SSLError as exc:
        return Probe(url, tls, False, 0, f"ошибка TLS ({exc.reason or exc})")
    except Exception as exc:
        return Probe(url, tls, False, 0, type(exc).__name__)


def probe_many(urls: Sequence[str], tls_versions: Sequence[str] = (TLS12, TLS13),
               timeout: float = 5.0, workers: int = 12) -> List[Probe]:
    jobs = [(u, t) for u in urls for t in tls_versions]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda job: probe(job[0], job[1], timeout), jobs))


def tcp_probe(label: str, host: str, port: int = 443, timeout: float = 5.0) -> Probe:
    """Только TCP-подключение — для серверов, которые говорят не по HTTP (MTProto Telegram)."""
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return Probe(label, "TCP", True, (time.monotonic() - start) * 1000)
    except (socket.timeout, TimeoutError):
        return Probe(label, "TCP", False, 0, "таймаут")
    except ConnectionResetError:
        return Probe(label, "TCP", False, 0, "соединение сброшено (похоже на DPI)")
    except ConnectionRefusedError:
        return Probe(label, "TCP", False, 0, "соединение отклонено")
    except Exception as exc:
        return Probe(label, "TCP", False, 0, type(exc).__name__)


# ---------------------------------------------------------------- индикаторы сервисов

SERVICES: Dict[str, List[str]] = {
    "Discord": ["https://discord.com", "https://gateway.discord.gg", "https://cdn.discordapp.com"],
    "YouTube": ["https://www.youtube.com", "https://i.ytimg.com", "https://redirector.googlevideo.com"],
}

# Telegram проверяется не по сайтам (telegram.org и web.telegram.org в России закрыты, а приложение при этом
# работает), а по тому, куда ходит само приложение: основные серверы MTProto (DC) — и, если запущен TG WS Proxy,
# его путь: WebSocket kws<N>.web.telegram.org на адрес из его настройки DC → IP.
TG_DCS = (("DC2", "149.154.167.51"), ("DC4", "149.154.167.91"), ("DC1", "149.154.175.53"))
TG_WS = "https://kws{dc}.web.telegram.org/apiws"


@dataclass
class ServiceState:
    name: str
    ok: bool
    partial: bool
    ms: Optional[float]
    detail: str


def _state(name: str, probes: List[Probe]) -> ServiceState:
    good = [p for p in probes if p.ok]
    ms = sum(p.ms for p in good) / len(good) if good else None
    bad = [f"{urlsplit(p.url).hostname or p.url}: {p.error}" for p in probes if not p.ok]
    return ServiceState(name, len(good) == len(probes), 0 < len(good) < len(probes), ms, "; ".join(bad))


def _telegram(direct: List[Probe], ws: List[Probe]) -> ServiceState:
    """Через прокси работает — значит, Telegram доступен, даже если напрямую к серверам не пускают."""
    via = [p for p in ws if p.ok]
    if via:
        return ServiceState("Telegram", True, False, sum(p.ms for p in via) / len(via), "")
    st = _state("Telegram", direct)
    if ws:
        st.detail = "; ".join(x for x in (st.detail, "через TG WS Proxy: " + "; ".join(
            f"{urlsplit(p.url).hostname}: {p.error}" for p in ws)) if x)
    return st


def check_services(timeout: float = 6.0, tg_proxy: Optional[Dict[int, str]] = None) -> List[ServiceState]:
    """tg_proxy — запущен TG WS Proxy: его настройка DC → IP ({2: "149.154.167.220"})."""
    jobs = [lambda u=u: probe(u, TLS13, timeout) for lst in SERVICES.values() for u in lst]
    jobs += [lambda dc=dc, ip=ip: tcp_probe(dc, ip, timeout=min(4.0, timeout)) for dc, ip in TG_DCS]
    # TLS — без жёсткой версии: сервер kws* не принимает «только TLS 1.3» (PROTOCOL_VERSION), а прокси и не требует
    jobs += [lambda dc=dc, ip=ip: probe(TG_WS.format(dc=dc), TLS_AUTO, timeout, ip=ip, ws=True)
             for dc, ip in sorted((tg_proxy or {}).items())]
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(lambda job: job(), jobs))
    states, i = [], 0
    for name, lst in SERVICES.items():
        states.append(_state(name, results[i:i + len(lst)]))
        i += len(lst)
    direct, ws = results[i:i + len(TG_DCS)], results[i + len(TG_DCS):]
    states.append(_telegram(direct, ws))
    return states


# ====================================================================== внешний адрес

# Откуда узнаём внешний адрес — по очереди, до первого ответа. Обычные сайты, а не адрес 1.1.1.1:
# у некоторых VPN-сервисов трафик к 1.1.1.1 идёт своим путём (например, через Россию), и тогда
# он показывал бы не тот адрес, который видят остальные сайты.
IP_SOURCES = (
    ("https://ipinfo.io/json", "json"),            # {"ip": …, "country": "NL"}
    ("https://ifconfig.co/json", "json"),          # {"ip": …, "country_iso": "NL"}
    ("https://www.cloudflare.com/cdn-cgi/trace", "trace"),
)

COUNTRIES = {
    "RU": "Россия", "NL": "Нидерланды", "DE": "Германия", "FI": "Финляндия", "SE": "Швеция", "NO": "Норвегия",
    "PL": "Польша", "FR": "Франция", "GB": "Великобритания", "US": "США", "CA": "Канада", "TR": "Турция",
    "KZ": "Казахстан", "BY": "Беларусь", "UA": "Украина", "LV": "Латвия", "LT": "Литва", "EE": "Эстония",
    "AT": "Австрия", "CH": "Швейцария", "CZ": "Чехия", "IT": "Италия", "ES": "Испания", "PT": "Португалия",
    "RO": "Румыния", "BG": "Болгария", "RS": "Сербия", "GE": "Грузия", "AM": "Армения", "AZ": "Азербайджан",
    "AE": "ОАЭ", "IL": "Израиль", "JP": "Япония", "SG": "Сингапур", "HK": "Гонконг", "KR": "Южная Корея",
    "IN": "Индия", "AU": "Австралия", "BR": "Бразилия", "IE": "Ирландия", "BE": "Бельгия", "DK": "Дания",
    "HU": "Венгрия", "GR": "Греция", "CY": "Кипр", "MD": "Молдова", "UZ": "Узбекистан", "KG": "Киргизия",
}


@dataclass
class PublicIp:
    ip: str
    country: str          # код страны, например «NL»

    @property
    def country_name(self) -> str:
        return COUNTRIES.get(self.country, self.country)


def parse_trace(text: str) -> Optional[PublicIp]:
    """Ответ Cloudflare /cdn-cgi/trace: строки «ключ=значение»; нужны ip и loc."""
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    ip = fields.get("ip", "").strip()
    return PublicIp(ip, fields.get("loc", "").strip().upper()) if ip else None


def parse_ip_json(text: str) -> Optional[PublicIp]:
    """Ответ ipinfo.io / ifconfig.co: ip и код страны (country или country_iso)."""
    import json
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    ip = str(data.get("ip") or "").strip()
    country = str(data.get("country_iso") or data.get("country") or "").strip().upper()
    if len(country) != 2:
        country = ""
    return PublicIp(ip, country) if ip else None


def public_ip(timeout: float = 6.0) -> Optional[PublicIp]:
    """Внешний адрес и страна — какими их видят сайты (через VPN, если он включён). None — не удалось."""
    from urllib.request import Request, urlopen
    for url, kind in IP_SOURCES:
        try:
            req = Request(url, headers={"User-Agent": "BypassHub", "Accept": "application/json"})
            with urlopen(req, timeout=timeout, context=tlsctx.context()) as resp:
                text = resp.read(8192).decode("utf-8", "replace")
        except Exception:
            continue
        ip = parse_ip_json(text) if kind == "json" else parse_trace(text)
        if ip is not None:
            return ip
    return None
