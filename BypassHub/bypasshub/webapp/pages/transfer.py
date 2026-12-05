"""Перенос серверов VPN между компьютером и телефоном по QR-коду.

На телефон: каждый сервер (ключ или подписка) — QR-кодом; телефон читает его камерой.
С телефона: у компьютера нет камеры, поэтому наоборот — BypassHub ненадолго открывает в домашней сети
страничку с одноразовым адресом и показывает его QR-кодом; на телефоне в ней вставляют ключи, и они
сразу добавляются сюда. Страничка закрывается вместе с окном (и сама через 10 минут).
"""
from __future__ import annotations

import html
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs

from ... import tgproxy, winutil
from ...log import log
from .. import ui
from .sheets import Sheet, _qr_data_url

QR_MAX = 2000              # байт: больше в QR-код уже не помещается надёжно
RECEIVE_MINUTES = 10
MAX_BODY = 256 * 1024
FIREWALL_RULE = "BypassHub - перенос с телефона"
KEY_WARNING = ("Ключ — это пароль от вашего сервера: показывайте QR-код только своему телефону и не "
               "фотографируйте его для других.")


def _entries(core) -> List[Tuple[str, str]]:
    """Что переносить: [(название, текст для QR)] — подписки целиком, остальные серверы по одному."""
    out: List[Tuple[str, str]] = []
    subs = core.settings.get("vpn", "subscriptions") or []
    for url in subs:
        out.append(("Подписка: " + url.split("//", 1)[-1].split("/", 1)[0], url))
    for p in core.vpn_profiles():
        if p.sub and p.sub in subs:
            continue  # придёт вместе с подпиской
        out.append((p.name, p.data))
    return out


class ToPhoneSheet(Sheet):
    title = "Перенести на телефон"

    def __init__(self, app):
        super().__init__(app)
        self.i = 0
        self.actions = {"sheet.prev": lambda v: self._step(-1), "sheet.next": lambda v: self._step(1),
                        "sheet.copy": self._copy}

    def _step(self, d: int) -> None:
        n = len(_entries(self.app.core))
        self.i = (self.i + d) % n if n else 0

    def _copy(self, _):
        entries = _entries(self.app.core)
        if entries:
            self.app.clipboard_set(entries[min(self.i, len(entries) - 1)][1])
        return ui.done("Скопировано")

    def items(self):
        entries = _entries(self.app.core)
        if not entries:
            return [ui.text("Серверов пока нет — сначала добавьте их на странице VPN."),
                    ui.buttons(ui.button("sheet.close", "Закрыть"))]
        self.i = min(self.i, len(entries) - 1)
        name, data = entries[self.i]
        out: List[Dict[str, Any]] = [ui.text(KEY_WARNING, "small", color="yellow")]
        head = f"{self.i + 1} из {len(entries)}: {name}"
        if len(data.encode("utf-8")) > QR_MAX:
            out += [ui.text(head, "bold"),
                    ui.text("Этот конфиг слишком длинный для QR-кода — скопируйте его и перешлите себе на телефон "
                            "(например, в «Избранное» Telegram).")]
        else:
            out.append(ui.text(head, "bold"))
            out.append({"type": "qr", "src": _qr_data_url(data, 260), "steps": [
                "Откройте камеру телефона и наведите её на QR-код.",
                "Скопируйте текст, который покажет камера.",
                "В BypassHub на телефоне: VPN → «Вставить из буфера»."]})
        nav = [ui.button("sheet.prev", "← Назад"), ui.button("sheet.next", "Дальше →")] if len(entries) > 1 else []
        out.append(ui.buttons(*nav, ui.button("sheet.copy", "Скопировать", icon="copy"),
                              ui.button("sheet.close", "Закрыть")))
        return out


class _Receiver:
    """Страничка в домашней сети, куда телефон присылает ключи: GET — форма, POST — ключи."""

    def __init__(self, on_keys):
        self.token = secrets.token_urlsafe(9)
        self.on_keys = on_keys
        self.server: Optional[ThreadingHTTPServer] = None
        self.deadline = time.time() + RECEIVE_MINUTES * 60
        self.firewall = False

    @property
    def port(self) -> int:
        return self.server.server_address[1] if self.server else 0

    def start(self) -> None:
        recv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # без адресов и ключей в журнале
                pass

            def _page(self, body: str, code: int = 200) -> None:
                data = (
                    "<!doctype html><html lang=ru><head><meta charset=utf-8><meta name=viewport "
                    "content='width=device-width,initial-scale=1'><title>BypassHub</title><style>"
                    "body{font:16px system-ui,sans-serif;margin:0;padding:20px;background:#0f1115;color:#e8eaf0}"
                    "h1{font-size:20px}textarea{width:100%;box-sizing:border-box;min-height:160px;border-radius:12px;"
                    "padding:12px;font:14px monospace;background:#1a1d24;color:#e8eaf0;border:1px solid #333}"
                    "button{margin-top:12px;width:100%;padding:14px;border:0;border-radius:12px;background:#2f7cf6;"
                    "color:#fff;font-size:16px}p{color:#aab}</style></head><body>" + body + "</body></html>"
                ).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def _ok_path(self) -> bool:
                if self.path.split("?", 1)[0] != "/" + recv.token or time.time() > recv.deadline:
                    self._page("<h1>Ссылка устарела</h1><p>Откройте окно «С телефона» в BypassHub ещё раз.</p>", 404)
                    return False
                return True

            def do_GET(self):
                if self._ok_path():
                    self._page("<h1>BypassHub: добавить серверы</h1><p>Вставьте ключи VPN (vless://, trojan://, "
                               "ss://, hysteria2://, vpn://) или ссылку на подписку — можно несколько, по одному "
                               "на строку.</p><form method=post><textarea name=keys autofocus></textarea>"
                               "<button>Отправить на компьютер</button></form>")

            def do_POST(self):
                if not self._ok_path():
                    return
                size = int(self.headers.get("Content-Length") or 0)
                if size <= 0 or size > MAX_BODY:
                    self._page("<h1>Пусто или слишком много</h1>", 400)
                    return
                form = parse_qs(self.rfile.read(size).decode("utf-8", errors="replace"))
                text = "\n".join(form.get("keys") or []).strip()
                if not text:
                    self._page("<h1>Ничего не вставлено</h1><p><a href=''>Назад</a></p>", 400)
                    return
                result = recv.on_keys(text)
                self._page(f"<h1>{html.escape(result)}</h1><p>Можно закрыть страницу или отправить ещё.</p>"
                           "<p><a href='' style='color:#7ab'>Отправить ещё</a></p>")

        self.server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True, name="transfer").start()
        threading.Thread(target=self._expire, daemon=True, name="transfer-timer").start()
        try:
            winutil.firewall_allow_tcp(FIREWALL_RULE, self.port)
            self.firewall = True
        except Exception as exc:
            log.info("Перенос с телефона: правило брандмауэра: %s", exc)

    def _expire(self) -> None:
        while self.server is not None and time.time() < self.deadline:
            time.sleep(5)
        self.stop()

    def stop(self) -> None:
        srv, self.server = self.server, None
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        if self.firewall:
            self.firewall = False
            try:
                winutil.firewall_remove(FIREWALL_RULE)
            except Exception as exc:
                log.debug("Перенос с телефона: убрать правило брандмауэра: %r", exc)


class FromPhoneSheet(Sheet):
    title = "Добавить с телефона"

    def __init__(self, app):
        super().__init__(app)
        self.received: List[str] = []
        self.error = ""
        self.receiver = _Receiver(self._on_keys)
        try:
            self.receiver.start()
        except OSError as exc:
            self.error = f"Не удалось открыть страничку для телефона: {exc}"
        self.actions = {}

    def _on_keys(self, text: str) -> str:
        try:
            added, problems = self.app.core.vpn_add(text)
        except Exception as exc:
            return f"Не добавлено: {exc}"
        if added:
            log.info("С телефона добавлено серверов: %d", len(added))
            self.received += [p.name for p in added]
            self.app.toast(f"С телефона добавлено серверов: {len(added)}")
        self.app.refresh()
        if added:
            return f"Добавлено серверов: {len(added)}"
        return "Не добавлено: " + ("; ".join(problems[:3]) if problems else "эти серверы уже есть")

    def items(self):
        out: List[Dict[str, Any]] = []
        if self.error or self.receiver.server is None:
            return [ui.text(self.error or "Время вышло — откройте окно ещё раз.", color="red"),
                    ui.buttons(ui.button("sheet.close", "Закрыть"))]
        lan = tgproxy.lan_addresses()
        if not lan:
            return [ui.text("Не найден адрес компьютера в локальной сети. Подключите компьютер к роутеру "
                            "(Wi-Fi или кабель).", color="red"), ui.buttons(ui.button("sheet.close", "Закрыть"))]
        url = f"http://{lan[0][0]}:{self.receiver.port}/{self.receiver.token}"
        left = max(0, int(self.receiver.deadline - time.time()) // 60)
        out.append(ui.text("Телефон должен быть в той же Wi-Fi-сети. Страничка открыта, пока открыто это окно "
                           f"(ещё {left} мин), и только по этой ссылке.", "muted"))
        out.append({"type": "qr", "src": _qr_data_url(url, 240), "steps": [
            "Наведите камеру телефона на QR-код и откройте ссылку.",
            "Вставьте ключи VPN или ссылку на подписку.",
            "Нажмите «Отправить на компьютер» — серверы появятся здесь."]})
        out.append(ui.row("Адрес", ui.text(url, "mono small")))
        if self.received:
            out.append(ui.text("Получено: " + ", ".join(self.received[-8:]), color="green"))
        out.append(ui.buttons(ui.button("sheet.close", "Готово", primary=True)))
        return out

    def on_close(self) -> bool:
        self.receiver.stop()
        return True
