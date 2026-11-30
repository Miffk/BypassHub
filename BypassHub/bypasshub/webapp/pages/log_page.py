"""Журнал: события программы, zapret и прокси."""
from __future__ import annotations

from ... import winutil
from ...log import memory_handler
from .. import ui

MAX_LINES = 2000


def build(app):
    lines = list(memory_handler.lines)[-MAX_LINES:]
    cleared = app.page_state["log"].get("cleared")
    if cleared is not None:  # после «Очистить» — только строки, пришедшие позже
        new = max(0, memory_handler.total - cleared)
        lines = lines[len(lines) - new:] if new else []
    return ui.page("Журнал", [{"type": "log", "text": "\n".join(lines)}], "События программы, zapret и прокси",
                   actions=[ui.button("open", "Открыть файл лога", icon="folder"),
                            ui.button("winws", "Лог nfqws" if winutil.IS_LINUX else "Лог winws.exe"),
                            ui.button("proxy", "Лог прокси"), ui.button("clear", "Очистить")])


def _open(path):
    def fn(app, _):
        if path(app).exists():
            winutil.open_path(path(app))
            return {}
        return ui.info("Этот лог ещё не создан.")
    return fn


def _clear(app, _):
    app.page_state["log"]["cleared"] = memory_handler.total


ACTIONS = {"open": _open(lambda app: app.core.paths.log_file), "winws": _open(lambda app: app.core.paths.winws_log),
           "proxy": _open(lambda app: app.core.tg.log_file), "clear": _clear}
