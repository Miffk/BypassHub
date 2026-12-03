"""Сверхстрогий режим и режим разработчика."""
import pytest

from bypasshub import lockdown, log as bhlog
from bypasshub.core import Core
from bypasshub.paths import Paths
from bypasshub.webapp.controller import WebApp


@pytest.fixture
def app(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(lockdown, "install", lambda exe=None: calls.append("install"))
    monkeypatch.setattr(lockdown, "ensure", lambda: calls.append("ensure"))
    monkeypatch.setattr(lockdown, "remove", lambda: calls.append("remove"))
    monkeypatch.setattr(lockdown, "supported", lambda: True)
    core = Core(Paths(tmp_path / "data"))
    monkeypatch.setattr(core.killswitch, "_backend", type("B", (), {"enable": lambda s, p: None,
                                                                    "disable": lambda s: None})())
    a = WebApp(core)
    a.run = lambda key, fn, done=None, busy="", title="": fn() or True
    a.calls = calls
    return a


def test_nft_rules_reloadable_and_lan_only():
    rules = lockdown.nft_rules()
    assert rules.startswith(f"table inet {lockdown.NFT_TABLE}\ndelete table inet {lockdown.NFT_TABLE}\n")
    assert "192.168.0.0/16" in rules and "reject" in rules and 'oifname "lo" accept' in rules
    assert "policy accept" in rules  # блокирует только правило reject в конце, остальные цепочки не трогаем


def test_linux_unit_loads_rules_before_network():
    unit = lockdown.linux_unit("/usr/bin/nft")
    assert f"ExecStart=/usr/bin/nft -f {lockdown.linux_conf()}" in unit
    assert "Before=network-pre.target" in unit and "After=local-fs.target nftables.service" in unit
    assert "WantedBy=multi-user.target" in unit and "Type=oneshot" in unit


def test_dev_mode_hidden_until_unlocked(app):
    titles = lambda: [b.get("title") for b in app.poll("settings")["page"]["blocks"]]  # noqa: E731
    assert "Режим разработчика" not in titles()
    assert "Режим разработчика включён" in app.act("settings", "dev.unlock")["toast"]
    assert "Режим разработчика" in titles()
    assert "уже" in app.act("settings", "dev.unlock")["toast"]


def test_lockdown_toggle_makes_strict(app):
    core = app.core
    app.act("settings", "dev.unlock")
    app.act("settings", "lockdown", True)
    assert app.calls == ["install"] and core.lockdown_enabled() and core.killswitch_strict()
    assert core.killswitch.active  # VPN выключен — строгий kill switch закрыл интернет
    assert app.poll("home")["home"]["quick"]["lockdown"] is True
    assert "error" in app.act("settings", "dev.off")  # сначала выключить режим
    app.act("settings", "lockdown", False)
    assert app.calls == ["install", "remove"] and not core.lockdown_enabled() and not core.killswitch.active
    app.act("settings", "dev.off")
    assert not core.settings.get("app", "dev_mode")


def test_lockdown_failure_rolls_back(app, monkeypatch):
    def boom(exe=None):
        raise RuntimeError("нет прав")
    monkeypatch.setattr(lockdown, "install", boom)
    with pytest.raises(RuntimeError):
        app.core.set_lockdown(True)
    assert not app.core.lockdown_enabled() and not app.core.killswitch.active


def test_log_page_shows_lines_and_clear_survives_full_buffer(app):
    h = bhlog.memory_handler
    for i in range(h.lines.maxlen + 5):
        h.lines.append(f"line {i}")
        h.total += 1
    page = app.poll("log")["page"]
    assert page["blocks"][0]["type"] == "log" and "line" in page["blocks"][0]["text"]
    app.act("log", "clear")
    assert app.poll("log")["page"]["blocks"][0]["text"] == ""
    h.lines.append("after clear")
    h.total += 1
    assert app.poll("log")["page"]["blocks"][0]["text"] == "after clear"


def test_vpn_left_running_by_previous_copy_is_reconnected(tmp_path, monkeypatch):
    core = Core(Paths(tmp_path / "data"))
    core.settings.set("vpn", "enabled", True)
    started = []
    monkeypatch.setattr(core, "vpn_running", lambda: True)
    monkeypatch.setattr(core, "_vpn_start", lambda progress=None: started.append(1))
    core._adopt_running_vpn()
    assert started == [1]                      # kill switch и слежение за VPN — снова у этой копии
    core._vpn_parts = ("singbox",)
    core._adopt_running_vpn()
    assert started == [1]                      # свой VPN не трогаем
    core._vpn_parts = ()
    core.settings.set("vpn", "enabled", False)
    core._adopt_running_vpn()
    assert started == [1]                      # VPN выключен в настройках — не включаем


def test_public_ip_parsers():
    from bypasshub import netcheck
    assert netcheck.parse_ip_json('{"ip": "203.0.113.5", "country": "NL"}') == netcheck.PublicIp("203.0.113.5", "NL")
    assert netcheck.parse_ip_json('{"ip": "203.0.113.5", "country_iso": "de", "country": "Germany"}').country == "DE"
    assert netcheck.parse_ip_json('{"ip": "203.0.113.5", "country": "Netherlands"}').country == ""
    assert netcheck.parse_ip_json("<html>") is None and netcheck.parse_ip_json("[]") is None
    assert netcheck.parse_trace("ip=203.0.113.5\nloc=NL\n") == netcheck.PublicIp("203.0.113.5", "NL")
    assert all("1.1.1.1" not in url for url, _ in netcheck.IP_SOURCES)


def test_public_ip_falls_back_to_next_source(monkeypatch):
    import io
    from bypasshub import netcheck
    asked = []

    def fake_urlopen(req, timeout=0, context=None):
        asked.append(req.full_url)
        if "ipinfo" in req.full_url:
            raise OSError("нет ответа")
        return io.BytesIO(b'{"ip": "203.0.113.9", "country_iso": "NL"}')
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert netcheck.public_ip() == netcheck.PublicIp("203.0.113.9", "NL")
    assert len(asked) == 2


@pytest.mark.skipif(not __import__("bypasshub").winutil.IS_WINDOWS or not __import__("bypasshub").winutil.is_admin(),
                    reason="WFP: Windows с правами администратора")
def test_wfp_lockdown_real():
    """Настоящие постоянные фильтры WFP: без «BypassHub открыт» другая программа (curl) без интернета,
    с ним — с интернетом; выключение работает и при открытом BypassHub (раньше — ошибка 0x8032000A)."""
    import shutil
    import subprocess
    import sys
    from pathlib import Path
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        pytest.skip("нет curl")

    def online() -> bool:
        return subprocess.run([curl, "-s", "-o", "NUL", "-m", "6", "https://1.1.1.1"]).returncode == 0

    if not online():
        pytest.skip("нет доступа к интернету")
    try:
        lockdown.install(Path(sys.executable))       # блокировка + «BypassHub открыт»
        assert lockdown.installed() and online()
        lockdown._close_runtime()                     # как будто BypassHub закрылся
        assert not online()
        lockdown.open_runtime()
        assert online()
        lockdown.remove()                             # при открытом BypassHub — без ошибки
        assert not lockdown.installed()
        lockdown._close_runtime()
        assert online()                               # блокировки больше нет
    finally:
        lockdown._close_runtime()
        lockdown.remove()


def test_netwatch_warns_about_connection_hog(monkeypatch, caplog):
    import logging
    from bypasshub import netwatch
    monkeypatch.setattr(netwatch, "snapshot", lambda: (13000, [(42, "leaky.exe", 9000), (7, "chrome.exe", 300)]))
    w = netwatch.NetWatch()
    with caplog.at_level(logging.WARNING, logger="bypasshub"):
        first = w.check()
        second = w.check()                                  # повторно не чаще раза в час
    assert len(first) == 2 and "leaky.exe держит 9000" in first[0] and "chrome.exe" in first[1]
    assert second == []
    assert netwatch.snapshot is not None
