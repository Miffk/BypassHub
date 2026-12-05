"""Проверка в сборке (Windows и Linux): настоящий sing-box принимает настройки, которые собирает BypassHub, —
со всеми возможностями сразу (весь трафик и прокси, программы и сайты мимо VPN, свои правила, API).
sing-box только проверяет настройки (sing-box check), не запускается.

Запуск: python tools/singbox_smoke.py <папка данных BypassHub>
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bypasshub import vpn  # noqa: E402
from bypasshub.core import Core  # noqa: E402
from bypasshub.paths import Paths  # noqa: E402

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
    ob = vpn.outbound(vpn.parse_vless(KEY), tag="vless:1")
    group = vpn.server_group([ob], vpn.AUTO_TAG)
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
