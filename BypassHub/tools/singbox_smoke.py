"""Проверка в сборке (Windows и Linux): настоящий sing-box принимает настройки, которые собирает BypassHub, —
со всеми возможностями сразу (весь трафик и прокси, программы и сайты мимо VPN, свои правила, API).
sing-box только проверяет настройки (sing-box check), не запускается. Так же проверяется Xray (ключи XHTTP):
xray run -test.

Запуск: python tools/singbox_smoke.py <папка данных BypassHub>
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bypasshub import vpn  # noqa: E402
from bypasshub.core import Core  # noqa: E402
from bypasshub.paths import Paths  # noqa: E402

OTHER = ["trojan://secret@203.0.113.8:443?type=ws&path=%2Fws&host=cdn.example.com&sni=cdn.example.com#tr",
         "ss://YWVzLTI1Ni1nY206cGFzcw@203.0.113.9:8388/?plugin=obfs-local%3Bobfs%3Dhttp%3Bobfs-host%3Dexample.com#ss",
         "ss://2022-blake3-aes-128-gcm:YWJjZGVmZ2hpamtsbW5vcA%3D%3D@203.0.113.10:443#ss2022",
         "hysteria2://pw@203.0.113.11:443/?sni=example.com&obfs=salamander&obfs-password=x#hy2"]
XHTTP = ("vless://11111111-1111-1111-1111-111111111111@203.0.113.12:443?type=xhttp&security=reality&sni=example.com"
         "&pbk=Ar0Sq7qbu2wqMEFkhCbt-yPkUhIoMmsXLoVkoTCJmEQ&sid=ab&fp=chrome&path=%2Fxh&mode=auto"
         "&extra=%7B%22xPaddingBytes%22%3A%22100-1000%22%7D#xh")
KEY = ("vless://11111111-1111-1111-1111-111111111111@203.0.113.7:443?security=reality&sni=example.com"
       "&pbk=Ar0Sq7qbu2wqMEFkhCbt-yPkUhIoMmsXLoVkoTCJmEQ&sid=ab&fp=chrome&type=tcp&flow=xtls-rprx-vision#test")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    core = Core(Paths(Path(sys.argv[1])))
    sb = core.singbox
    if not sb.is_installed():
        info = core.check_singbox()
        if info.release is None:
            print(f"::error::не удалось узнать последнюю версию sing-box: {info.error}")
            return 1
        core.install(info)
    print(f"sing-box {sb.local_version()}")
    xk = vpn.parse_vless(XHTTP)
    xk.local_port = 20811
    obs = [vpn.outbound(vpn.parse_vless(KEY), tag="vless:1"), vpn.outbound(xk, tag="vless:x")]
    obs += [vpn.outbound(vpn.parse_vless(k), tag=f"k:{i}") for i, k in enumerate(OTHER)]
    group = vpn.server_group(obs, vpn.AUTO_TAG)
    extra = dict(exclude_apps=["game.exe", "steam"], sites_proxy=["chatgpt.com", "сайт.рф"],
                 sites_direct=["example.org"], api=(9090, "secret"))
    cases = {
        "весь трафик": vpn.build_config(group, "tun", True, rule_sets=sb.rule_set_paths(), **extra),
        "прокси": vpn.build_config(group, "proxy", True, 2080, rule_sets=sb.rule_set_paths(), **extra),
        "AmneziaWG": vpn.build_config(vpn.awg_outbound("BypassHub"), "tun", False, bypass=["203.0.113.5"],
                                      sites_direct=["example.org"]),
    }
    for name, cfg in cases.items():
        sb.write_config(cfg)
        sb.check_config()
        print(f"ok: {name}")
    return check_xray(core, xk)


def check_xray(core, key) -> int:
    import json
    from bypasshub import winutil, xray
    xr = core.xray
    if not xr.is_installed():
        info = core.check_xray()
        if info.release is None:
            print(f"::error::не удалось узнать последнюю версию Xray: {info.error}")
            return 1
        core.install(info)
    print(f"Xray {xr.local_version()}")
    xr.root.mkdir(parents=True, exist_ok=True)
    trojan = vpn.parse_vless("trojan://pw@203.0.113.13:443?type=xhttp&security=tls&sni=example.com&path=%2Ft#t")
    trojan.local_port = 20812
    xr.config_file.write_text(json.dumps(xray.build_config([key, trojan])), encoding="utf-8")
    res = winutil.run([str(xr.exe), "run", "-test", "-c", str(xr.config_file)], timeout=30, encoding="utf-8")
    if res.returncode != 0:
        print(f"::error::Xray не принял настройки:\n{res.stdout}{res.stderr}")
        return 1
    print("ok: Xray")
    return 0


if __name__ == "__main__":
    sys.exit(main())
