"""Проверка в сборке (Windows): zapret, который скачал собранный BypassHub, запускается с аргументами,
которые BypassHub собрал из его стратегий. Нужна, когда у zapret меняется формат стратегий (как в 2.0):
winws/winws2 с неверными параметрами сразу завершается с ошибкой.

Запуск: python tools/zapret_smoke.py <папка данных BypassHub>   (с правами администратора — WinDivert)
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bypasshub.zapret import ZapretManager  # noqa: E402

STRATEGIES = ("general.bat", "general (ALT).bat", "general (ALT9).bat", "general (FAKE TLS AUTO).bat")


def run(zm: ZapretManager, strategy: str, seconds: float = 4.0) -> str:
    args = zm.build_args(strategy)
    log = zm.root.parent / "zapret-smoke.log"
    with open(log, "wb") as out:
        proc = subprocess.Popen([str(zm.winws)] + args, cwd=str(zm.bin), stdout=out, stderr=subprocess.STDOUT)
    time.sleep(seconds)
    alive = proc.poll() is None
    if alive:
        proc.kill()
        proc.wait(10)
    text = log.read_text(encoding="utf-8", errors="replace")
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
        modes = ["ws-disorder", "disabled", "ws-fake"]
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
