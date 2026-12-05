"""Автоподбор стратегии zapret и память стратегий по сетям."""
import pytest

from bypasshub import netcheck, netid, strategy_test
from bypasshub.core import Core
from bypasshub.paths import Paths


@pytest.fixture
def core(tmp_path, monkeypatch):
    c = Core(Paths(tmp_path / "data"))
    root = c.zapret.root
    root.mkdir(parents=True)
    for name in ("general.bat", "general (ALT).bat", "general (ALT9).bat"):
        (root / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(c.zapret, "strategies", lambda: ["general.bat", "general (ALT).bat", "general (ALT9).bat"])
    c.started = []
    monkeypatch.setattr(c.zapret, "start", lambda strategy, mode: c.started.append((strategy, mode)))
    monkeypatch.setattr(c.zapret, "status", lambda: type("S", (), {"running": True, "service_installed": False,
                                                                     "service_strategy": ""})())
    return c


def test_network_switch_uses_remembered_strategy(core, monkeypatch):
    net = {"name": "Дом"}
    monkeypatch.setattr(netid, "current_network", lambda: net["name"])
    core.settings.set("zapret", "strategy", "general.bat")
    core.watch_network()
    assert core.network == "Дом" and core.started == []          # для «Дом» ничего не запомнено
    core.settings.set("zapret", "strategy", "general (ALT9).bat")
    core.remember_network_strategy()
    assert core.settings.get("zapret", "networks")["Дом"]["strategy"] == "general (ALT9).bat"
    core.settings.set("zapret", "strategy", "general.bat")
    net["name"] = "Телефон"
    core.watch_network()                                          # новая сеть, своей стратегии нет — не трогаем
    assert core.started == [] and core.strategy == "general.bat"
    net["name"] = "Дом"
    assert core.watch_network() == "general (ALT9).bat"           # вернулись домой — своя стратегия
    assert core.strategy == "general (ALT9).bat" and core.started == [("general (ALT9).bat", core.zapret_mode)]
    assert core.watch_network() is None                           # та же сеть — без перезапуска


def test_autopick_enables_best_and_remembers(core, monkeypatch):
    monkeypatch.setattr(netid, "current_network", lambda: "Дом")
    seen = []

    def fake_run(self, on_progress):
        on_progress(1, 4, "general (ALT).bat", None)
        assert core.zapret_testing                                # слежение за zapret на паузе
        return [strategy_test.StrategyResult("(без обхода)", 2, 24),
                strategy_test.StrategyResult("general.bat", 10, 24, 120),
                strategy_test.StrategyResult("general (ALT).bat", 24, 24, 90)]
    monkeypatch.setattr(strategy_test.StrategyTester, "run", fake_run)
    best = core.zapret_autopick(lambda i, total, name: seen.append((i, total, name)))
    assert best == "general (ALT).bat" and core.strategy == "general (ALT).bat"
    assert core.started[-1] == ("general (ALT).bat", core.zapret_mode) and not core.zapret_testing
    assert seen == [(1, 4, "general (ALT).bat")]
    assert core.settings.get("zapret", "networks")["Дом"]["strategy"] == "general (ALT).bat"


def test_autopick_nothing_helps_restores_previous(core, monkeypatch):
    monkeypatch.setattr(strategy_test.StrategyTester, "run",
                        lambda self, cb: [strategy_test.StrategyResult("general.bat", 0, 24)])
    core.settings.set("zapret", "strategy", "general (ALT9).bat")
    assert core.zapret_autopick() is None
    assert core.started[-1][0] == "general (ALT9).bat" and core.strategy == "general (ALT9).bat"


def test_home_suggests_autopick_and_dismiss(core, monkeypatch):
    from bypasshub.webapp.controller import WebApp
    from bypasshub.zapret import ZapretStatus
    app = WebApp(core)
    app.zs = ZapretStatus(installed=True, running=True)
    core.settings.set("zapret", "enabled", True)
    bad = [netcheck.ServiceState("Discord", False, False, None, "discord.com: таймаут"),
           netcheck.ServiceState("YouTube", True, False, 90, ""), netcheck.ServiceState("Telegram", True, False, 80, "")]
    app._suggest_autopick(bad)
    banner = app.poll("home")["home"]["problem"]
    assert banner["fix"] == "zapret.autopick" and "Discord не открывается" in banner["title"] and banner["dismiss"]
    app.act("home", "problem.dismiss")
    app._suggest_autopick(bad)
    assert app.poll("home")["home"]["problem"] is None             # скрыли — для этой сети и стратегии не повторяем
    app._dismissed.clear()
    from bypasshub.core import VpnState
    app.vs = VpnState(running=True, kind="awg")
    app._suggest_autopick(bad)
    assert app.suggest is None                                    # с VPN дело не в zapret


def test_autopick_progress_banner(core):
    from bypasshub.webapp.controller import WebApp
    app = WebApp(core)
    app.run = lambda key, fn, done=None, busy="", title="": True
    app.start_autopick()
    app.autopick.update(i=4, total=25, name="general (ALT4).bat")
    banner = app.poll("home")["home"]["problem"]
    assert banner["kind"] == "autopick" and "5 из 25" in banner["detail"] and banner["fix"] == "zapret.autopick.stop"
    app.act("home", "zapret.autopick.stop")
    assert app.autopick["cancel"].is_set() and "Останавливаю" in app.poll("home")["home"]["problem"]["detail"]
