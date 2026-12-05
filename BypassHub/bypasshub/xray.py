"""Xray — для ключей, которых нет в sing-box: транспорт XHTTP и шифрование VLESS (mlkem…).

Такие серверы обслуживает Xray: у каждого свой вход SOCKS5 на 127.0.0.1, а sing-box (TUN, правила, kill
switch, группа «Авто») ходит к ним как к обычным исходящим SOCKS. Xray скачивается с GitHub (XTLS/Xray-core)
при первом подключении к такому серверу и проверяется по контрольной сумме SHA-256.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import github, winutil
from .log import log

REPO = "XTLS/Xray-core"
EXE_NAME = "xray" if winutil.IS_LINUX else "xray.exe"
START_TIMEOUT = 5.0


def asset_name() -> str:
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if winutil.IS_LINUX:
        return "Xray-linux-arm64-v8a.zip" if arm else "Xray-linux-64.zip"
    return "Xray-windows-arm64-v8a.zip" if arm else "Xray-windows-64.zip"


def outbound(key: Any, tag: str) -> Dict[str, Any]:
    """Исходящее Xray для сервера из ключа (vpn.VlessKey)."""
    if key.protocol == "trojan":
        ob: Dict[str, Any] = {"protocol": "trojan", "tag": tag, "settings": {"servers": [
            {"address": key.server, "port": key.port, "password": key.uuid}]}}
    else:
        user: Dict[str, Any] = {"id": key.uuid, "encryption": key.encryption or "none"}
        if key.flow:
            user["flow"] = key.flow
        ob = {"protocol": "vless", "tag": tag, "settings": {"vnext": [
            {"address": key.server, "port": key.port, "users": [user]}]}}
    net = {"tcp": "raw"}.get(key.transport, key.transport)
    if net not in ("raw", "ws", "grpc", "httpupgrade", "xhttp"):
        raise ValueError(f"Транспорт «{key.transport}» для этого ключа не поддерживается")
    st: Dict[str, Any] = {"network": net, "security": key.security}
    fp = key.fingerprint or "chrome"
    if key.security == "reality":
        st["realitySettings"] = {"serverName": key.sni, "fingerprint": fp, "publicKey": key.public_key,
                                 "shortId": key.short_id, "spiderX": key.spider_x or ""}
    elif key.security == "tls":
        tls: Dict[str, Any] = {"serverName": key.sni or key.server, "fingerprint": fp}
        if key.alpn:
            tls["alpn"] = key.alpn
        if key.insecure:
            tls["allowInsecure"] = True
        st["tlsSettings"] = tls
    if net == "xhttp":
        x: Dict[str, Any] = {"path": key.path or "/", "mode": key.xhttp_mode or "auto"}
        if key.host:
            x["host"] = key.host
        if key.extra:
            x["extra"] = json.loads(key.extra)
        st["xhttpSettings"] = x
    elif net == "ws":
        st["wsSettings"] = {"path": key.path or "/", **({"headers": {"Host": key.host}} if key.host else {})}
    elif net == "grpc":
        st["grpcSettings"] = {"serviceName": key.service_name}
    elif net == "httpupgrade":
        st["httpupgradeSettings"] = {"path": key.path or "/", **({"host": key.host} if key.host else {})}
    ob["streamSettings"] = st
    return ob


def build_config(keys: List[Any]) -> Dict[str, Any]:
    """Свой вход SOCKS5 (127.0.0.1:key.local_port) для каждого сервера — и правило «вход i → сервер i»."""
    inbounds, outbounds, rules = [], [], []
    for i, key in enumerate(keys):
        inbounds.append({"tag": f"in{i}", "listen": "127.0.0.1", "port": key.local_port, "protocol": "socks",
                         "settings": {"auth": "noauth", "udp": True}})
        outbounds.append(outbound(key, f"out{i}"))
        rules.append({"type": "field", "inboundTag": [f"in{i}"], "outboundTag": f"out{i}"})
    outbounds.append({"protocol": "blackhole", "tag": "block"})
    return {"log": {"loglevel": "warning", "access": "none"}, "inbounds": inbounds, "outbounds": outbounds,
            "routing": {"domainStrategy": "AsIs", "rules": rules}}


def dgst_sha256(text: str) -> Optional[str]:
    """Из файла .dgst релиза Xray: строка «SHA2-256= <hex>»."""
    m = re.search(r"SHA2-256\s*=\s*([0-9a-fA-F]{64})", text)
    return m.group(1).lower() if m else None


class XrayManager:
    def __init__(self, root: Path, log_file: Path):
        self.root = root
        self.log_file = log_file
        self._proc = None

    @property
    def exe(self) -> Path:
        return self.root / EXE_NAME

    @property
    def config_file(self) -> Path:
        return self.root / "config.json"

    @property
    def version_file(self) -> Path:
        return self.root / "version.txt"

    def is_installed(self) -> bool:
        return self.exe.exists()

    def local_version(self) -> str:
        try:
            return self.version_file.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _own(self) -> List[winutil.ProcInfo]:
        return [p for p in winutil.find_processes(EXE_NAME) if p.exe and winutil.same_path(p.exe, self.exe)]

    def running(self) -> bool:
        return bool(self._own())

    # ---------------------------------------------------------- установка
    def install_release(self, release: github.Release, download_dir: Path,
                        progress: Optional[github.ProgressCb] = None) -> None:
        asset = release.asset(asset_name())
        sha = asset.sha256
        if not sha:  # API GitHub недоступен — сумма из файла .dgst того же релиза
            sha = dgst_sha256(github.fetch_text(release.asset(asset.name + ".dgst").url))
        if not sha:
            raise RuntimeError("Не удалось получить контрольную сумму Xray — скачивание отменено")
        zip_path = download_dir / asset.name
        github.download(asset.url, zip_path, progress, sha)
        self.root.mkdir(parents=True, exist_ok=True)
        new = self.root / (EXE_NAME + ".new")
        try:
            with zipfile.ZipFile(zip_path) as zf:
                member = next((n for n in zf.namelist() if n.lower() == EXE_NAME), None)
                if member is None:
                    raise IOError(f"в архиве {asset.name} нет {EXE_NAME}")
                with zf.open(member) as src, open(new, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            if winutil.IS_LINUX:
                os.chmod(new, 0o755)
        finally:
            zip_path.unlink(missing_ok=True)
        was_running = self.running()
        self.stop()
        new.replace(self.exe)
        self.version_file.write_text(release.version, encoding="utf-8")
        log.info("Xray %s установлен", release.version)
        if was_running and self.config_file.exists():
            self._launch()

    # ---------------------------------------------------------- запуск
    def start(self, keys: List[Any]) -> None:
        """Запустить Xray для серверов keys (у каждого должен быть local_port)."""
        if not self.is_installed():
            raise RuntimeError("Xray ещё не скачан")
        self.stop()
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.config_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(build_config(keys), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.config_file)
        poll = self._launch()
        deadline = time.time() + START_TIMEOUT
        while time.time() < deadline:
            time.sleep(0.2)
            if poll() is not None:
                raise RuntimeError(f"Xray завершился сразу после запуска.\n{self.read_log_tail()}")
            if all(winutil.port_listening(k.local_port) for k in keys):
                log.info("Xray запущен: серверов %d", len(keys))
                return
        self.stop()
        raise RuntimeError(f"Xray не открыл свои порты за {START_TIMEOUT:.0f} с.\n{self.read_log_tail()}")

    def _launch(self):
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        logf = open(self.log_file, "ab")
        try:
            self._proc = winutil.popen_hidden([str(self.exe), "run", "-c", str(self.config_file)], cwd=self.root,
                                              stdout=logf)
        finally:
            logf.close()
        return self._proc.poll

    def stop(self) -> None:
        for p in self._own():
            winutil.kill_pid_tree(p.pid)
        self._proc = None

    def read_log_tail(self, n: int = 12) -> str:
        try:
            return "\n".join(self.log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
        except OSError:
            return ""


def latest_release() -> github.Release:
    return github.latest_release(REPO)
