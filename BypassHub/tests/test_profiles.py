"""Профили (Дом/Работа/Игры), автопереключение по сети, история трафика и событий."""
import json
import time
from types import SimpleNamespace

import pytest

from bypasshub import profiles
from bypasshub.core import Core
from bypasshub.paths import Paths
from bypasshub.webapp.controller import WebApp


class FakeCore:
    """Только то, что трогает profiles.apply: что включено и кнопки вкл/выкл."""

    def __init__(self, settings):
        self.settings = settings
        self.on = {"zapret": False, "tg": False, "vpn": False}
        self.calls = []
        self.zapret = SimpleNamespace(status=lambda: SimpleNamespace(running=self.on["zapret"], service_installed=False),
                                      is_installed=lambda: True)
        self.tg = SimpleNamespace(status=lambda: SimpleNamespace(running=self.on["tg"]), is_installed=lambda: True)

    def _set(self, key, value):
        self.calls.append((key, value))
        self.on[key] = value

    zapret_enable = lambda self: self._set("zapret", True)      # noqa: E731
    zapret_disable = lambda self: self._set("zapret", False)    # noqa: E731
    tg_enable = lambda self: self._set("tg", True)              # noqa: E731
    tg_disable = lambda self: self._set("tg", False)            # noqa: E731
    vpn_enable = lambda self, progress=None: self._set("vpn", True)  # noqa: E731
    vpn_disable = lambda self: self._set("vpn", False)          # noqa: E731
    vpn_apply = lambda self: self.calls.append(("vpn", "apply"))  # noqa: E731
    vpn_running = lambda self: self.on["vpn"]                   # noqa: E731
    vpn_profiles = lambda self: [SimpleNamespace(id="s1", name="Нидерланды")]  # noqa: E731


@pytest.fixture
def core(tmp_path):
    return Core(Paths(tmp_path / "data"))


def test_defaults_and_binding(core):
    s = core.settings
    assert [p["name"] for p in profiles.items(s)] == ["Дом", "Работа", "Игры"]
    p = profiles.add(s, "  Дача  ", {"zapret": True, "junk": 1})
    assert p["name"] == "Дача" and p["state"] == {"zapret": True}
    assert len(profiles.items(s)) == 4
    profiles.bind_network(s, "home", "Wi-Fi Дом")
    profiles.bind_network(s, p["id"], "Wi-Fi Дом")          # сеть — только у одного профиля
    assert profiles.for_network(s, "Wi-Fi Дом")["id"] == p["id"]
    assert profiles.find(s, "home")["networks"] == []
    profiles.bind_network(s, p["id"], "Wi-Fi Дом", on=False)
    assert profiles.for_network(s, "Wi-Fi Дом") is None
    s.set("profiles", "active", p["id"])
    profiles.remove(s, p["id"])
    assert profiles.find(s, p["id"]) is None and s.get("profiles", "active") == ""


def test_apply(core):
    fake = FakeCore(core.settings)
    work = profiles.find(core.settings, "work")
    work["state"]["server"] = "s1"
    done = profiles.apply(fake, work)
    assert fake.on == {"zapret": False, "tg": True, "vpn": True}
    assert "VPN подключён" in done and "TG прокси запущен" in done
    assert core.settings.get("vpn", "active") == "s1" and core.settings.get("profiles", "active") == "work"
    fake.calls.clear()
    assert profiles.apply(fake, work) == [] and fake.calls == []   # уже как в профиле — ничего не трогаем
    done = profiles.apply(fake, profiles.find(core.settings, "games"))
    assert fake.on == {"zapret": True, "tg": True, "vpn": False} and "VPN отключён" in done
    assert profiles.describe(work["state"], lambda x: "Нидерланды") == "Включено: TG прокси, VPN (Нидерланды)"


def test_network_switches_profile(core, monkeypatch):
    from bypasshub import netid
    applied = []
    monkeypatch.setattr(profiles, "apply", lambda c, p, progress=None: applied.append(p["id"]) or ["x"])
    monkeypatch.setattr("threading.Thread", lambda target, args=(), **kw: SimpleNamespace(
        start=lambda: target(*args)))
    profiles.bind_network(core.settings, "work", "Офис")
    monkeypatch.setattr(netid, "current_network", lambda: "Офис")
    core.watch_network()
    assert applied == ["work"]
    assert any("Офис" in e["text"] for e in core.stats.events())
    core.settings.set("profiles", "auto", False)
    monkeypatch.setattr(netid, "current_network", lambda: "Дом")
    core.watch_network()
    monkeypatch.setattr(netid, "current_network", lambda: "Офис")
    core.watch_network()
    assert applied == ["work"]                                    # автопереключение выключено


def test_stats(tmp_path):
    st = profiles.Stats(tmp_path / "stats.json")
    st.add_traffic(1000, 100, via_vpn=True, seconds=1.0)
    st.add_traffic(500, 50, via_vpn=False)
    st.event("VPN подключён", "vpn")                             # событие пишется на диск сразу
    again = profiles.Stats(tmp_path / "stats.json")
    today = again.days(3)[-1]
    assert len(again.days(3)) == 3 and today["date"] == time.strftime("%Y-%m-%d")
    assert (today["down"], today["up"], today["vpn_down"], today["vpn_sec"]) == (1500, 150, 1000, 1)
    assert again.events()[0]["text"] == "VPN подключён"
    old = time.strftime("%Y-%m-%d", time.localtime(time.time() - 90 * 86400))
    again.data["days"][old] = {"down": 1, "up": 1, "vpn_down": 0, "vpn_up": 0, "vpn_sec": 0}
    again.event("ещё")
    assert old not in json.loads((tmp_path / "stats.json").read_text(encoding="utf-8"))["days"]
    again.clear()
    assert again.events() == [] and profiles.Stats(tmp_path / "stats.json").events() == []


def test_pages(core):
    app = WebApp(core)
    ran = []
    app.run = lambda key, fn, done=None, busy="", title="": ran.append(key) or True
    core.network = "Wi-Fi Дом"
    core.stats.add_traffic(2 << 20, 1 << 20, via_vpn=True, seconds=60)
    core.stats.event("VPN подключён", "vpn")
    for page in ("profiles", "history"):
        res = app.poll(page)
        json.dumps(res, ensure_ascii=False)
    page = app.poll("profiles")["page"]
    rows = page["blocks"][0]["items"][0]["rows"]
    assert [r["title"] for r in rows] == ["Дом", "Работа", "Игры"]
    assert app.act("profiles", "profile.net", "home|on")["toast"]
    assert profiles.for_network(core.settings, "Wi-Fi Дом")["id"] == "home"
    app.act("profiles", "profile.apply", "home")
    assert ran == ["profile"]
    assert app.act("profiles", "profile.add", {"profile.name": ""}).get("info")
    res = app.act("profiles", "profile.add", {"profile.name": "Дача"})
    assert res["clear"] == ["profile.name"] and len(profiles.items(core.settings)) == 4
    hist = app.poll("history")["page"]
    bars = hist["blocks"][0]["items"][0]
    assert bars["type"] == "bars" and len(bars["bars"]) == 14 and bars["bars"][-1]["part"] == 3 << 20
    assert hist["blocks"][1]["items"][0]["rows"][0]["title"] == "VPN подключён"
    app.act("history", "history.clear")
    assert core.stats.events() == []
