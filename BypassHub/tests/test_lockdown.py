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


def test_cloudflare_dns_always_via_vpn_before_direct_lists(tmp_path):
    from bypasshub import vpn
    sets = {}
    for tag in vpn.RULE_SETS:
        f = tmp_path / f"{tag}.srs"
        f.write_bytes(b"x")
        sets[tag] = f
    cfg = vpn.build_config({"type": "direct", "tag": "proxy"}, mode="tun", ru_direct=True, rule_sets=sets)
    rules = cfg["route"]["rules"]
    idx = next(i for i, r in enumerate(rules) if r.get("ip_cidr") == vpn.ALWAYS_PROXY_IPS)
    assert rules[idx]["outbound"] == "proxy"
    direct_ip = next(i for i, r in enumerate(rules) if r.get("rule_set") == vpn.DIRECT_IP_SETS)
    direct_ru = next(i for i, r in enumerate(rules) if r.get("domain_suffix") == vpn.RU_SUFFIXES)
    assert idx < direct_ip and idx < direct_ru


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
