# -*- mode: python ; coding: utf-8 -*-
# Сборка BypassHub для Linux одним файлом: python -m PyInstaller --noconfirm linux.spec
#
# Окно — QtWebEngine (браузерный движок Qt). PyInstaller по зависимостям Qt тянет почти весь Qt
# (3D, графики, мультимедиа, QML-модули, все языки) — окну это не нужно. Здесь оставляем только
# библиотеки Qt, без которых не работают окно, трей и движок страницы (по NEEDED в самих .so),
# и переводы только русские и английские: сборка становится в разы меньше.
import os
import re
import shutil
import subprocess

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

NAME = "BypassHub-linux-x86_64"
QT_PY = ["QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtWebChannel", "QtWebEngineCore", "QtWebEngineWidgets",
         "QtPrintSupport", "QtOpenGL", "QtOpenGLWidgets", "QtPositioning", "QtQml", "QtQuick", "QtQuickWidgets",
         "QtDBus"]
QT_PLUGINS = ("platforms", "platforminputcontexts", "platformthemes", "imageformats", "iconengines",
              "xcbglintegrations", "egldeviceintegrations", "wayland-decoration-client",
              "wayland-graphics-integration-client", "wayland-shell-integration", "tls", "networkinformation",
              "generic", "printsupport")      # остальные плагины Qt (3D, мультимедиа, QML…) окну не нужны
QT_PLUGIN_FILES_DROP = ("libqgtk3.so",)     # тема GTK тянет весь GTK — окно рисует себя само
QT_RESOURCES_DROP = ("qtwebengine_devtools_resources.pak",)   # инструменты разработчика браузера
LANGS = ("_ru.qm", "_en.qm")
WEB_LOCALES = ("ru.pak", "en-US.pak")

datas = [("assets", "assets"), ("bypasshub/webui", "bypasshub/webui")]
binaries = [("bypasshub-awg", "bin")] if os.path.exists("bypasshub-awg") else []
hiddenimports = [f"PySide6.{m}" for m in QT_PY] + [f"qtpy.{m}" for m in QT_PY[:7]]
d, b, h = collect_all("webview")
datas += d
binaries += b
hiddenimports += h
datas += collect_data_files("certifi")
for pkg in ("httpx", "httpcore", "anyio", "h2"):
    hiddenimports += collect_submodules(pkg)

a = Analysis(
    ["main.py"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "_tkinter", "gi", "webview.platforms.gtk", "webview.platforms.cocoa",
              "webview.platforms.winforms", "webview.platforms.edgechromium", "webview.platforms.mshtml",
              "webview.platforms.android", "webview.platforms.cef"]
             + [f"PySide6.Qt{m}" for m in ("3DCore", "3DRender", "3DInput", "3DLogic", "3DAnimation", "3DExtras",
                                           "Charts", "DataVisualization", "Graphs", "Multimedia",
                                           "MultimediaWidgets", "Bluetooth", "Nfc", "Sensors", "SerialPort",
                                           "SerialBus", "TextToSpeech", "SpatialAudio", "Location", "RemoteObjects",
                                           "Scxml", "StateMachine", "HttpServer", "WebSockets", "Designer", "Help",
                                           "UiTools", "Sql", "Test", "Quick3D", "Pdf", "PdfWidgets", "Svg",
                                           "SvgWidgets", "Concurrent", "Xml")],
    noarchive=False,
)


def _plugin_ok(rel):
    parts = rel.split("/")
    return len(parts) >= 3 and parts[1] in QT_PLUGINS and parts[-1] not in QT_PLUGIN_FILES_DROP


def _pyside_module_ok(dest):
    """PySide6/QtXxx.abi3.so — только модули, которые нужны окну."""
    base = os.path.basename(dest)
    return not (base.startswith("Qt") and ".abi3." in base) or base.split(".")[0] in QT_PY


def _qt_rel(dest):
    """Путь внутри PySide6/Qt (или None)."""
    dest = dest.replace("\\", "/")
    return dest.split("PySide6/Qt/", 1)[1] if "PySide6/Qt/" in dest else None


def _needed(path):
    try:
        out = subprocess.run(["readelf", "-d", path], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return []
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", out)


def _keep_qt_libs(entries):
    """Имена библиотек Qt, которые реально нужны: замыкание NEEDED от модулей Python, плагинов и
    QtWebEngineProcess, которые остаются."""
    if not shutil.which("readelf"):
        return None
    by_name = {}
    roots = []
    for dest, src, _ in entries:
        rel = _qt_rel(dest)
        base = os.path.basename(dest)
        if rel is not None and rel.startswith("lib/"):
            by_name[base] = src
        elif rel is not None and (rel.startswith("libexec/") or (rel.startswith("plugins/") and _plugin_ok(rel))):
            roots.append(src)
        elif rel is None and dest.replace("\\", "/").startswith("PySide6/") and ".so" in base \
                and _pyside_module_ok(dest):  # модули PySide6 (не QML-модули из Qt/qml — те не нужны)
            roots.append(src)
    keep, todo = set(), list(roots)
    while todo:
        for lib in _needed(todo.pop()):
            if lib in by_name and lib not in keep:
                keep.add(lib)
                todo.append(by_name[lib])
    return keep


def _slim(entries, keep_libs):
    out = []
    for dest, src, kind in entries:
        rel = _qt_rel(dest)
        base = os.path.basename(dest)
        if dest.replace("\\", "/").startswith("PySide6/") and rel is None and not _pyside_module_ok(dest):
            continue
        if rel is not None:
            if rel.startswith("qml/"):
                continue
            if rel.startswith("plugins/") and not _plugin_ok(rel):
                continue
            if rel.startswith("resources/") and base in QT_RESOURCES_DROP:
                continue
            if rel.startswith("lib/") and keep_libs is not None and base.startswith("lib") and base not in keep_libs:
                continue
            if rel.startswith("translations/qtwebengine_locales/"):
                if base not in WEB_LOCALES:
                    continue
            elif rel.startswith("translations/") and not base.endswith(LANGS):
                continue
        out.append((dest, src, kind))
    return out


GTK_LIBS = ("libgtk-3.", "libgdk-3.", "libatk-1.", "libatk-bridge-2.", "libatspi.", "libcairo-gobject.",
            "libepoxy.", "libgdk_pixbuf-2.", "libpangocairo-1.", "libXi.", "libXcursor.", "libXinerama.",
            "libwayland-cursor.", "libcloudproviders.", "libtracker-sparql")


def _drop_unused_gtk(entries):
    """GTK попадал в сборку из-за темы GTK для Qt (её нет) — убираем, если остальным он не нужен."""
    if not shutil.which("readelf"):
        return entries
    cand = {os.path.basename(d): src for d, src, _ in entries if "/" not in d and d.startswith(GTK_LIBS)}
    need, todo = set(), [src for d, src, k in entries if d not in cand and k in ("BINARY", "EXTENSION")]
    while todo:
        for lib in _needed(todo.pop()):
            if lib in cand and lib not in need:
                need.add(lib)
                todo.append(cand[lib])
    return [e for e in entries if not (e[0] in cand and e[0] not in need)]


keep = _keep_qt_libs(list(a.binaries) + list(a.datas))
before = len(a.binaries) + len(a.datas)
a.binaries = _slim(a.binaries, keep)
a.datas = _slim(a.datas, keep)
a.binaries = _drop_unused_gtk(a.binaries)
print(f"linux.spec: убрано лишнего Qt — {before - len(a.binaries) - len(a.datas)} файлов"
      + ("" if keep is not None else " (без readelf — библиотеки Qt не отбирались)"))

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=NAME,
    debug=False,
    strip=False,
    upx=False,
    console=False,
)
