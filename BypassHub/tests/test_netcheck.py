"""Индикаторы доступности на главной: как проверяется Telegram."""


def test_telegram_checked_by_app_servers_not_sites(monkeypatch):
    """Сайты telegram.org без VPN закрыты, а приложение работает: смотрим на серверы MTProto и путь TG WS Proxy."""
    from bypasshub import netcheck
    calls = []

    def fake_probe(url, tls="", timeout=5.0, ip="", ws=False):
        calls.append((url, ip))
        if "kws" in url:   # путь прокси: TLS без жёсткой версии и WebSocket, как у самого TG WS Proxy
            assert tls == netcheck.TLS_AUTO and ws
        return netcheck.Probe(url, tls, "telegram" not in url, 30.0, "" if "telegram" not in url else "таймаут")

    dc_ok = {"DC2": True, "DC4": True, "DC1": True}
    monkeypatch.setattr(netcheck, "probe", fake_probe)
    monkeypatch.setattr(netcheck, "tcp_probe", lambda label, host, port=443, timeout=5.0: netcheck.Probe(
        label, "TCP", dc_ok[label], 40.0, "" if dc_ok[label] else "таймаут"))
    tg = {s.name: s for s in netcheck.check_services()}["Telegram"]
    assert tg.ok and tg.ms == 40.0
    assert not any("telegram.org" in u and "kws" not in u for u, _ in calls)   # сайты Telegram не проверяются

    dc_ok.update(DC2=False, DC4=False, DC1=False)                               # напрямую к серверам не пускают…
    tg = {s.name: s for s in netcheck.check_services()}["Telegram"]
    assert not tg.ok and not tg.partial and "DC2: таймаут" in tg.detail
    monkeypatch.setattr(netcheck, "probe", lambda url, tls="", timeout=5.0, ip="", ws=False: netcheck.Probe(url, tls, True, 25.0))
    tg = {s.name: s for s in netcheck.check_services(tg_proxy={2: "149.154.167.220"})}["Telegram"]
    assert tg.ok and tg.ms == 25.0                                              # …а через TG WS Proxy работает

    dc_ok.update(DC2=True)
    monkeypatch.setattr(netcheck, "probe", fake_probe)
    calls.clear()
    tg = {s.name: s for s in netcheck.check_services(tg_proxy={2: "149.154.167.220"})}["Telegram"]
    assert tg.partial and "через TG WS Proxy" in tg.detail
    assert ("https://kws2.web.telegram.org/apiws", "149.154.167.220") in calls


def test_auto_tls_does_not_pin_version():
    from bypasshub import netcheck
    import ssl
    ctx = netcheck._context(netcheck.TLS_AUTO)
    assert ctx.maximum_version != ssl.TLSVersion.TLSv1_3 or ctx.minimum_version != ssl.TLSVersion.TLSv1_3
    assert netcheck._context(netcheck.TLS13).minimum_version == ssl.TLSVersion.TLSv1_3
