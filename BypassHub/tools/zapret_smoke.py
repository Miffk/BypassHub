"""Проверка в сборке (Windows и Linux): zapret, который скачал собранный BypassHub, запускается с аргументами,
которые BypassHub собрал из его стратегий. Нужна, когда у zapret меняется формат стратегий (как в 2.0):
winws/winws2 с неверными параметрами сразу завершается с ошибкой.

Запуск: python tools/zapret_smoke.py <папка данных BypassHub>   (с правами администратора — WinDivert;
в Linux — от root: nfqws/nfqws2 подключается к очереди NFQUEUE)
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bypasshub.zapret import ZapretManager  # noqa: E402

STRATEGIES = ("general.bat", "general (ALT).bat", "general (ALT9).bat", "general (FAKE TLS AUTO).bat")


DLL_INIT_FAILED = 0xC0000142  # Windows не смог загрузить программу (не ответ winws на параметры)


def run(zm: ZapretManager, strategy: str, seconds: float = 4.0, retry: bool = True) -> str:
    from bypasshub import winutil
    if winutil.IS_LINUX:
        import os
        argv = zm.linux_launch(strategy)[0]
        if os.environ.get("SUDO_UID"):  # как в программе: движок работает от имени пользователя, а не root
            argv = [f"--uid={os.environ['SUDO_UID']}:{os.environ.get('SUDO_GID', os.environ['SUDO_UID'])}"
                    if a.startswith("--uid=") else a for a in argv]
    else:
        argv = [str(zm.winws)] + zm.build_args(strategy)
    log = zm.root.parent / "zapret-smoke.log"
    with open(log, "wb") as out:
        proc = subprocess.Popen(argv, cwd=str(zm.bin), stdout=out, stderr=subprocess.STDOUT)
    time.sleep(seconds)
    alive = proc.poll() is None
    if alive:
        proc.kill()
        proc.wait(10)
    time.sleep(1.5)  # перед следующим запуском — пусть Windows и WinDivert отпустят прежний
    text = log.read_text(encoding="utf-8", errors="replace")
    if not alive and retry and (proc.returncode & 0xFFFFFFFF) == DLL_INIT_FAILED and not text.strip():
        print(f"  {strategy}: Windows не загрузил {zm.winws.name} (0xC0000142) — ещё раз")
        return run(zm, strategy, seconds, retry=False)
    if not alive:
        raise SystemExit(f"{zm.winws.name} с «{strategy}» завершился сразу (код {proc.returncode}):\n{text[-3000:]}")
    return text


def main() -> int:
    for stream in (sys.stdout, sys.stderr):  # консоль Windows в CI — не UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    data = Path(sys.argv[1])
    zm = ZapretManager(data / "zapret", data / "logs" / "winws.log")
    if not zm.is_installed():  # exe не успел скачать — ставим последний релиз тем же кодом BypassHub
        from bypasshub.core import Core
        from bypasshub.paths import Paths
        core = Core(Paths(data))
        info = core.check_zapret()
        if info.release is None:
            print(f"::error::не удалось узнать последнюю версию zapret: {info.error}")
            return 1
        core._install_zapret(info.release, None)
        zm = core.zapret
    print(f"zapret {zm.local_version()}, движок {zm.winws.name}, стратегий: {len(zm.strategies())}")
    for name in zm.strategies():
        zm.build_args(name)  # все стратегии разбираются без ошибок
    modes = [None]
    if zm.v2:
        modes = ["ws-fake", "ws-disorder", "disabled"]
    for mode in modes:
        if mode:
            zm.set_youtube_ws_mode(mode)
        for strategy in STRATEGIES:
            if (zm.root / strategy).exists():
                run(zm, strategy)
                print(f"ok: {strategy}" + (f" (YouTube WS: {mode})" if mode else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
