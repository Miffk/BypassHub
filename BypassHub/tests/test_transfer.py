"""Перенос серверов: на телефон (QR) и с телефона (страничка в домашней сети)."""
import json
import urllib.error
import urllib.parse
import urllib.request

import pytest

from bypasshub import tgproxy, winutil
from bypasshub.core import Core
from bypasshub.paths import Paths
from bypasshub.webapp.controller import WebApp
from bypasshub.webapp.pages import transfer

from test_vpn import REALITY


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(winutil, "firewall_allow_tcp", lambda name, port: None)
    monkeypatch.setattr(winutil, "firewall_remove", lambda name: None)
    monkeypatch.setattr(tgproxy, "lan_addresses", lambda: [("192.168.1.20", "Wi-Fi")])
    a = WebApp(Core(Paths(tmp_path / "data")))
    a.clipboard_set = lambda text: setattr(a, "clip", text)
    return a


def test_to_phone(app):
    app.act("vpn", "phone.to")
    assert isinstance(app.sheet, transfer.ToPhoneSheet)
    assert "Серверов пока нет" in json.dumps(app.sheet.schema(), ensure_ascii=False)
    app.core.vpn_add(REALITY)
    items = app.sheet.schema()["items"]
    assert any(i.get("type") == "qr" and i["src"].startswith("data:image/png") for i in items)
    app.act("vpn", "sheet.copy")
    assert app.clip == REALITY.strip()


def test_from_phone(app):
    app.act("vpn", "phone.from")
    sheet = app.sheet
    assert isinstance(sheet, transfer.FromPhoneSheet)
    rec = sheet.receiver
    items = json.dumps(sheet.schema(), ensure_ascii=False)
    assert f"http://192.168.1.20:{rec.port}/{rec.token}" in items
    base = f"http://127.0.0.1:{rec.port}"
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(base + "/wrong", timeout=5)          # без токена — ничего
    assert "Отправить" in urllib.request.urlopen(f"{base}/{rec.token}", timeout=5).read().decode()
    body = urllib.parse.urlencode({"keys": REALITY}).encode()
    page = urllib.request.urlopen(urllib.request.Request(f"{base}/{rec.token}", data=body), timeout=5).read().decode()
    assert "Добавлено серверов: 1" in page
    assert [p.name for p in app.core.vpn_profiles()] == ["NL 🇳🇱"] and sheet.received == ["NL 🇳🇱"]
    app.act("vpn", "sheet.close")
    assert app.sheet is None and rec.server is None
    with pytest.raises(OSError):
        urllib.request.urlopen(f"{base}/{rec.token}", timeout=2)   # страничка закрыта вместе с окном
