"""AmneziaWG: ключи AmneziaVPN (vpn://…) и конфиги .conf.

Туннель запускает официальный клиент AmneziaWG для Windows
(amnezia-vpn/amneziawg-windows-client): из его установщика .msi берётся
amneziawg.exe, а BypassHub ставит туннель как службу командой
`amneziawg.exe /installtunnelservice <файл.conf>` — так же, как это делает сам
клиент. Отдельно ставить AmneziaWG или AmneziaVPN не нужно.

В Linux туннель поднимает bypasshub-awg — ядро AmneziaWG из Android-версии
(Android/core/cmd/bypasshub-awg), встроенное в сборку BypassHub. Он работает в пространстве
пользователя, без модуля ядра и прав root, и открывает локальный SOCKS5; трафик в него
направляет sing-box (во всех режимах — и «Весь трафик», и «Системный прокси»).
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shutil
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import github, winutil
from .log import log

REPO = "amnezia-vpn/amneziawg-windows-client"
EXE_NAME = "amneziawg.exe"
TUNNEL_NAME = "BypassHub"                 # имя туннеля = имя сетевого адаптера
SERVICE_NAME = f"AmneziaWGTunnel${TUNNEL_NAME}"
START_TIMEOUT = 60                        # сколько ждать запуска службы туннеля, с
FALLBACK_METRIC = 9000
WINTUN_DLL = "wintun.dll"  # драйвер сетевого адаптера; служба загружает его из папки amneziawg.exe
LINUX_EXE = "bypasshub-awg"
LINUX_HINT = ("Не найден bypasshub-awg (AmneziaWG для Linux). Он входит в собранный BypassHub-linux-x86_64; "
              "при запуске из исходников соберите его: cd Android/core && go build -o "
              "~/.local/bin/bypasshub-awg ./cmd/bypasshub-awg")
LINUX_START_TIMEOUT = 15  # сколько ждать, пока bypasshub-awg откроет SOCKS5, с


def linux_engine() -> Optional[Path]:
    """bypasshub-awg: внутри сборки (assets/bin) или в PATH (запуск из исходников)."""
    from .paths import resource_path
    bundled = resource_path("bin/" + LINUX_EXE)
    if bundled.is_file():
        return bundled
    found = shutil.which(LINUX_EXE)
    return Path(found) if found else None


# ====================================================================== ключи

def _b64decode(text: str) -> bytes:
    compact = re.sub(r"\s+", "", text)
    compact += "=" * (-len(compact) % 4)
    try:
        return base64.urlsafe_b64decode(compact)
    except (binascii.Error, ValueError):
        return base64.b64decode(compact)


def decode_amnezia_key(key: str) -> Dict[str, Any]:
    """vpn://… → JSON AmneziaVPN. Формат Qt: base64url(4 байта длины + zlib) или просто JSON."""
    body = key.strip()
    if body.lower().startswith("vpn://"):
        body = body[6:]
    try:
        raw = _b64decode(body)
    except (binascii.Error, ValueError):
        raise ValueError("Ключ AmneziaVPN повреждён — скопируйте его целиком") from None
    for candidate in (raw[4:], raw):
        try:
            raw = zlib.decompress(candidate)
            break
        except zlib.error:
            continue
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ValueError("Ключ AmneziaVPN повреждён — скопируйте его целиком") from None
    if not isinstance(data, dict):
        raise ValueError("Неизвестный формат ключа AmneziaVPN")
    return data


def conf_from_amnezia_key(key: str) -> "AwgProfile":
    data = decode_amnezia_key(key)
    name = str(data.get("description") or data.get("hostName") or "AmneziaWG").strip()
    dns = [str(data.get(k) or "").strip() for k in ("dns1", "dns2")]
    for container in data.get("containers") or []:
        if not isinstance(container, dict):
            continue
        for proto, value in container.items():
            if not isinstance(value, dict) or "last_config" not in value:
                continue
            try:
                last = json.loads(value["last_config"]) if isinstance(value["last_config"], str) \
                    else value["last_config"]
            except ValueError:
                continue
            conf = (last or {}).get("config") if isinstance(last, dict) else None
            if not conf or "[Interface]" not in conf:
                continue
            if proto not in ("awg", "wireguard"):
                raise ValueError(f"В ключе протокол «{proto}» — BypassHub поддерживает AmneziaWG и VLESS")
            conf = _fill_placeholders(conf, dns)
            mtu = str(last.get("mtu") or "").strip()
            if mtu.isdigit() and not re.search(r"(?im)^\s*MTU\s*=", conf):
                conf = re.sub(r"(?im)^(\s*\[Interface\]\s*)$", rf"\1\nMTU = {mtu}", conf, count=1)
            return parse_conf(conf, name)
    if any(k in data for k in ("api_config", "auth_data", "api_key")):
        raise ValueError("Это ключ подписки Amnezia Premium — в нём нет настроек сервера, их выдаёт только "
                         "приложение AmneziaVPN. Возьмите там файл: сервер подписки → «Файлы конфигурации» → "
                         "страна → «Скачать файл конфигурации», и добавьте этот .conf сюда.")
    raise ValueError("В ключе нет настроек AmneziaWG. В AmneziaVPN откройте «Поделиться» и выберите "
                     "протокол AmneziaWG.")


def _fill_placeholders(conf: str, dns: List[str]) -> str:
    primary = dns[0] or "1.1.1.1"
    secondary = dns[1] or ""
    conf = conf.replace("$PRIMARY_DNS", primary).replace("$SECONDARY_DNS", secondary)
    # «DNS = 1.1.1.1, » без второго адреса
    return re.sub(r"(?im)^(\s*DNS\s*=.*?)[,\s]+$", r"\1", conf)


@dataclass
class AwgProfile:
    name: str
    conf: str
    endpoint: str = ""
    address: str = ""
    extras: List[str] = field(default_factory=list)  # параметры обфускации (Jc, S1, H1, …)

    @property
    def summary(self) -> str:
        return f"{self.endpoint} · AmneziaWG" + (f" · {self.address}" if self.address else "")


def _sections(conf: str) -> Dict[str, List[Dict[str, str]]]:
    result: Dict[str, List[Dict[str, str]]] = {}
    current: Optional[Dict[str, str]] = None
    for line in conf.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"\[(\w+)\]", line)
        if m:
            current = {}
            result.setdefault(m.group(1).lower(), []).append(current)
        elif "=" in line and current is not None:
            k, v = line.split("=", 1)
            current[k.strip().lower()] = v.strip()
    return result


def parse_conf(text: str, name: str = "") -> AwgProfile:
    conf = text.replace("\r\n", "\n").strip() + "\n"
    sec = _sections(conf)
    iface = (sec.get("interface") or [{}])[0]
    peers = sec.get("peer") or []
    if not iface.get("privatekey"):
        raise ValueError("В конфиге нет [Interface] с PrivateKey")
    if not peers or not peers[0].get("publickey") or not peers[0].get("endpoint"):
        raise ValueError("В конфиге нет [Peer] с PublicKey и Endpoint")
    extras = [k for k in ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4", "i1")
              if k in iface]
    endpoint = peers[0]["endpoint"]
    return AwgProfile(name=name.strip() or endpoint.rsplit(":", 1)[0], conf=conf, endpoint=endpoint,
                      address=iface.get("address", ""), extras=extras)


def endpoint_ips(profile: "AwgProfile") -> List[str]:
    """IP-адреса сервера (Endpoint может быть доменом) — они всегда идут мимо sing-box."""
    import socket
    host = profile.endpoint.rsplit(":", 1)[0].strip("[]")
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_DGRAM)
    except OSError as exc:
        raise RuntimeError(f"Не удалось узнать адрес сервера AmneziaWG «{host}»: {exc}") from None
    return sorted({i[4][0] for i in infos})


def looks_like_conf(text: str) -> bool:
    return "[interface]" in text.lower() and "[peer]" in text.lower()


def prepare_conf(conf: str, lan_access: bool = True, split: bool = False) -> str:
    """Конфиг для туннеля.

    lan_access: 0.0.0.0/0 заменяется двумя половинами — трафик по-прежнему весь идёт
    в VPN, но клиент не включает блокировку «мимо туннеля», и остаётся доступ
    к локальной сети (принтер, телефон для TG WS Proxy).
    split: раздельное туннелирование — туннель поднимается без своих маршрутов и DNS
    (Table = off), а что пускать в него, решает sing-box."""
    if split:
        lines = [ln for ln in conf.splitlines() if not re.match(r"(?i)\s*(DNS|Table)\s*=", ln)]
        out: List[str] = []
        for ln in lines:
            out.append(ln)
            if re.fullmatch(r"(?i)\s*\[Interface\]\s*", ln):
                out.append("Table = off")
        return "\n".join(out) + "\n"
    if not lan_access:
        return conf

    def fix(m: "re.Match[str]") -> str:
        nets = [n.strip() for n in m.group(2).split(",") if n.strip()]
        out: List[str] = []
        for n in nets:
            if n == "0.0.0.0/0":
                out += ["0.0.0.0/1", "128.0.0.0/1"]
            elif n == "::/0":
                out += ["::/1", "8000::/1"]
            else:
                out.append(n)
        return m.group(1) + ", ".join(out)
    return re.sub(r"(?im)^(\s*AllowedIPs\s*=\s*)(.*)$", fix, conf)


# ====================================================================== релизы клиента

def parse_socks_port(text: str) -> int:
    """Порт из первой строки bypasshub-awg «SOCKS5 127.0.0.1:<порт>» (0 — ещё не запустился)."""
    m = re.search(r"^SOCKS5 127\.0\.0\.1:(\d+)\s*$", text, re.MULTILINE)
    return int(m.group(1)) if m else 0


def asset_name(version: str) -> str:
    arch = winutil.machine_arch()
    name = "arm64" if "ARM64" in arch else ("amd64" if arch.endswith("64") else "x86")
    return f"amneziawg-{name}-{version}.msi"


def latest_release() -> github.Release:
    if winutil.IS_LINUX:  # в Linux AmneziaWG ставится пакетами системы
        raise RuntimeError(LINUX_HINT)
    return github.latest_release(REPO)


# ====================================================================== управление

@dataclass
class AwgStatus:
    installed: bool = False
    version: str = ""
    running: bool = False
    state: Optional[str] = None


_LOG_NOISE = re.compile(r"Routine: .*worker .*- (stopped|started)|Routine: (receive|sequential|handshake)", re.I)
_LOG_IMPORTANT = re.compile(r"error|fail|unable|cannot|can't|denied|exist|invalid|refus|not found|panic|"
                            r"ошибк|не удалось", re.I)


HANDSHAKE_TIMEOUT = 20  # сколько ждать ответа сервера после запуска туннеля, с

# Правило NRPT «все имена — через DNS туннеля». Без него Windows спрашивает адреса сайтов и у DNS
# провайдера (через основное подключение) и берёт тот ответ, что пришёл первым. Провайдер же отвечает
# адресами «под себя»: для заблокированных — подменёнными, для Instagram и др. — адресом кэш-сервера
# в своей сети, который недоступен с сервера VPN. Итог — VPN включён, а сайт не открывается.
DNS_RULE_COMMENT = "BypassHub AmneziaWG"
DEFAULT_DNS = "1.1.1.1"


def conf_dns_servers(conf: str) -> List[str]:
    """IP-адреса из строк «DNS = …» (там же бывают домены поиска — их пропускаем)."""
    import ipaddress
    out: List[str] = []
    for m in re.finditer(r"(?im)^\s*DNS\s*=\s*(.*)$", conf):
        for item in m.group(1).split(","):
            item = item.strip()
            try:
                ipaddress.ip_address(item)
            except ValueError:
                continue
            if item not in out:
                out.append(item)
    return out


def dns_rule_script(servers: List[str]) -> str:
    """PowerShell: убрать наше правило NRPT и, если даны серверы, поставить новое; сбросить кэш DNS
    (в нём могут остаться адреса, полученные от провайдера до включения VPN)."""
    parts = [f"Get-DnsClientNrptRule | Where-Object {{ $_.Comment -eq '{DNS_RULE_COMMENT}' }} | "
             "ForEach-Object { Remove-DnsClientNrptRule -Name $_.Name -Force }"]
    if servers:
        parts.append("Add-DnsClientNrptRule -Namespace '.' -NameServers " +
                     ",".join(f"'{s}'" for s in servers) + f" -Comment '{DNS_RULE_COMMENT}'")
    parts.append("Clear-DnsClientCache")
    return "; ".join(parts)


def _our_lines_since(dump: str, since: float):
    import datetime
    for ln in dump.splitlines():
        if TUNNEL_NAME not in ln:
            continue
        if since:
            try:
                if datetime.datetime.strptime(ln[:26], "%Y-%m-%d %H:%M:%S.%f").timestamp() < since - 2:
                    continue
            except ValueError:
                pass
        yield ln


def handshake_done(dump: str, since: float = 0) -> bool:
    """Сервер ответил на рукопожатие (строка журнала WireGuard/AmneziaWG «Received handshake response»)."""
    return any("handshake response" in ln.lower() for ln in _our_lines_since(dump, since))


def pick_log_lines(dump: str, since: float = 0, lines: int = 10) -> str:
    """Из журнала службы (amneziawg /dumplog) — строки нашего туннеля за эту попытку, без шума
    («worker stopped» и т.п. — следствие, а не причина); сначала строки с ошибками."""
    out = [ln for ln in _our_lines_since(dump, since) if ln.strip()]
    useful = [ln for ln in out if not _LOG_NOISE.search(ln)]
    important = [ln for ln in useful if _LOG_IMPORTANT.search(ln)]
    picked = important[-lines:] or useful[-lines:] or out[-lines:]
    return "\n".join(picked)


class AwgManager:
    def __init__(self, root: Path):
        self.root = root
        self.on_handshake: Optional[Callable[[bool], None]] = None  # итог проверки рукопожатия после запуска

    @property
    def exe(self) -> Path:
        return self.root / EXE_NAME

    @property
    def conf_file(self) -> Path:
        return self.root / f"{TUNNEL_NAME}.conf"

    @property
    def dns_marker(self) -> Path:
        """Есть файл — стоит наше правило DNS (нужно убрать при выключении, в том числе после сбоя)."""
        return self.root / "dns-rule"

    @property
    def version_file(self) -> Path:
        return self.root / "version.txt"

    @property
    def linux_exe(self) -> Path:
        return self.root / LINUX_EXE

    @property
    def linux_log(self) -> Path:
        return self.root / "awg.log"

    def is_installed(self) -> bool:
        if winutil.IS_LINUX:
            return linux_engine() is not None
        # без wintun.dll рядом служба туннеля сразу останавливается (так было в 1.3.0 до исправления)
        return self.exe.exists() and (self.root / WINTUN_DLL).exists()

    def local_version(self) -> str:
        if winutil.IS_LINUX:  # ядро встроено в BypassHub — его версия
            from . import __version__
            return __version__
        try:
            return self.version_file.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _linux_procs(self) -> List[winutil.ProcInfo]:
        return [p for p in winutil.find_processes(LINUX_EXE) if p.exe and winutil.same_path(p.exe, self.linux_exe)]

    def status(self) -> AwgStatus:
        if winutil.IS_LINUX:
            up = bool(self._linux_procs())
            return AwgStatus(installed=self.is_installed(), version=self.local_version(),
                             running=up, state="RUNNING" if up else None)
        state = winutil.service_state(SERVICE_NAME)
        return AwgStatus(installed=self.is_installed(), version=self.local_version(),
                         running=state in ("RUNNING", "START_PENDING"), state=state)

    def _start_linux(self, profile: AwgProfile) -> int:
        """Запускает bypasshub-awg от имени пользователя; возвращает порт его SOCKS5."""
        engine = linux_engine()
        if engine is None:
            raise RuntimeError(LINUX_HINT)
        self.stop()
        self.root.mkdir(parents=True, exist_ok=True)
        # своя копия в папке данных: путь не меняется между запусками (по нему находим процесс)
        if not self.linux_exe.exists() or self.linux_exe.read_bytes() != engine.read_bytes():
            tmp = self.linux_exe.with_name(LINUX_EXE + ".new")
            shutil.copyfile(engine, tmp)
            os.chmod(tmp, 0o755)
            os.replace(tmp, self.linux_exe)
        # маршруты и DNS туннеля не нужны: что пускать в него, решает sing-box
        self.conf_file.write_text(prepare_conf(profile.conf, lan_access=False, split=True), encoding="utf-8")
        os.chmod(self.conf_file, 0o600)  # в файле закрытый ключ
        log.info("Запуск AmneziaWG: %s (%s)", profile.name, profile.endpoint)
        logf = open(self.linux_log, "wb")
        try:
            proc = winutil.popen_hidden([str(self.linux_exe), str(self.conf_file)], cwd=self.root, stdout=logf,
                                        detached=True)
        finally:
            logf.close()
        deadline = time.monotonic() + LINUX_START_TIMEOUT
        while time.monotonic() < deadline:
            port = parse_socks_port(self._linux_log_text())
            if port:
                return port
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        winutil.kill_pid_tree(proc.pid)
        details = self._linux_log_text().strip()
        raise RuntimeError("AmneziaWG не запустился" + (f":\n{details[-1500:]}" if details else ""))

    def _linux_log_text(self) -> str:
        try:
            return self.linux_log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def socks_port(self) -> int:
        """Порт SOCKS5 запущенного bypasshub-awg (0 — не запущен)."""
        return parse_socks_port(self._linux_log_text()) if self._linux_procs() else 0

    def start(self, profile: AwgProfile, lan_access: bool = True, split: bool = False) -> int:
        """Windows — служба туннеля (возвращает 0); Linux — bypasshub-awg, возвращает порт SOCKS5."""
        if winutil.IS_LINUX:
            return self._start_linux(profile)
        if not self.is_installed():
            raise RuntimeError("Клиент AmneziaWG ещё не скачан")
        self.stop()
        self._cleanup_leftovers()
        self._wait_adapter_gone()
        self.root.mkdir(parents=True, exist_ok=True)
        # Файл читает служба SYSTEM; права на папку — как у всей папки BypassHub
        self.conf_file.write_text(prepare_conf(profile.conf, lan_access, split), encoding="utf-8")
        if profile.extras:  # только названия параметров, без значений
            log.info("AmneziaWG: параметры маскировки в конфиге: %s", ", ".join(k.upper() for k in profile.extras))
        for attempt in range(2):
            log.info("Запуск AmneziaWG: %s (%s)", profile.name, profile.endpoint)
            started = time.time()
            state = self._install_and_wait()
            if state == "RUNNING":
                self._manual_start()
                if split:
                    self._add_fallback_route()
                else:
                    self._force_tunnel_dns(profile.conf)
                import threading
                threading.Thread(target=self._watch_handshake, args=(started,), daemon=True,
                                 name="awg-handshake").start()
                return 0
            details = self.service_log_tail(since=started)
            self.stop()
            if attempt == 0 and state in (None, "STOPPED"):
                # служба сразу остановилась — чаще всего мешают остатки прежнего туннеля после сбоя
                # (процесс службы или сетевой адаптер «BypassHub»): убираем их и пробуем ещё раз
                log.warning("AmneziaWG: туннель сразу остановился — убираю остатки прежнего и пробую снова")
                self._cleanup_leftovers(remove_adapter=True)
                self._wait_adapter_gone()
                continue
            raise RuntimeError("Туннель AmneziaWG не запустился (служба: "
                               f"{state or 'нет'}). Если открыт AmneziaVPN, отключитесь в нём и "
                               "попробуйте снова." + (f"\n\nЖурнал AmneziaWG:\n{details}" if details else ""))
        return 0

    def _watch_handshake(self, started: float, timeout: float = HANDSHAKE_TIMEOUT) -> Optional[bool]:
        """Служба запущена — но ответил ли сервер? Без рукопожатия трафик через VPN не идёт
        (например, провайдер режет подключение к серверу). Пишем итог в журнал программы."""
        try:
            ok = self._check_handshake(started, timeout)
        except Exception as exc:  # проверка только для журнала — работу VPN она не трогает
            log.debug("AmneziaWG: проверка рукопожатия: %r", exc)
            return None
        cb = self.on_handshake
        if cb is not None and ok is not None:
            try:
                cb(ok)
            except Exception as exc:
                log.debug("AmneziaWG: on_handshake: %r", exc)
        return ok

    def _check_handshake(self, started: float, timeout: float) -> Optional[bool]:
        deadline = time.monotonic() + timeout
        dump = ""
        while time.monotonic() < deadline:
            time.sleep(2)
            if winutil.service_state(SERVICE_NAME) != "RUNNING":
                return None  # туннель уже выключили
            try:
                dump = winutil.run([str(self.exe), "/dumplog"], timeout=15, encoding="utf-8").stdout
            except Exception as exc:
                log.debug("amneziawg /dumplog: %r", exc)
                return None
            if handshake_done(dump, started):
                log.info("AmneziaWG: сервер ответил, туннель работает")
                return True
        log.warning("AmneziaWG: сервер не ответил на подключение за %d с — через VPN ничего не откроется. "
                    "Возможно, провайдер блокирует подключение к этому серверу.\n%s",
                    timeout, pick_log_lines(dump, started))
        return False

    def _install_and_wait(self) -> Optional[str]:
        """Ставит службу туннеля и ждёт, пока она запустится; возвращает её состояние."""
        res = winutil.run([str(self.exe), "/installtunnelservice", str(self.conf_file)], timeout=60,
                          encoding="utf-8")
        if res.returncode != 0:
            raise RuntimeError("AmneziaWG не запустился: " + ((res.stdout + res.stderr).strip() or
                                                              f"код {res.returncode}"))
        # служба создаёт сетевой адаптер Wintun; на части ПК это занимает десятки секунд
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            state = winutil.service_state(SERVICE_NAME)
            if state == "RUNNING" or state in (None, "STOPPED"):
                return state
            time.sleep(0.25)
        return winutil.service_state(SERVICE_NAME)

    def _cleanup_leftovers(self, remove_adapter: bool = False) -> None:
        """Остатки прежнего туннеля после сбоя, из-за которых новый не поднимается до перезагрузки:
        процессы нашего amneziawg.exe без службы (зависшая служба туннеля) и, если нужно, сетевой
        адаптер «BypassHub», оставшийся в системе."""
        if winutil.service_state(SERVICE_NAME) is not None:
            return
        for p in winutil.find_processes(EXE_NAME):
            if p.exe and winutil.same_path(p.exe, self.exe):
                log.warning("AmneziaWG: завершаю оставшийся процесс туннеля (PID %s)", p.pid)
                winutil.kill_pid_tree(p.pid)
        if remove_adapter:
            # адаптер Wintun нашего туннеля — только с именем BypassHub; другие подключения не трогаем
            script = (f"$a = Get-NetAdapter -Name '{TUNNEL_NAME}' -IncludeHidden -ErrorAction SilentlyContinue; "
                      "if ($a) { pnputil /remove-device $a.PnPDeviceID | Out-Null; 'removed' }")
            try:
                res = winutil.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                  timeout=60, encoding="utf-8")
                if "removed" in res.stdout:
                    log.warning("AmneziaWG: удалён оставшийся сетевой адаптер %s", TUNNEL_NAME)
            except Exception as exc:
                log.debug("AmneziaWG: удаление адаптера: %r", exc)

    @staticmethod
    def _wait_adapter_gone(timeout: float = 10) -> None:
        """Адаптер прежнего туннеля удаляется не сразу; пока он есть, новый с тем же именем
        создаётся очень долго (служба висит в START_PENDING на «Creating adapter»)."""
        try:
            import psutil
        except ImportError:
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if TUNNEL_NAME not in psutil.net_if_stats():
                    return
            except Exception:
                return
            time.sleep(0.25)
        log.warning("AmneziaWG: адаптер прежнего туннеля ещё не удалён")

    def service_log_tail(self, lines: int = 10, since: float = 0) -> str:
        """Строки журнала службы туннеля с причиной, если туннель не запустился."""
        try:
            res = winutil.run([str(self.exe), "/dumplog"], timeout=15, encoding="utf-8")
        except Exception as exc:
            log.debug("amneziawg /dumplog: %r", exc)
            return ""
        text = pick_log_lines(res.stdout, since, lines)
        if text:
            log.warning("Журнал AmneziaWG:\n%s", text)
        return text

    def _add_fallback_route(self) -> None:
        """Маршрут по умолчанию через туннель с самым низким приоритетом. Обычный трафик
        по нему не идёт (у основного подключения приоритет выше), но соединения,
        которые sing-box привязывает к адаптеру туннеля, получают маршрут."""
        cmd = ["netsh", "interface", "ipv4", "add", "route", "0.0.0.0/0", TUNNEL_NAME,
               f"metric={FALLBACK_METRIC}", "store=active"]
        for _ in range(20):  # адаптер появляется не сразу после запуска службы
            if winutil.run_logged(cmd, timeout=15) == 0:
                return
            time.sleep(0.25)
        log.warning("AmneziaWG: не удалось добавить маршрут через туннель")

    @staticmethod
    def _manual_start() -> None:
        """Клиент ставит службу туннеля с автозапуском — после перезагрузки она поднималась сама, без
        BypassHub (и без sing-box при раздельном туннелировании) и VPN «был включён, но не работал».
        Служба запускается только из BypassHub."""
        try:
            winutil.run_logged(["sc", "config", SERVICE_NAME, "start=", "demand"], timeout=15)
        except Exception as exc:
            log.debug("AmneziaWG: тип запуска службы: %r", exc)

    @staticmethod
    def _run_dns_script(script: str) -> bool:
        try:
            res = winutil.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              timeout=60, encoding="utf-8")
        except Exception as exc:
            log.debug("AmneziaWG: правило DNS: %r", exc)
            return False
        if res.returncode != 0:
            log.debug("AmneziaWG: правило DNS: код %s\n%s", res.returncode, (res.stdout + res.stderr).strip())
        return res.returncode == 0

    def _force_tunnel_dns(self, conf: str) -> None:
        servers = conf_dns_servers(conf) or [DEFAULT_DNS]
        try:
            self.dns_marker.write_text("1", encoding="utf-8")
        except OSError:
            pass
        if self._run_dns_script(dns_rule_script(servers)):
            log.info("AmneziaWG: адреса сайтов — только через DNS в туннеле (%s)", ", ".join(servers))
        else:
            log.warning("AmneziaWG: не удалось направить DNS в туннель — часть сайтов может не открываться")

    def restore_dns(self) -> None:
        """Убирает наше правило DNS, если оно осталось (VPN выключен или программа упала)."""
        if winutil.IS_LINUX or not self.dns_marker.exists():
            return
        if self._run_dns_script(dns_rule_script([])):
            self.dns_marker.unlink(missing_ok=True)
            log.info("AmneziaWG: DNS снова как в системе")

    def stop(self) -> None:
        if winutil.IS_LINUX:
            procs = self._linux_procs()
            for p in procs:
                winutil.kill_pid_tree(p.pid)
            if procs:
                log.info("AmneziaWG выключен")
            return
        if winutil.service_state(SERVICE_NAME) is None:
            self.restore_dns()
            return
        if self.exe.exists():
            winutil.run_logged([str(self.exe), "/uninstalltunnelservice", TUNNEL_NAME], timeout=60)
        for _ in range(40):
            if winutil.service_state(SERVICE_NAME) is None:
                break
            time.sleep(0.25)
        else:  # клиент не справился (служба зависла) — останавливаем и удаляем её сами
            winutil.service_stop_delete(SERVICE_NAME)
        self.restore_dns()
        log.info("AmneziaWG выключен")

    def install_release(self, release: github.Release, download_dir: Path,
                        progress: Optional[github.ProgressCb] = None) -> None:
        """Скачивает .msi и достаёт из него amneziawg.exe и wintun.dll (msiexec /a — распаковка без установки)."""
        if winutil.IS_LINUX:
            raise RuntimeError(LINUX_HINT)
        asset = release.asset(asset_name(release.version))
        msi = download_dir / asset.name
        github.download(asset.url, msi, progress, asset.sha256)
        extract = download_dir / "amneziawg_extract"
        shutil.rmtree(extract, ignore_errors=True)
        try:
            res = winutil.run(["msiexec", "/a", str(msi), "/qn", f"TARGETDIR={extract}"], timeout=180)
            found = next(iter(extract.rglob(EXE_NAME)), None) if extract.exists() else None
            if found is None:
                raise RuntimeError(f"не удалось распаковать {asset.name} (msiexec: код {res.returncode})")
            running = self.status().running
            if running:
                self.stop()
            files = [found] + [f for f in found.parent.iterdir()
                               if f.is_file() and f.suffix.lower() in (".dll", ".exe") and f != found]
            if not any(f.name.lower() == WINTUN_DLL for f in files):
                raise RuntimeError(f"в {asset.name} нет {WINTUN_DLL}")
            self.root.mkdir(parents=True, exist_ok=True)
            for src in files:
                dest = self.root / src.name.lower()
                for _ in range(10):
                    try:
                        shutil.copy2(src, dest)
                        break
                    except OSError:
                        time.sleep(0.5)
                else:
                    raise RuntimeError(f"не удалось заменить {src.name} — файл занят")
        finally:
            msi.unlink(missing_ok=True)
            shutil.rmtree(extract, ignore_errors=True)
        self.version_file.write_text(release.version, encoding="utf-8")
        log.info("AmneziaWG %s установлен (%s)", release.version, asset.name)
        if running and self.conf_file.exists():
            winutil.run_logged([str(self.exe), "/installtunnelservice", str(self.conf_file)], timeout=60)
