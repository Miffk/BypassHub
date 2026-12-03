"""Сверхстрогий режим (режим разработчика): интернет закрыт, даже когда BypassHub полностью закрыт.

Обычный строгий kill switch работает, пока открыт BypassHub. Сверхстрогий оставляет в системе
постоянную блокировку, которая действует и после выхода из BypassHub, и после перезагрузки:

- Windows — постоянные фильтры WFP (Windows Filtering Platform). Их держит сама служба Windows
  «Модуль базовой фильтрации» (BFE), поэтому они работают без BypassHub и сразу после включения компьютера.
- Linux — таблица nftables, которую при загрузке ставит служба systemd bypasshub-lockdown, а при
  закрытии BypassHub — его помощник с правами root.

Без BypassHub пропускаются только localhost, локальная сеть и сам BypassHub (чтобы он мог
обновиться). Пока BypassHub открыт, постоянная блокировка «отодвинута» (Windows — разрешающим
фильтром в динамическом сеансе, который исчезает вместе с программой, даже аварийно; Linux —
таблица снята, а помощник ставит её обратно, когда окно закрывается), а интернет закрывает
строгий kill switch: без VPN — ничего, с VPN — только через VPN.

Снять блокировку без окна: `BypassHub.exe --unlock-internet` (Linux: `BypassHub-linux-x86_64 --unlock-internet`).
"""
from __future__ import annotations

import sys
import threading
import uuid
from pathlib import Path
from typing import Any, List, Optional

from . import winutil
from .killswitch import LAN_V4, LAN_V6, _split_ips
from .log import log

INTRO = ("Интернет закрыт, даже когда BypassHub полностью закрыт, и сразу после включения компьютера: без BypassHub "
         "работают только локальная сеть и сам BypassHub. Пока BypassHub открыт, действует строгий kill switch: "
         "без VPN интернета нет, с VPN — только через VPN.")
DETAILS = ("Блокировку держит система (Windows — фильтры «Модуля базовой фильтрации», Linux — служба systemd "
           "bypasshub-lockdown), поэтому она работает и без BypassHub. Выключается только здесь. Если BypassHub "
           "удалён или не запускается, снять блокировку можно командой «{cmd} --unlock-internet» "
           "(от имени администратора).")

# ---------------------------------------------------------------------- Linux (nftables + systemd)
NFT_TABLE = "bypasshub_lockdown"
LINUX_UNIT = "bypasshub-lockdown.service"


def linux_conf() -> Path:
    from . import linux
    return linux.ETC_DIR / "lockdown.nft"


def nft_rules() -> str:
    """Таблица сверхстрогого режима; файл можно загружать повторно (сначала удаляет прежнюю)."""
    return "\n".join([
        f"table inet {NFT_TABLE}",
        f"delete table inet {NFT_TABLE}",
        f"table inet {NFT_TABLE} {{",
        "  chain out {",
        "    type filter hook output priority filter - 20; policy accept;",
        '    oifname "lo" accept',
        "    ip daddr { " + ", ".join(LAN_V4) + " } accept",
        "    ip6 daddr { " + ", ".join(LAN_V6) + " } accept",
        "    meta l4proto tcp reject with tcp reset",
        "    reject",
        "  }",
        "}",
    ]) + "\n"


def linux_unit(nft: str) -> str:
    conf = linux_conf()
    return "\n".join([
        "# BypassHub: создано автоматически (сверхстрогий режим). Выключить: BypassHub → Настройки → "
        "Режим разработчика, или BypassHub-linux-x86_64 --unlock-internet.",
        "[Unit]",
        "Description=BypassHub: сверхстрогий режим — без BypassHub нет интернета",
        "DefaultDependencies=no",
        "After=local-fs.target nftables.service",
        "Before=network-pre.target",
        "Wants=network-pre.target",
        "",
        "[Service]",
        "Type=oneshot",
        "RemainAfterExit=yes",
        f"ExecStart={nft} -f {conf}",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])


def _linux_install() -> None:
    from . import linux
    nft = linux.which("nft")
    if not nft:
        raise RuntimeError("Для сверхстрогого режима нужен nftables: установите пакет nftables (sudo pacman -S nftables)")
    h = linux.helper()
    h.call("write_file", path=str(linux_conf()), text=nft_rules(), mode=0o644)
    h.call("write_file", path=str(linux.UNIT_DIR / LINUX_UNIT), text=linux_unit(nft))
    h.run(["systemctl", "daemon-reload"])
    res = h.run(["systemctl", "enable", LINUX_UNIT], timeout=60)
    if res["rc"] != 0:
        raise RuntimeError("служба bypasshub-lockdown не включилась: " + (res["out"].strip() or f"код {res['rc']}"))


def _linux_remove() -> None:
    from . import linux
    h = linux.helper()
    h.run(["systemctl", "disable", LINUX_UNIT], timeout=60)
    h.call("remove_file", path=str(linux.UNIT_DIR / LINUX_UNIT))
    h.call("remove_file", path=str(linux_conf()))
    h.run(["systemctl", "daemon-reload"])
    h.run(["nft", "delete", "table", "inet", NFT_TABLE])


def _linux_open() -> None:
    """BypassHub открыт: снимаем таблицу (помощник вернёт её, когда окно закроется)."""
    from . import linux
    linux.helper().run(["nft", "delete", "table", "inet", NFT_TABLE])


def linux_relock_command() -> Optional[List[str]]:
    """Чем помощник (root) возвращает блокировку, когда BypassHub закрывается; None — режим выключен."""
    conf = linux_conf()
    return ["nft", "-f", str(conf)] if conf.is_file() else None


# ---------------------------------------------------------------------- Windows (постоянные фильтры WFP)
SUBLAYER_KEY = "5b0e9f3a-7c2d-4e61-9a8b-1f4d2c6e8a17"
_NS = uuid.UUID("0c7f6a52-3b1e-4d9a-8e25-6f1b9d4c3a70")
_FILTERS = ("localhost", "BypassHub", "локальная сеть", "всё остальное")
FWPM_FILTER_FLAG_PERSISTENT = 0x1
FWPM_SUBLAYER_FLAG_PERSISTENT = 0x1
FWP_E_FILTER_NOT_FOUND = 0x80320003
FWP_E_SUBLAYER_NOT_FOUND = 0x80320007
FWP_E_ALREADY_EXISTS = 0x80320009
FWP_E_IN_USE = 0x8032000A        # на подуровень ещё ссылаются фильтры другого сеанса


def _key(name: str, layer: str) -> str:
    return str(uuid.uuid5(_NS, f"{name}|{layer}"))


def _win_layers():
    from . import killswitch as K
    return (K.LAYER_CONNECT_V4, K.LAYER_CONNECT_V6)


def _win_delete(w: Any) -> None:
    """Убрать наши постоянные фильтры и подуровень (в уже начатой транзакции)."""
    from . import killswitch as K
    for layer in _win_layers():
        for name in _FILTERS:
            code = w._fw.FwpmFilterDeleteByKey0(w.handle, ctypes_ref(K.GUID.of(_key(name, layer))))
            if code and (code & 0xFFFFFFFF) != FWP_E_FILTER_NOT_FOUND:
                K._check(code, f"удалить фильтр «{name}»")
    code = w._fw.FwpmSubLayerDeleteByKey0(w.handle, ctypes_ref(K.GUID.of(SUBLAYER_KEY)))
    code &= 0xFFFFFFFF
    if code == FWP_E_IN_USE:
        # в подуровне ещё разрешение «BypassHub открыт» другой копии (например, --unlock-internet при открытом
        # окне): блокирующих фильтров уже нет, а пустой подуровень ничего не закрывает — уберётся в следующий раз
        log.debug("сверхстрогий режим: подуровень WFP ещё занят — оставляю пустым")
    elif code and code != FWP_E_SUBLAYER_NOT_FOUND:
        K._check(code, "удалить подуровень WFP")


def ctypes_ref(obj: Any) -> Any:
    import ctypes
    return ctypes.byref(obj)


def _win_install(exe: Path) -> None:
    from . import killswitch as K
    w = K._Wfp("BypassHub: сверхстрогий режим", dynamic=False)
    try:
        K._check(w._fw.FwpmTransactionBegin0(w.handle, 0), "начать транзакцию WFP")
        try:
            _win_delete(w)
            sub = K.GUID.of(SUBLAYER_KEY)
            sl = K.FWPM_SUBLAYER0()
            sl.subLayerKey = sub
            sl.displayData.name = "BypassHub: сверхстрогий режим"
            sl.flags = FWPM_SUBLAYER_FLAG_PERSISTENT
            sl.weight = 0xFFFE
            code = w._fw.FwpmSubLayerAdd0(w.handle, ctypes_ref(sl), None)
            if (code & 0xFFFFFFFF) != FWP_E_ALREADY_EXISTS:  # остался пустым (см. _win_delete) — используем его
                K._check(code, "подуровень WFP")
            lan4, lan6 = _split_ips(LAN_V4 + LAN_V6)
            loop = w._cond(K.COND_FLAGS, K.FWP_MATCH_FLAGS_ALL_SET, K.FWP_UINT32,
                           uint32=K.FWP_CONDITION_FLAG_IS_LOOPBACK)
            me = w._app(exe) if exe.exists() else None
            for layer, lan, v in ((K.LAYER_CONNECT_V4, lan4, w._v4), (K.LAYER_CONNECT_V6, lan6, w._v6)):
                flt = FWPM_FILTER_FLAG_PERSISTENT
                # вес 15 — у разрешения «BypassHub открыт» (динамический сеанс, см. open_runtime)
                w._filter(sub, layer, "localhost", 14, True, [loop], key=_key("localhost", layer), flags=flt)
                if me is not None:
                    w._filter(sub, layer, "BypassHub", 13, True, [me], key=_key("BypassHub", layer), flags=flt)
                w._filter(sub, layer, "локальная сеть", 12, True, [v(K.COND_REMOTE_ADDR, n) for n in lan],
                          key=_key("локальная сеть", layer), flags=flt)
                w._filter(sub, layer, "всё остальное", 0, False, [], key=_key("всё остальное", layer), flags=flt)
            K._check(w._fw.FwpmTransactionCommit0(w.handle), "применить фильтры WFP")
        except Exception:
            w._fw.FwpmTransactionAbort0(w.handle)
            raise
    finally:
        w.done()
        w.close()


def _win_remove() -> None:
    from . import killswitch as K
    w = K._Wfp("BypassHub: сверхстрогий режим", dynamic=False)
    try:
        K._check(w._fw.FwpmTransactionBegin0(w.handle, 0), "начать транзакцию WFP")
        try:
            _win_delete(w)
            K._check(w._fw.FwpmTransactionCommit0(w.handle), "применить изменения WFP")
        except Exception:
            w._fw.FwpmTransactionAbort0(w.handle)
            raise
    finally:
        w.close()


def _win_installed() -> bool:
    from . import killswitch as K
    import ctypes
    w = K._Wfp("BypassHub: проверка", dynamic=True)
    try:
        ptr = ctypes.c_void_p()
        code = w._fw.FwpmSubLayerGetByKey0(w.handle, ctypes_ref(K.GUID.of(SUBLAYER_KEY)), ctypes_ref(ptr))
        if code == 0 and ptr:
            w._fw.FwpmFreeMemory0(ctypes_ref(ptr))
            return True
        return False
    finally:
        w.close()


class _RuntimePermit:
    """Пока BypassHub открыт: разрешающий фильтр в подуровне сверхстрогого режима, в динамическом
    сеансе — Windows убирает его сама, как только BypassHub завершится (даже аварийно)."""

    def __init__(self) -> None:
        from . import killswitch as K
        w = K._Wfp("BypassHub: открыт (сверхстрогий режим)", dynamic=True)
        try:
            K._check(w._fw.FwpmTransactionBegin0(w.handle, 0), "начать транзакцию WFP")
            try:
                sub = K.GUID.of(SUBLAYER_KEY)
                for layer in _win_layers():
                    w._filter(sub, layer, "BypassHub открыт", 15, True, [])
                K._check(w._fw.FwpmTransactionCommit0(w.handle), "применить фильтры WFP")
            except Exception:
                w._fw.FwpmTransactionAbort0(w.handle)
                raise
        except Exception:
            w.close()
            raise
        finally:
            w.done()
        self._wfp = w

    def close(self) -> None:
        self._wfp.close()


# ---------------------------------------------------------------------- общее

_lock = threading.Lock()
_runtime: Optional[_RuntimePermit] = None


def supported() -> bool:
    return winutil.IS_WINDOWS or winutil.IS_LINUX


def self_exe() -> Path:
    return Path(sys.executable)


def unlock_command() -> str:
    return "BypassHub.exe" if winutil.IS_WINDOWS else "BypassHub-linux-x86_64"


def installed() -> bool:
    """Стоит ли блокировка в системе."""
    if winutil.IS_WINDOWS:
        try:
            return _win_installed()
        except Exception as exc:
            log.debug("сверхстрогий режим: проверка %r", exc)
            return False
    if winutil.IS_LINUX:
        return linux_conf().is_file()
    return False


def install(exe: Optional[Path] = None) -> None:
    """Поставить (или обновить) постоянную блокировку и сразу «отодвинуть» её — BypassHub открыт."""
    with _lock:
        if winutil.IS_WINDOWS:
            _close_runtime()  # своё разрешение ссылается на подуровень — иначе его не пересоздать
            _win_install(exe or self_exe())
        elif winutil.IS_LINUX:
            _linux_install()
        else:
            raise RuntimeError("Сверхстрогий режим на этой системе не поддерживается")
    open_runtime()


def ensure() -> None:
    """Запуск BypassHub при включённом режиме: блокировка на месте (Windows — обновляем, путь к BypassHub
    мог измениться) и не мешает, пока он открыт."""
    if winutil.IS_LINUX:
        from . import linux
        if linux_conf().is_file() and (linux.UNIT_DIR / LINUX_UNIT).is_file():
            open_runtime()
            return
    install()


def open_runtime() -> None:
    """BypassHub запущен: постоянная блокировка не мешает (интернет закрывает строгий kill switch)."""
    global _runtime
    with _lock:
        if winutil.IS_WINDOWS:
            if _runtime is None:
                _runtime = _RuntimePermit()
        elif winutil.IS_LINUX:
            _linux_open()


def _close_runtime() -> None:
    global _runtime
    if _runtime is not None:
        _runtime.close()
        _runtime = None


def remove() -> None:
    """Убрать блокировку совсем."""
    global _runtime
    with _lock:
        if winutil.IS_WINDOWS:
            _close_runtime()  # сначала своё разрешение: пока оно в подуровне, Windows не даст его удалить
            _win_remove()
        elif winutil.IS_LINUX:
            _linux_remove()
