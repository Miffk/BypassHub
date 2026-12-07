"""Окно на HTML: pywebview (в Windows — встроенный движок Edge WebView2), трей, горячие клавиши,
запуск и обновления."""
from __future__ import annotations

import re
import threading
import time
from typing import Any, List

from .. import APP_NAME, winutil
from ..core import Core
from ..i18n import tr
from ..log import log
from ..paths import resource_path
from .controller import WebApp


class Api:
    """То, что страница может вызвать: window.pywebview.api.boot() / poll(страница) / act(…)."""

    def __init__(self, app: WebApp):
        self._app = app

    def boot(self):
        if not getattr(self._app, "_booted", False):
            self._app._booted = True
            log.info("Страница окна загрузилась")
        return self._app.boot()

    def poll(self, page):
        return self._app.poll(str(page or "home"))

    def act(self, page, action, value=None):
        return self._app.act(str(page or "home"), str(action or ""), value)


def file_filter(text: str) -> str:
    """Фильтр окна выбора файла для pywebview: «Описание (*.ext;*.ext)».

    pywebview принимает в описании только буквы, цифры и пробелы — «/», точки, скобки и прочее он отвергает
    («is not a valid file filter»), и окно выбора файла не открывается. Здесь же подставляется перевод.
    """
    m = re.match(r"^(.*?)\s*\((\*[^()]*)\)$", tr(text))
    if not m:
        return text
    desc = re.sub(r"\s+", " ", re.sub(r"[^\w ]+", " ", m.group(1))).strip() or "Files"
    return f"{desc} ({m.group(2).replace(' ', '')})"


class _TrayHome:
    """Для трея (bypasshub/tray.py): то, что он вызывает у главной страницы окна."""

    def __init__(self, app: "WindowApp"):
        self.app = app

    def toggle_zapret_from_tray(self):
        if "zapret" not in self.app.busy:
            self.app.toggle("zapret")

    def toggle_tg_from_tray(self):
        if "tg" not in self.app.busy:
            self.app.toggle("tg")

    def toggle_vpn_from_tray(self):
        if "vpn" not in self.app.busy:
            self.app.toggle("vpn")

    def profiles(self):
        """[(id, название, включён)] — для подменю «Профиль»."""
        from .. import profiles
        active = self.app.core.settings.get("profiles", "active")
        return [(p["id"], p["name"], p["id"] == active) for p in profiles.items(self.app.core.settings)]

    def apply_profile(self, pid: str):
        from .pages.profiles import _apply
        res = _apply(self.app, pid)
        if res.get("error"):
            self.app.alert(res["error"], "Профиль", "error")

    def open_in_telegram(self):
        from .pages.home import _tg_open
        res = _tg_open(self.app, None)
        if res.get("info"):
            self.app.alert(res["info"], "TG WS Proxy")
            self.app.show_window()


class WindowApp(WebApp):
    def __init__(self, core: Core, start_minimized: bool = False):
        super().__init__(core)
        self.start_minimized = start_minimized
        self.window: Any = None
        self.tray: Any = None
        self.hotkeys: Any = None
        self.pages_for_tray = {"home": ("", _TrayHome(self))}
        self._quitting = False
        self._tray_state = None

    def call_ui(self, fn):
        try:
            fn()
        except Exception as exc:
            log.error("Ошибка в интерфейсе: %s", exc)

    # ------------------------------------------------------------------ окно
    def show_window(self) -> None:
        if self.window is None:
            return
        self.shown = True
        try:
            self.window.show()
            self.window.restore()
        except Exception as exc:
            log.debug("show: %r", exc)
        self.refresh()

    def hide_window(self) -> None:
        self.shown = False
        try:
            self.window.hide()
        except Exception as exc:
            log.debug("hide: %r", exc)

    def _on_resized(self, width: int, height: int) -> None:
        """Размер окна — чтобы в следующий раз открыться таким же (свёрнутое и меньше минимума не запоминаем)."""
        if width >= MIN_SIZE[0] and height >= MIN_SIZE[1]:
            self._size = [int(width), int(height)]

    def _save_size(self) -> None:
        size = getattr(self, "_size", None)
        if size and size != self.core.settings.get("app", "window_size"):
            self.core.settings.set("app", "window_size", size)

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._save_size()
        log.info("Выход из BypassHub")
        self.stop()
        try:
            self.core.shutdown()
        except Exception as exc:
            log.error("Выход: %s", exc)
        if self.hotkeys is not None:
            self.hotkeys.stop()
        if self.tray is not None:
            self.tray.stop()
        try:
            self.window.destroy()
        except Exception:
            pass

    quit_app = quit

    def _on_closing(self):
        """Кнопка «закрыть»: в трей (если включено и трей есть) — иначе выход."""
        if self._quitting:
            return True
        if self.core.settings.get("app", "close_to_tray") and self.tray is not None:
            self._save_size()
            threading.Thread(target=self.hide_window, daemon=True).start()
            return False
        threading.Thread(target=self.quit, daemon=True).start()
        return False

    def notify(self, text: str) -> None:
        if self.tray is not None:
            self.tray.notify(text)
        else:
            log.info("%s", text)

    # ------------------------------------------------------------------ системное
    def clipboard_set(self, value: str) -> None:
        from . import clip
        clip.set_text(value)

    def clipboard_get(self) -> str:
        from . import clip
        return clip.get_text()

    def pick_files(self, title: str, kinds: str = "", many: bool = False) -> List[str]:
        import webview
        types = tuple(file_filter(t) for t in (kinds, "Все файлы (*.*)") if t)
        try:
            res = self.window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=many, file_types=types)
        except Exception as exc:
            log.error("Выбор файла: %s", exc)
            return []
        return list(res or [])

    def save_file(self, title: str, name: str) -> str:
        import webview
        try:
            res = self.window.create_file_dialog(webview.FileDialog.SAVE, save_filename=name,
                                                 file_types=(file_filter("Настройки BypassHub (*.json)"),))
        except Exception as exc:
            log.error("Сохранение файла: %s", exc)
            return ""
        if not res:
            return ""
        return res if isinstance(res, str) else res[0]

    def apply_hotkeys(self) -> List[str]:
        if self.hotkeys is None:
            return []
        h = self.core.settings.data["hotkeys"]
        return self.hotkeys.apply(bool(h.get("enabled")), dict(h.get("bindings") or {}))

    def _on_hotkey(self, action: str) -> None:
        home = _TrayHome(self)
        if action == "toggle_zapret":
            home.toggle_zapret_from_tray()
        elif action == "toggle_tg":
            home.toggle_tg_from_tray()
        elif action == "toggle_vpn":
            home.toggle_vpn_from_tray()
        elif action == "show_window":
            self.hide_window() if self.shown and self.tray is not None else self.show_window()
        elif action == "check_services":
            self.check_services()
            if not self.shown:
                self.show_window()

    def on_status(self, zs, ts, vs) -> None:
        state = (zs.running, ts.running, vs.active)
        if self.tray is not None and state != self._tray_state:
            self._tray_state = state
            self.tray.update(*state)

    # ------------------------------------------------------------------ запуск
    def _startup(self) -> None:
        core = self.core
        core.cleanup()
        try:
            core.restore_state()
        except Exception as exc:
            log.error("Восстановление состояния: %s", exc)
        self.refresh()
        if core.settings.get("updates", "check_on_start") or not core.zapret.is_installed() or not core.tg.is_installed():
            self.run_updates()
        self._refresh_subs()
        threading.Thread(target=self._timers, daemon=True, name="web-timers").start()

    def _refresh_subs(self) -> None:
        if not self.core.settings.get("vpn", "subscriptions"):
            return
        try:
            self.core.vpn_refresh_subscriptions(only_due=True)
        except Exception as exc:
            log.debug("Подписки VPN: %r", exc)

    def _timers(self) -> None:
        from ..hotkeys import ACTIONS
        last_minute = time.monotonic()
        while not self._closing:
            time.sleep(0.7)
            # другая копия BypassHub попросила показать окно, или пришло действие (BypassHub --action …)
            flag = self.core.paths.show_flag
            if flag.exists():
                try:
                    flag.unlink()
                except OSError:
                    pass
                self.show_window()
            for action in ACTIONS:
                f = self.core.paths.action_flag(action)
                if f.exists():
                    try:
                        f.unlink()
                    except OSError:
                        continue
                    self._on_hotkey(action)
            if time.monotonic() - last_minute >= 60:
                last_minute = time.monotonic()
                self._refresh_subs()
                hours = float(self.core.settings.get("updates", "interval_hours") or 0)
                last = float(self.core.settings.get("updates", "last_check") or 0)
                if hours > 0 and time.time() - last >= hours * 3600:
                    self.run_updates(background=True)

    def _started(self) -> None:
        """Окно создано: тёмный заголовок, трей, горячие клавиши, фон."""
        self._dark_titlebar()
        self.start()
        threading.Thread(target=self._startup, daemon=True, name="web-startup").start()

    def _dark_titlebar(self) -> None:
        if not winutil.IS_WINDOWS:
            return
        try:
            import ctypes
            hwnd = self.window.native.Handle.ToInt32()
            dark = ctypes.c_int(1 if self.theme()["mode"] == "dark" else 0)
            for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (новые и старые сборки Windows 10)
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), 4) == 0:
                    break
        except Exception as exc:
            log.debug("тёмный заголовок: %r", exc)


def run(core: Core, start_minimized: bool = False) -> int:
    """Окно на HTML. Исключение (нет движка WebView2, не загрузился pywebview) — запуск откатится
    на окно Qt (main.py)."""
    import webview
    gui = "edgechromium" if winutil.IS_WINDOWS else "qt"
    app = WindowApp(core, start_minimized)
    if gui == "qt":
        # QtWebEngine: окно и трей — в одном приложении Qt; закрытое окно прячется в трей, а не завершает программу
        import os
        os.environ.setdefault("QT_API", "pyside6")
        if winutil.is_admin():
            # движок Chromium не запускается от root со своей песочницей
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
                                                        + " --no-sandbox").strip()
        from PySide6 import QtWebEngineWidgets  # noqa: F401 — до создания QApplication
        from PySide6.QtCore import QCoreApplication, Qt
        from PySide6.QtWidgets import QApplication
        if QApplication.instance() is None:
            QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        qapp = QApplication.instance() or QApplication([APP_NAME])
        qapp.setApplicationName(APP_NAME)
        qapp.setDesktopFileName("bypasshub")
        qapp.setQuitOnLastWindowClosed(False)
    try:
        if gui == "qt":
            app.tray = _QtTray(app)
        else:
            from ..tray import Tray
            app.tray = Tray(_TrayAdapter(app))
            app.tray.start()
    except Exception as exc:
        log.warning("Иконка в трее недоступна: %r", exc)
        app.tray = None
    try:
        from ..hotkeys import HotkeyManager
        app.hotkeys = HotkeyManager(app._on_hotkey)
        app.apply_hotkeys()
    except Exception as exc:
        log.debug("горячие клавиши: %r", exc)
    index = resource_path("bypasshub/webui/index.html")
    if not index.exists():
        index = resource_path("webui/index.html")
    hidden = bool(start_minimized and app.tray is not None)
    app.shown = not hidden
    bg = "#f2f2f6" if app.theme()["mode"] == "light" else "#07080b"
    width, height = initial_size(core.settings.get("app", "window_size"), _screen_size(webview, gui))
    app._size = [width, height]
    app.window = webview.create_window(APP_NAME, url=index.as_uri(), js_api=Api(app), width=width, height=height,
                                       min_size=MIN_SIZE, hidden=hidden, background_color=bg, text_select=False)
    app.window.events.closing += app._on_closing
    try:
        app.window.events.resized += app._on_resized
    except Exception as exc:
        log.debug("размер окна: %r", exc)
    log.info("Интерфейс: HTML (pywebview %s, %s)", _pywebview_version(), gui)
    storage = core.paths.root / "webview"
    try:
        webview.start(app._started, gui=gui, private_mode=False, storage_path=str(storage), debug=False,
                      icon=str(resource_path("assets/icon.ico")))
    except Exception:
        # окно не открылось (например, нет движка WebView2) — убираем трей и горячие клавиши,
        # main.py откроет прежнее окно
        if app.hotkeys is not None:
            app.hotkeys.stop()
        if app.tray is not None:
            app.tray.stop()
        app.stop()
        raise
    app.quit()
    return 0


def tray_icon(zapret_on: bool, tg_on: bool, vpn_on: bool):
    """Значок трея Qt со статусной точкой — тот же рисунок, что у трея Windows (Pillow)."""
    from PIL.ImageQt import ImageQt
    from PySide6.QtGui import QIcon, QPixmap
    from ..tray import make_icon
    return QIcon(QPixmap.fromImage(ImageQt(make_icon(zapret_on, tg_on, vpn_on))))


class _QtTray:
    """Трей для Linux (окно на QtWebEngine): QSystemTrayIcon в потоке окна; обновления состояния
    приходят из других потоков — через сигнал."""

    def __init__(self, app: WindowApp):
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon
        if not QSystemTrayIcon.isSystemTrayAvailable():
            raise RuntimeError("трей недоступен")

        class Bridge(QObject):
            state = Signal(bool, bool, bool)
            message = Signal(str)
        self._tray_icon = tray_icon
        self.bridge = Bridge()
        self.icon = QSystemTrayIcon(tray_icon(False, False, False))
        self.icon.setToolTip(APP_NAME)
        home = _TrayHome(app)
        bg = lambda fn: (lambda *_: threading.Thread(target=fn, daemon=True).start())  # noqa: E731
        menu = QMenu()
        menu.addAction(tr("Открыть BypassHub"), bg(app.show_window))
        menu.addSeparator()
        self.actions = {}
        for key, text, fn in (("zapret", "Zapret", home.toggle_zapret_from_tray),
                              ("tg", "TG WS Proxy", home.toggle_tg_from_tray),
                              ("vpn", "VPN", home.toggle_vpn_from_tray)):
            act = QAction(text, menu)
            act.setCheckable(True)
            act.triggered.connect(bg(fn))
            menu.addAction(act)
            self.actions[key] = act
        menu.addAction(tr("Открыть прокси в Telegram"), bg(home.open_in_telegram))
        prof_menu = menu.addMenu(tr("Профиль"))

        def fill_profiles():
            prof_menu.clear()
            for pid, name, on in home.profiles():
                act = prof_menu.addAction(name, bg(lambda pid=pid: home.apply_profile(pid)))
                act.setCheckable(True)
                act.setChecked(on)
        prof_menu.aboutToShow.connect(fill_profiles)
        menu.addSeparator()
        menu.addAction(tr("Починить интернет"), bg(app.repair))
        menu.addAction(tr("Проверить обновления"), bg(app.run_updates))
        menu.addAction(tr("Выход"), bg(app.quit))
        self.menu = menu
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(lambda reason: bg(app.show_window)() if reason in (
            QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick) else None)
        self.bridge.state.connect(self._apply)
        self.bridge.message.connect(lambda text: self.icon.showMessage(APP_NAME, text))
        self.icon.show()

    def _apply(self, z: bool, t: bool, v: bool) -> None:
        self.icon.setIcon(self._tray_icon(z, t, v))
        self.icon.setToolTip("\n".join([APP_NAME] + [f"{n}: {tr('вкл') if on else tr('выкл')}" for n, on in (
            ("Zapret", z), ("TG Proxy", t), ("VPN", v))]))
        for key, on in zip(("zapret", "tg", "vpn"), (z, t, v)):
            self.actions[key].setChecked(on)

    def start(self) -> None:
        pass

    def update(self, z: bool, t: bool, v: bool = False) -> None:
        self.bridge.state.emit(bool(z), bool(t), bool(v))

    def notify(self, text: str) -> None:
        self.bridge.message.emit(text)

    def stop(self) -> None:
        try:
            self.bridge.state.disconnect()
        except Exception:
            pass


class _TrayAdapter:
    """tray.Tray обращается к окну Qt (app.pages["home"][1], call_ui, show_window…) — даём то же."""

    def __init__(self, app: WindowApp):
        self._app = app
        self.pages = app.pages_for_tray

    def call_ui(self, fn):
        threading.Thread(target=lambda: self._app.call_ui(fn), daemon=True).start()

    def show_window(self):
        self._app.show_window()

    def run_updates(self, force_install: bool = False, background: bool = False):
        self._app.run_updates(force_install, background)

    def repair_network(self):
        self._app.repair()

    def quit_app(self):
        self._app.quit()


def _pywebview_version() -> str:
    try:
        from importlib.metadata import version
        return version("pywebview")
    except Exception:
        return "?"


# ---------------------------------------------------------------------- размер окна
DEFAULT_SIZE = (1260, 900)   # всё на главной видно сразу, без прокрутки
MIN_SIZE = (980, 660)


def initial_size(saved, screen):
    """Размер окна при запуске: как при прошлом закрытии, иначе DEFAULT_SIZE — но не больше экрана
    (место под панель задач и заголовок окна оставляем)."""
    try:
        w, h = (int(saved[0]), int(saved[1])) if saved and len(saved) == 2 else DEFAULT_SIZE
    except (TypeError, ValueError):
        w, h = DEFAULT_SIZE
    if screen:
        sw, sh = screen
        w = min(w, int(sw * 0.94))
        h = min(h, int(sh * 0.9))
    return max(MIN_SIZE[0], w), max(MIN_SIZE[1], h)


def _screen_size(webview, gui):
    """Рабочая область главного экрана (в тех же единицах, что и размер окна); None — не удалось узнать."""
    try:
        if gui == "qt":
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            screen = app.primaryScreen() if app else None
            if screen is None:
                return None
            geo = screen.availableGeometry()
            return geo.width(), geo.height()
        if winutil.IS_WINDOWS:
            # рабочая область (экран без панели задач) и масштаб Windows: размер окна pywebview задаётся
            # в «логических» точках (при масштабе 150% окно 1260×900 занимает 1890×1350 точек экрана)
            import ctypes
            from ctypes import wintypes
            rect = wintypes.RECT()
            if not ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
                return None
            hdc = ctypes.windll.user32.GetDC(0)
            try:
                dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88) or 96  # LOGPIXELSX
            finally:
                ctypes.windll.user32.ReleaseDC(0, hdc)
            scale = dpi / 96.0
            return int((rect.right - rect.left) / scale), int((rect.bottom - rect.top) / scale)
    except Exception as exc:
        log.debug("размер экрана: %r", exc)
    return None
