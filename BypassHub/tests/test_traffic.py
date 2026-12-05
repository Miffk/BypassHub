"""Трафик: свои правила для сайтов и программ, соединения из API sing-box, страница «Трафик»."""
import json

import pytest

from bypasshub import traffic, vpn
from bypasshub.core import Core, VpnState
from bypasshub.paths import Paths
from bypasshub.webapp.controller import WebApp
from bypasshub.webapp.pages.traffic import base_domain


@pytest.fixture
def core(tmp_path):
    c = Core(Paths(tmp_path / "data"))
    c.zapret.lists.mkdir(parents=True, exist_ok=True)
    return c


@pytest.fixture
def app(core):
    a = WebApp(core)
    a.ran = []
    a.run = lambda key, fn, done=None, busy="", title="": a.ran.append(key) or True
    return a


def test_clean_domain():
    assert vpn.clean_domain("https://www.Discord.com/app?x=1") == "discord.com"
    assert vpn.clean_domain("*.example.org") == "example.org"
    assert vpn.clean_domain("сайт.рф") == "xn--80aswg.xn--p1ai"
    assert vpn.clean_domain("1.2.3.4") == "" and vpn.clean_domain("localhost") == ""
    assert vpn.clean_domain("bad domain.com") == ""
    assert vpn.clean_domains(["a.com", "A.com", "x"]) == ["a.com"]


def test_user_rules_before_builtin():
    cfg = vpn.build_config(vpn.awg_outbound("x"), "tun", True, sites_proxy=["mail.ru"], sites_direct=["example.org"])
    rules = cfg["route"]["rules"]
    i_proxy = next(i for i, r in enumerate(rules) if r.get("domain_suffix") == ["mail.ru"])
    i_ru = next(i for i, r in enumerate(rules) if r.get("domain_suffix") == vpn.RU_SUFFIXES)
    assert rules[i_proxy]["outbound"] == "proxy" and i_proxy < i_ru     # своё правило важнее «российское — напрямую»
    assert {"domain_suffix": ["mail.ru"], "server": "dns-remote"} in cfg["dns"]["rules"]
    assert cfg["route"]["find_process"] is True
    assert "find_process" not in vpn.build_config(vpn.awg_outbound("x"), "proxy", False)["route"]


def test_site_rules_roundtrip(core):
    name, vpn_changed, zapret_changed = traffic.set_rule(core, "https://www.YouTube.com/watch", "vpn")
    assert name == "youtube.com" and vpn_changed and not zapret_changed
    assert core.settings.get("vpn", "sites_proxy") == ["youtube.com"]
    # тот же сайт — напрямую с zapret: переезжает из «через VPN» и попадает в свой список zapret
    _, _, zapret_changed = traffic.set_rule(core, "youtube.com", "zapret")
    assert zapret_changed and core.settings.get("vpn", "sites_proxy") == []
    assert core.settings.get("vpn", "sites_direct") == ["youtube.com"]
    assert "youtube.com" in core.zapret.read_user_list("list-general-user.txt").splitlines()
    assert [(r.target, r.route) for r in traffic.rules(core)] == [("youtube.com", "zapret")]
    vpn_changed, zapret_changed = traffic.remove_rule(core, "youtube.com")
    assert vpn_changed and zapret_changed and traffic.rules(core) == []
    assert "youtube.com" not in core.zapret.read_user_list("list-general-user.txt").splitlines()
    with pytest.raises(ValueError):
        traffic.set_rule(core, "not a site.com", "vpn")


def test_app_rules_share_vpn_exclusions(core):
    name, vpn_changed, _ = traffic.set_rule(core, "Game", "app_direct")
    assert name == vpn.clean_exe_names(["Game"])[0] and vpn_changed
    assert core.settings.get("vpn", "exclude_apps") == [name] and name in core.settings.get("vpn", "exclude_custom")
    assert [(r.kind, r.route) for r in traffic.rules(core)] == [("app", "app_direct")]
    traffic.set_rule(core, "game.exe" if name.endswith(".exe") else "game", "vpn")   # обратно через VPN
    assert core.settings.get("vpn", "exclude_apps") == []


CLASH = {"connections": [
    {"metadata": {"host": "www.youtube.com", "destinationIP": "198.51.100.1", "processPath": "C:\\Apps\\chrome.exe"},
     "chains": ["vless:1", "auto", "proxy"], "rule": "final", "download": 5_000_000, "upload": 10_000},
    {"metadata": {"host": "www.youtube.com", "processPath": "C:\\Apps\\chrome.exe"},
     "chains": ["vless:1", "auto", "proxy"], "rule": "final", "download": 1000, "upload": 10},
    {"metadata": {"host": "ya.ru", "processPath": "/usr/bin/firefox"}, "chains": ["direct"],
     "rule": "domain_suffix=[ru su xn--p1ai] => route(direct)", "download": 2000, "upload": 0},
    {"metadata": {"host": "discord.com", "processPath": "C:\\Discord\\Discord.exe"}, "chains": ["direct"],
     "rule": "domain_suffix=[discord.com] => route(direct)", "download": 0, "upload": 0},
    {"metadata": {"destinationIP": "192.168.1.10", "processPath": ""}, "chains": ["direct"],
     "rule": "ip_is_private=true => route(direct)"},
]}


def test_from_clash():
    conns = traffic.from_clash(CLASH, {"vless:1": "Нидерланды"}, (set(), {"discord.com"}),
                               zapret=({"discord.com"}, set()))
    by = {c.host: c for c in conns}
    yt = by["www.youtube.com"]
    assert yt.program == "chrome.exe" and yt.route == "vpn" and yt.via == "Нидерланды" and yt.count == 2
    assert yt.down == 5_001_000 and conns[0] is yt                        # больше всего трафика — первым
    assert by["ya.ru"].route == "direct" and by["ya.ru"].reason == "российский сайт"
    assert by["discord.com"].route == "zapret" and by["discord.com"].reason == "ваше правило"
    other = traffic.from_clash({"connections": [{"metadata": {"host": "example.com"}, "chains": ["direct"],
                                                 "rule": "domain_suffix=[example.com] => route(direct)"}]}, {}, (set(), set()))
    assert other[0].reason == ""
    assert by["192.168.1.10"].route == "local" and not by["192.168.1.10"].is_domain
    assert traffic.summary(conns) == {"vpn": 2, "direct": 1, "zapret": 1, "local": 1}


def test_matches_and_base_domain():
    assert traffic.matches("rr3.googlevideo.com", {"googlevideo.com"})
    assert not traffic.matches("notgooglevideo.com", {"googlevideo.com"})
    assert base_domain("rr3---sn-abc.googlevideo.com") == "googlevideo.com"
    assert base_domain("news.bbc.co.uk") == "bbc.co.uk"


def test_page(app, core):
    st = app.page_state["traffic"]
    app.vs = VpnState(running=True, kind="vless", mode="tun")
    st.update(at=10**12, source="singbox",
              conns=traffic.from_clash(CLASH, {"vless:1": "Нидерланды"}, (set(), set())))
    res = app.poll("traffic")
    json.dumps(res, ensure_ascii=False)
    page = res["page"]
    assert page["title"] == "Трафик"
    conns = next(b for b in page["blocks"] if b.get("key") == "traffic.conns")
    rows = next(i for i in conns["items"] if i["type"] == "list")["rows"]
    yt = next(r for r in rows if r["title"] == "www.youtube.com")
    assert [a["id"] for a in yt["actions"]] == ["conn.route", "conn.app"] and yt["actions"][0]["arg"] == "youtube.com|direct"

    assert app.act("traffic", "conn.route", "youtube.com|direct")["toast"]
    assert core.settings.get("vpn", "sites_direct") == ["youtube.com"]
    res = app.act("traffic", "rule.add", {"rule.target": "chatgpt.com", "rule.route": "Через VPN"})
    assert res["clear"] == ["rule.target"] and core.settings.get("vpn", "sites_proxy") == ["chatgpt.com"]
    assert app.act("traffic", "rule.add", {"rule.target": "", "rule.route": "Через VPN"}).get("info")
    assert app.act("traffic", "rule.add", {"rule.target": "плохо", "rule.route": "Через VPN"}).get("error") is None
    app.act("traffic", "rule.remove", "chatgpt.com")
    assert core.settings.get("vpn", "sites_proxy") == []


def test_presets(app, core):
    ai = next(p for p in traffic.presets() if p.key == "ai")
    assert not traffic.preset_on(core, ai)
    assert app.act("traffic", "preset", "ai|on")["toast"]
    assert traffic.preset_on(core, ai) and "claude.ai" in core.settings.get("vpn", "sites_proxy")
    games = next(p for p in traffic.presets() if p.key == "games")
    app.act("traffic", "preset", "games|on")
    assert traffic.preset_on(core, games) and core.settings.get("vpn", "exclude_apps")
    app.act("traffic", "preset", "video|on")
    assert "googlevideo.com" in core.zapret.read_user_list("list-general-user.txt").splitlines()
    rows = next(b for b in app.poll("traffic")["page"]["blocks"] if b.get("key") == "traffic.presets")["items"][0]["rows"]
    assert all(r["active"] and r["actions"][0]["label"] == "Убрать" for r in rows)
    for key in ("ai", "games", "video"):
        app.act("traffic", "preset", f"{key}|off")
    assert traffic.rules(core) == []
    assert "googlevideo.com" not in core.zapret.read_user_list("list-general-user.txt").splitlines()
