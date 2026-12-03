"""zapret 2.x (Flowseal 2.0+): winws2.exe, стратегии на Lua, YouTube WS; в Linux — остаёмся на 1.x."""
import pytest

from bypasshub import github, winutil, zapret
from bypasshub.zapret import ZapretManager

# сокращённая general.bat из zapret 2.0.0: пустые строки внутри команды «^», папка %LUA%
GENERAL_V2 = r'''@echo off
chcp 65001 > nul
cd /d "%~dp0"
call service.bat status_zapret
call service.bat load_youtube_ws
echo:

set "BIN=%~dp0bin\"
set "LISTS=%~dp0lists\"
set "LUA=%~dp0lua\"
cd /d %BIN%

start "zapret: %~n0" /min "%BIN%winws2.exe" --wf-tcp-out=80,443,%GameFilterTCP% --wf-udp-out=443,%GameFilterUDP% %YoutubeWSOptions% ^

--lua-init=@"%LUA%blobs.lua" ^
--lua-init=@"%LUA%zapret-lib.lua" ^

--template=i ^
--ipset-exclude="%LISTS%ipset-exclude.txt" ^
--new ^

%YoutubeWSProfile% ^
--name="Domain Quic" ^
--filter-udp=443 ^
--hostlist="%LISTS%list-general.txt" ^
--payload=quic_initial ^
--lua-desync=fake:blob=quic_google:repeats=6
'''

GENERAL_V1 = r'''set "BIN=%~dp0bin\"
start "zapret: %~n0" /min "%BIN%winws.exe" --wf-tcp=80,443 --filter-tcp=443 --dpi-desync=fake
'''


@pytest.fixture
def z2(tmp_path, monkeypatch):
    monkeypatch.setattr(winutil, "IS_LINUX", False)
    root = tmp_path / "zapret"
    (root / "bin").mkdir(parents=True)
    (root / "lua").mkdir()
    (root / "bin" / "winws2.exe").write_bytes(b"")
    (root / "general.bat").write_text(GENERAL_V2, encoding="utf-8")
    (root / "service.bat").write_text('set "LOCAL_VERSION=2.0.0"\n', encoding="utf-8")
    return ZapretManager(root, tmp_path / "winws.log")


def test_engine_detection():
    assert zapret.strategy_engine(GENERAL_V2) == "winws2.exe"
    assert zapret.strategy_engine(GENERAL_V1) == "winws.exe"
    assert zapret.major_version("2.0.0") == 2 and zapret.major_version("1.10.4") == 1


def test_v2_strategy_parsed_through_blank_lines(z2):
    assert z2.v2 and z2.winws.name == "winws2.exe" and z2.youtube_ws_mode() == "ws-disorder"
    args = z2.build_args("general.bat")
    assert args[0] == "--wf-tcp-out=80,443,12" and args[1] == "--wf-udp-out=443,12"
    assert args[2:4] == ["--wf-tcp-empty=1", "--ipcache-hostname=1"]         # YouTube WS включён по умолчанию
    lua = [a for a in args if a.startswith("--lua-init=@")]
    assert len(lua) == 4 and all(str(z2.lua) in a for a in lua)             # полные пути — и для службы
    assert "--name=GooglevideoWS" in args and args[-1] == "--lua-desync=fake:blob=quic_google:repeats=6"
    assert args.count("--new") == 2 and not any("%" in a for a in args)


def test_youtube_ws_modes(z2):
    z2.set_youtube_ws_mode("disabled")
    args = z2.build_args("general.bat")
    assert "--name=GooglevideoWS" not in args and "--wf-tcp-empty=1" not in args and args.count("--new") == 1
    z2.set_youtube_ws_mode("ws-fake")
    assert "--blob=gz:0x00000000" in z2.build_args("general.bat")
    with pytest.raises(ValueError):
        z2.set_youtube_ws_mode("nope")


def test_v1_strategy_refused_in_v2(z2):
    (z2.root / "old.bat").write_text(GENERAL_V1, encoding="utf-8")
    with pytest.raises(RuntimeError, match="winws.exe"):
        z2.build_args("old.bat")


def test_v1_install_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr(winutil, "IS_LINUX", False)
    root = tmp_path / "z1"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "winws.exe").write_bytes(b"")
    (root / "general.bat").write_text(GENERAL_V1, encoding="utf-8")
    z = ZapretManager(root, tmp_path / "w.log")
    assert not z.v2 and z.winws.name == "winws.exe"
    assert z.build_args("general.bat") == ["--wf-tcp=80,443", "--filter-tcp=443", "--dpi-desync=fake"]


def test_release_root_with_winws2(tmp_path):
    (tmp_path / "zapret-discord-youtube-2.0.0" / "bin").mkdir(parents=True)
    (tmp_path / "zapret-discord-youtube-2.0.0" / "bin" / "winws2.exe").write_bytes(b"")
    assert zapret._find_zapret_root(tmp_path).name == "zapret-discord-youtube-2.0.0"


def test_migration_skips_old_format_custom_strategy(tmp_path, monkeypatch, z2):
    old_root = tmp_path / "old"
    (old_root / "bin").mkdir(parents=True)
    (old_root / "bin" / "winws.exe").write_bytes(b"")
    (old_root / "my v1.bat").write_text(GENERAL_V1, encoding="utf-8")
    (old_root / "my v2.bat").write_text(GENERAL_V2, encoding="utf-8")
    old = ZapretManager(old_root, tmp_path / "w.log")
    old.utils.mkdir()
    old.youtube_ws_file.write_text("mode=disabled\n", encoding="utf-8")
    zapret._migrate_user_data(old, z2)
    assert not (z2.root / "my v1.bat").exists() and (z2.root / "my v2.bat").exists()
    assert z2.youtube_ws_mode() == "disabled"


def test_linux_stays_on_zapret1(tmp_path, monkeypatch):
    from bypasshub.core import Core
    from bypasshub.paths import Paths
    core = Core(Paths(tmp_path / "data"))
    rel = lambda v: github.Release(zapret.REPO, v, "")  # noqa: E731
    monkeypatch.setattr(github, "latest_release", lambda repo: rel("2.0.0"))
    monkeypatch.setattr(github, "list_releases", lambda repo, n=20: [rel("2.0.0"), rel("2.0.0-rc3"), rel("1.10.4"),
                                                                     rel("1.10.3")])
    monkeypatch.setattr(winutil, "IS_LINUX", True)
    assert core.check_zapret().latest == "1.10.4"
    assert [r.version for r in core.zapret_versions()] == ["1.10.4", "1.10.3"]
    with pytest.raises(RuntimeError, match="Linux"):
        core._install_zapret(rel("2.0.0"), None)
    monkeypatch.setattr(winutil, "IS_LINUX", False)
    assert core.check_zapret().latest == "2.0.0"


def test_zapret_page_youtube_ws_section(tmp_path, monkeypatch):
    import shutil
    from bypasshub.core import Core
    from bypasshub.paths import Paths
    from bypasshub.webapp.controller import WebApp
    monkeypatch.setattr(winutil, "IS_LINUX", False)
    core = Core(Paths(tmp_path / "data"))
    root = core.zapret.root
    (root / "bin").mkdir(parents=True)
    (root / "lua").mkdir()
    (root / "bin" / "winws2.exe").write_bytes(b"")
    (root / "general.bat").write_text(GENERAL_V2, encoding="utf-8")
    (root / "service.bat").write_text('set "LOCAL_VERSION=2.0.0"\n', encoding="utf-8")
    app = WebApp(core)
    app.run = lambda key, fn, done=None, busy="", title="": True
    app.page_state["zapret"]["releases"] = []
    titles = [b.get("title") for b in app.poll("zapret")["page"]["blocks"]]
    assert "YouTube WS" in titles
    app.act("zapret", "youtube.ws", "Выключен")
    assert core.zapret.youtube_ws_mode() == "disabled"
    assert "error" in app.act("zapret", "youtube.ws", "???")
    shutil.rmtree(root / "bin")
