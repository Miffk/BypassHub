"""Мастер первого запуска: появляется только при первом запуске, по ответам включает нужное."""
import json
import time

import pytest

from bypasshub import winutil
from bypasshub.core import Core
from bypasshub.paths import Paths
from bypasshub.webapp.controller import WebApp
from bypasshub.webapp.pages import wizard

from test_vpn import REALITY


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(winutil, "set_autostart", lambda on: None)  # не трогаем автозапуск в системе
    a = WebApp(Core(Paths(tmp_path / "data")))
    a.run_updates = lambda *args, **kw: None
    a._schedule_check = lambda delay: None   # без проверки сайтов по сети
    return a


def _wait(sheet, timeout=10.0):
    end = time.monotonic() + timeout
    while sheet.running and time.monotonic() < end:
        time.sleep(0.05)
    assert not sheet.running


def test_shown_only_on_first_run(fresh, tmp_path):
    assert wizard.should_show(fresh.core.settings)
    fresh.boot()
    assert isinstance(fresh.sheet, wizard.WizardSheet)
    res = fresh.poll("home")
    json.dumps(res, ensure_ascii=False)
    assert res["sheet"]["title"] == "Добро пожаловать в BypassHub" and res["sheet"]["items"]

    # кто BypassHub уже пользовался — мастера не видит (и он сразу отмечается пройденным)
    old = Core(Paths(tmp_path / "old"))
    old.settings.set("app", "seen_changelog", "1.18.1")
    assert not wizard.should_show(old.settings) and old.settings.get("app", "wizard_done")

    # новый человек закрыл программу посреди мастера — при следующем запуске мастер снова на месте
    fresh.dots()
    assert wizard.should_show(fresh.core.settings)


def test_skip_marks_done(fresh):
    fresh.boot()
    fresh.act("home", "sheet.skip")
    assert fresh.sheet is None and fresh.core.settings.get("app", "wizard_done")
    fresh.sheet = None
    fresh.boot()
    assert fresh.sheet is None


def test_vpn_only(fresh):
    fresh.boot()
    form = {"w.zapret": False, "w.pick": False, "w.tg": False, "w.vpn": True, "w.autostart": False}
    fresh.act("home", "sheet.next", form)
    assert fresh.sheet.step == "vpnkey"
    fresh.act("home", "sheet.key", {"w.key": REALITY})
    sh = fresh.sheet
    assert sh.step == "work" and sh.order == ["vpn"]
    _wait(sh)
    assert sh.rows["vpn"][1] == "ok" and fresh.core.vpn_profiles()
    fresh.act("home", "sheet.done")
    labels = [b["label"] for it in fresh.poll("home")["sheet"]["items"] if it["type"] == "buttons" for b in it["items"]]
    assert "Включить VPN" in labels and "Подключить Telegram" not in labels


def test_nothing_chosen_goes_to_end(fresh):
    fresh.boot()
    fresh.act("home", "sheet.next", {"w.zapret": False, "w.tg": False, "w.vpn": False, "w.autostart": False})
    assert fresh.sheet.step == "done" and not fresh.sheet.running
    fresh.act("home", "sheet.close")
    assert fresh.sheet is None


def test_download_failure_skips_services(fresh, monkeypatch):
    core = fresh.core
    monkeypatch.setattr(core.zapret, "is_installed", lambda: False)
    monkeypatch.setattr(core.tg, "is_installed", lambda: False)
    enabled = []
    monkeypatch.setattr(core, "zapret_enable", lambda: enabled.append("zapret"))
    monkeypatch.setattr(core, "tg_enable", lambda: enabled.append("tg"))
    fresh.boot()
    fresh.act("home", "sheet.next", {"w.zapret": True, "w.pick": True, "w.tg": True, "w.vpn": False,
                                     "w.autostart": True})
    sh = fresh.sheet
    _wait(sh)
    assert sh.order == ["autostart", "download", "zapret", "tg", "pick"]
    assert sh.rows["autostart"][1] == "ok" and core.settings.get("app", "autostart")
    assert sh.rows["download"][1] == "fail"
    assert [sh.rows[k][1] for k in ("zapret", "tg", "pick")] == ["skip", "skip", "skip"]
    assert not enabled


def test_services_enabled_and_strategy_picked(fresh, monkeypatch):
    core = fresh.core
    monkeypatch.setattr(core.zapret, "is_installed", lambda: True)
    monkeypatch.setattr(core.tg, "is_installed", lambda: True)
    monkeypatch.setattr(core, "zapret_enable", lambda: core.settings.set("zapret", "enabled", True))
    monkeypatch.setattr(core, "tg_enable", lambda: None)
    monkeypatch.setattr(core, "zapret_autopick", lambda progress, cancel: (progress(0, 3, "general.bat"),
                                                                            "general (ALT).bat")[1])
    fresh.boot()
    fresh.act("home", "sheet.next", {"w.zapret": True, "w.pick": True, "w.tg": True, "w.vpn": False,
                                     "w.autostart": False})
    sh = fresh.sheet
    _wait(sh)
    assert [sh.rows[k][1] for k in sh.order] == ["ok"] * 4
    assert sh.rows["pick"][2] == "general (ALT)"
    fresh.act("home", "sheet.done")
    labels = [b["label"] for it in sh.items() if it["type"] == "buttons" for b in it["items"]]
    assert "Подключить Telegram" in labels


def test_settings_button_reopens(fresh):
    fresh.core.settings.set("app", "wizard_done", True)
    res = fresh.act("settings", "wizard")
    assert res.get("go") == "home" and isinstance(fresh.sheet, wizard.WizardSheet)
