"""Слежение за сетевыми ресурсами Windows: какая программа держит тысячи соединений.

Если какая-то программа открывает соединения и не закрывает их, у Windows кончаются сетевые
ресурсы («system lacked sufficient buffer space») — пропадает интернет у всех программ, и помогает
только перезагрузка. Раз в несколько минут считаем соединения по программам и, если какая-то
перешла разумный предел, пишем её имя в журнал — заранее, пока интернет ещё работает.
"""
from __future__ import annotations

import collections
import threading
import time
from typing import Dict, List, Optional, Tuple

from .log import log

PERIOD = 300            # с: как часто считать
WARN_PROCESS = 3000     # соединений у одной программы — уже ненормально
WARN_TOTAL = 12000      # всего в системе
REPEAT = 3600           # с: про одну и ту же программу — не чаще раза в час

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None


def snapshot() -> Tuple[int, List[Tuple[int, str, int]]]:
    """(всего соединений, [(pid, имя, соединений)] — самые «тяжёлые» первыми)."""
    if psutil is None:
        return 0, []
    counts: Dict[int, int] = collections.Counter()
    total = 0
    for c in psutil.net_connections(kind="inet"):
        total += 1
        if c.pid:
            counts[c.pid] += 1
    top = []
    for pid, n in counts.most_common(5):
        try:
            name = psutil.Process(pid).name()
        except Exception:
            name = f"pid {pid}"
        top.append((pid, name, n))
    return total, top


class NetWatch:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._warned: Dict[str, float] = {}
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if psutil is None or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="netwatch")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def check(self) -> List[str]:
        """Проверить сейчас; вернуть предупреждения, которые записаны в журнал."""
        try:
            total, top = snapshot()
        except Exception as exc:
            log.debug("сетевые соединения: %r", exc)
            return []
        out: List[str] = []
        now = time.time()
        for _pid, name, n in top:
            if n >= WARN_PROCESS and now - self._warned.get(name, 0) > REPEAT:
                self._warned[name] = now
                out.append(f"{name} держит {n} сетевых соединений — если так продолжится, у Windows кончатся сетевые "
                           "ресурсы и интернет пропадёт до перезагрузки. Перезапустите эту программу.")
        if total >= WARN_TOTAL and now - self._warned.get("", 0) > REPEAT:
            self._warned[""] = now
            names = ", ".join(f"{name} ({n})" for _pid, name, n in top)
            out.append(f"В системе {total} сетевых соединений — больше всего у: {names}.")
        for text in out:
            log.warning(text)
        return out

    def _loop(self) -> None:
        while not self._stop.wait(PERIOD):
            self.check()
