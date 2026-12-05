"""Самодиагностика, «Починить» и слежение за zapret / TG прокси."""
import pytest

from bypasshub import health
from bypasshub.core import Core
from bypasshub.paths import Paths
from bypasshub.health import Probes


def test_diagnose_cases():
    ok = Probes()
    assert health.diagnose(ok, vpn_running=True, strict_offline=False) is None
    hog = Probes(socket_ok=False, ip_ok=False, dns_ok=False, top=[(42, "leaky.exe", 9000)])
    p = health.diagnose(hog, False, False)
    assert p.kind == "no_resources" and "leaky.exe (9000)" in p.detail and "закройте" in p.detail
    own = health.diagnose(Probes(socket_ok=False, top=[(1, "sing-box.exe", 9000)]), True, False)
    assert "перезапустит её" in own.detail
    strict = health.diagnose(Probes(ip_ok=False), False, True)
    assert strict.kind == "blocked" and strict.fix == "vpn" and strict.level == "warn"
    assert health.diagnose(Probes(ip_ok=False), True, False).kind == "vpn_no_traffic"
    assert health.diagnose(Probes(ip_ok=False), False, False).kind == "offline"
    assert health.diagnose(Probes(dns_ok=False), True, False).kind == "dns"


def test_probes_detect_enobufs(monkeypatch):
    import socket as sock

    class NoBufs(OSError):
        winerror = health.WSAENOBUFS

    def broken(*a, **k):
        raise NoBufs("no buffer space")
    monkeypatch.setattr(sock, "socket", broken)
    monkeypatch.setattr(health, "_top_sockets", lambda: [(7, "leaky.exe", 5000)])
    pr = health.run_probes(timeout=0.1)
    assert not pr.socket_ok and pr.top == [(7, "leaky.exe", 5000)]


@pytest.fixture
def core(tmp_path, monkeypatch):
    c = Core(Paths(tmp_path / "data"))
    monkeypatch.setattr(c.awg, "status", lambda: type("S", (), {"running": False})())
    monkeypatch.setattr(c.awg, "restore_dns", lambda: None)
    return c


def test_repair_restarts_enabled_services(core, monkeypatch):
    calls = []
    monkeypatch.setattr("bypasshub.winutil.run_logged", lambda argv, **k: calls.append(argv[0]))
    monkeypatch.setattr("bypasshub.zapret._flush_dns_linux", lambda: calls.append("resolvectl"))
    monkeypatch.setattr(core, "_vpn_start", lambda progress=None: calls.append("vpn"))
    monkeypatch.setattr(core.zapret, "is_installed", lambda: True)
    monkeypatch.setattr(core.zapret, "start", lambda *a: calls.append("zapret"))
    monkeypatch.setattr(core.tg, "is_installed", lambda: True)
    monkeypatch.setattr(core.tg, "stop", lambda: calls.append("tg-stop"))
    monkeypatch.setattr(core.tg, "start", lambda: calls.append("tg-start"))
    for key in ("vpn", "zapret", "tg"):
        core.settings.set(key, "enabled", True)
    steps = core.repair_network()
    assert steps == ["кэш DNS сброшен", "VPN переподключён", "zapret перезапущен", "TG прокси перезапущен"]
    assert calls[1:] == ["vpn", "zapret", "tg-stop", "tg-start"]
    core.settings.set("zapret", "enabled", False)
    core.settings.set("tg", "enabled", False)
    core.settings.set("vpn", "enabled", False)
    assert core.repair_network() == ["кэш DNS сброшен"]      # выключенное не трогаем


def test_watchdog_restarts_crashed_zapret_after_two_checks(core, monkeypatch):
    started = []
    monkeypatch.setattr(core.zapret, "is_installed", lambda: True)
    monkeypatch.setattr(core.zapret, "status", lambda: type("S", (), {"running": False})())
    monkeypatch.setattr(core.zapret, "start", lambda *a: started.append("zapret"))
    core.settings.set("zapret", "enabled", True)
    core.watch_services()
    assert started == []                      # первая проверка — может, его как раз перезапускают
    core.watch_services()
    assert started == ["zapret"]
    core.settings.set("zapret", "enabled", False)
    core.watch_services()
    core.watch_services()
    assert started == ["zapret"]              # выключен пользователем — не трогаем


def test_home_shows_problem_and_repair(tmp_path, monkeypatch):
    from bypasshub.webapp.controller import WebApp
    app = WebApp(Core(Paths(tmp_path / "data")))
    ran = []
    app.run = lambda key, fn, done=None, busy="", title="": ran.append(key) or True
    app._set_problem(Probes(dns_ok=False))
    p = app.poll("home")["home"]["problem"]
    assert p["kind"] == "dns" and p["fix"] == "repair" and p["busy"] is False
    app.act("home", "repair")
    assert ran == ["repair"]
    app._set_problem(None)
    assert app.poll("home")["home"]["problem"] is None
