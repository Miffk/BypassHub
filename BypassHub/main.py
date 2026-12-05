"""BypassHub — точка входа."""
from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

from bypasshub import APP_NAME, __version__, winutil
from bypasshub.hotkeys import ACTIONS
from bypasshub.log import log, setup_logging
from bypasshub.paths import Paths


def _wait_for_exit(pid: int, timeout: float = 30.0) -> None:
    import time
    try:
        import psutil
    except ImportError:
        time.sleep(5)
        return
    deadline = time.time() + timeout
    while time.time() < deadline and psutil.pid_exists(pid):
        time.sleep(0.3)


def _linux_setup(paths: Paths) -> None:
    """Linux: папка данных для помощника с правами root и ярлык в меню приложений."""
    from bypasshub import linux
    linux.set_data_root(paths.root)
    try:
        import io
        from PIL import Image
        from bypasshub.paths import resource_path
        buf = io.BytesIO()
        with Image.open(resource_path("assets/icon.ico")) as img:
            img.size = max(img.ico.sizes())  # самый крупный значок из .ico
            img.convert("RGBA").save(buf, "PNG")
        icon = buf.getvalue()
    except Exception as exc:
        log.debug("значок для меню: %r", exc)
        icon = None
    linux.install_menu_entry(icon)


def _unlock_internet(paths: Paths) -> int:
    """--unlock-internet: убрать блокировку сверхстрогого режима, даже если окно BypassHub не открывается."""
    from bypasshub import lockdown
    from bypasshub.settings import Settings
    setup_logging(paths.log_file)
    try:
        lockdown.remove()
        settings = Settings(paths.settings)
        settings.set("vpn", "lockdown", False)
    except Exception as exc:
        log.error("Сверхстрогий режим не снят: %s", exc)
        text = f"Не удалось снять блокировку: {exc}"
        print(text, file=sys.stderr)
        winutil.message_box(text, APP_NAME, error=True)
        return 1
    log.info("Сверхстрогий режим выключен командой --unlock-internet")
    text = "Блокировка сверхстрогого режима снята — интернет снова работает и без BypassHub."
    print(text)
    winutil.message_box(text, APP_NAME)
    return 0


def main() -> int:
    from bypasshub import tgrun
    if len(sys.argv) > 2 and sys.argv[1] == tgrun.FLAG:  # Linux: tg-ws-proxy без окна (см. tgrun.py)
        winutil.restore_library_path()
        args = sys.argv[3:]
        return tgrun.run(sys.argv[2], args[1:] if args[:1] == ["--"] else args)
    ap = argparse.ArgumentParser(prog=APP_NAME)
    ap.add_argument("--minimized", action="store_true", help="запуск свёрнутым в трей")
    ap.add_argument("--data-dir", type=Path, default=None,
                    help="папка данных (по умолчанию C:\\ProgramData\\BypassHub, в Linux ~/.local/share/BypassHub)")
    ap.add_argument("--wait-pid", type=int, default=0, help=argparse.SUPPRESS)  # после самообновления
    # прежние окна (Tk и Qt) убраны в 2.0: ключи принимаются, чтобы старые ярлыки не ломали запуск
    ap.add_argument("--classic-ui", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--qt-ui", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--action", choices=sorted(ACTIONS), default=None,
                    help="передать запущенному BypassHub действие (для своих горячих клавиш в Linux)")
    ap.add_argument("--root-helper", metavar="DATA_DIR", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--unlock-internet", action="store_true",
                    help="снять блокировку сверхстрогого режима (интернет без BypassHub)")
    args = ap.parse_args()

    winutil.restore_library_path()  # Linux: дочерним программам — системные библиотеки, а не наши
    if args.root_helper:  # помощник с правами root (Linux, запускается через pkexec)
        from bypasshub import linux
        return linux.serve(args.root_helper)

    if args.wait_pid:
        _wait_for_exit(args.wait_pid)

    if winutil.IS_WINDOWS and not winutil.is_admin():
        # zapret (WinDivert), службы и hosts требуют прав администратора
        if not winutil.relaunch_as_admin():
            winutil.message_box("Для работы zapret нужны права администратора.", APP_NAME, error=True)
        return 0

    paths = Paths(args.data_dir)
    paths.ensure()

    if args.unlock_internet:
        return _unlock_internet(paths)

    if args.action:  # уже запущенная копия (или эта, после запуска) выполнит действие
        paths.action_flag(args.action).touch()
    if not winutil.acquire_single_instance(lock_file=paths.lock_file):
        if not args.action:
            paths.show_flag.touch()  # попросить уже запущенную копию показать окно
        return 0

    setup_logging(paths.log_file)
    # у exe без консоли sys.stderr/stdout = None: любая запись туда (например,
    # предупреждение библиотеки) иначе ломает обработчик событий окна
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(paths.logs / "console.log", "a", encoding="utf-8", buffering=1))
    log.info("%s %s запущен, данные: %s", APP_NAME, __version__, paths.root)
    if winutil.IS_LINUX:
        _linux_setup(paths)
    minimized_by_action = bool(args.action) and args.action != "show_window"

    from bypasshub.core import Core

    core = Core(paths)
    minimized = args.minimized or minimized_by_action or bool(core.settings.get("app", "start_minimized"))
    # окно на HTML: Windows — движок Edge WebView2, Linux — QtWebEngine
    try:
        from bypasshub.webapp.window import run as run_web
        return run_web(core, start_minimized=minimized)
    except Exception as exc:
        log.error("Окно не запустилось: %r\n%s", exc, traceback.format_exc())
        _window_failed(exc)
        return 1


WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"  # установщик Microsoft Edge WebView2


def _window_failed(exc: BaseException) -> None:
    """Окно не открылось. В Windows почти всегда — нет компонента Edge WebView2 (бывает на урезанных сборках
    Windows 10): предлагаем поставить его."""
    if winutil.IS_WINDOWS:
        ask = ("Не удалось открыть окно BypassHub: в Windows нет компонента Microsoft Edge WebView2 (или он "
               "повреждён).\n\nОткрыть страницу загрузки WebView2? Установите его и запустите BypassHub снова.\n\n"
               f"Подробности: {exc}")
        if winutil.message_box(ask, APP_NAME, error=True, yes_no=True):
            winutil.open_url(WEBVIEW2_URL)
        return
    winutil.message_box("Не удалось открыть окно BypassHub. Нужны библиотеки QtWebEngine (PySide6-WebEngine) — "
                        f"подробности в журнале.\n\n{exc}", APP_NAME, error=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        text = traceback.format_exc()
        try:
            log.critical(text)
        except Exception:
            pass
        winutil.message_box(f"Непредвиденная ошибка:\n\n{text}", APP_NAME, error=True)
        sys.exit(1)
