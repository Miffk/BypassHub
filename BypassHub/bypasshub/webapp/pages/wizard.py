"""Мастер первого запуска: пара вопросов — и BypassHub сам скачивает и включает нужное.

Шаги: что нужно (zapret, Telegram, VPN, автозапуск) → ключ VPN (если нужен) → настройка с ходом по пунктам
(скачать, включить, подобрать стратегию zapret для этой сети) → что дальше. Закрыть можно на любом шаге —
всё настраивается и потом, на своих страницах."""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

from ... import winutil
from ...log import log
from .. import ui
from .sheets import Sheet

COLORS = {"wait": "muted", "run": "yellow", "ok": "green", "skip": "muted", "fail": "red"}
DOWNLOAD_TIMEOUT = 15 * 60  # с: дольше компоненты не скачиваются — значит, не скачаются


def should_show(settings) -> bool:
    """Показать мастер: программа запущена впервые (или закрылась, не дойдя до конца мастера). У тех, кто
    BypassHub уже пользовался (окно открывали, компоненты скачаны или серверы добавлены), мастер не появляется."""
    done = settings.get("app", "wizard_done")
    if done is None:  # первый запуск этой версии: решаем один раз
        used = (settings.get("app", "seen_changelog") or settings.get("zapret", "installed_version")
                or settings.get("tg", "installed_version") or settings.get("vpn", "profiles"))
        done = bool(used)
        settings.set("app", "wizard_done", done)
    return not done


class WizardSheet(Sheet):
    title = "Добро пожаловать в BypassHub"

    def __init__(self, app):
        super().__init__(app)
        self.step = "start"
        self.want: Dict[str, bool] = {"zapret": True, "pick": True, "tg": True, "vpn": False, "autostart": True}
        self.key = ""
        self.rows: Dict[str, List[str]] = {}    # пункт → [название, состояние, подробности]
        self.order: List[str] = []
        self.progress = 0.0
        self.running = False
        self.cancel = threading.Event()
        self.vpn_added = 0
        self.notes: List[str] = []
        self.actions = {"sheet.next": self._next, "sheet.skip": self._skip, "sheet.key": self._key,
                        "sheet.paste": self._paste, "sheet.nokey": lambda v: self._key({"w.key": ""}),
                        "sheet.stoppick": self._stop_pick, "sheet.done": self._finish, "sheet.tg": self._tg,
                        "sheet.vpn": self._vpn}

    # ------------------------------------------------------------------ что нарисовать
    TITLES = {"start": "Добро пожаловать в BypassHub", "vpnkey": "Ключ VPN", "work": "Настраиваю BypassHub",
              "done": "Всё готово"}

    def schema(self) -> Dict[str, Any]:
        return {"title": self.TITLES.get(self.step, self.title), "items": self.items()}

    def items(self) -> List[Dict[str, Any]]:
        return getattr(self, "_" + self.step)()

    def _start(self):
        from .settings import lang_choice
        w = self.want
        return [
            lang_choice(self.app.core.settings),
            ui.text("Ответьте на пару вопросов — BypassHub сам скачает и включит нужное. Потом всё можно поменять "
                    "на своих страницах.", "muted"),
            ui.toggle("w.zapret", "Discord, YouTube и другие заблокированные сайты", w["zapret"], local=True,
                      hint="zapret — обход блокировок без VPN: скорость не падает, российские сайты открываются как "
                           "обычно."),
            ui.toggle("w.pick", "Сразу подобрать стратегию zapret для моей сети", w["pick"], local=True,
                      hint="BypassHub проверит все стратегии и включит ту, с которой открывается больше всего. "
                           "2–3 минуты."),
            ui.toggle("w.tg", "Telegram", w["tg"], local=True,
                      hint="TG WS Proxy — Telegram без VPN, через прокси на этом компьютере."),
            ui.toggle("w.vpn", "VPN — у меня есть ключ", w["vpn"], local=True,
                      hint="vless://, vpn:// (AmneziaVPN) или ссылка на подписку. Нужен для того, чему zapret не "
                           "помогает, и чтобы сменить страну."),
            ui.toggle("w.autostart", "Запускать BypassHub при включении компьютера", w["autostart"], local=True,
                      hint="Обход и прокси будут работать сразу после включения, без запуска вручную."),
            ui.buttons(ui.button("sheet.next", "Далее", primary=True, collect=True),
                       ui.button("sheet.skip", "Пропустить — настрою сам")),
        ]

    def _vpnkey(self):
        return [
            ui.text("Вставьте ключ от своего VPN-сервера — его выдаёт VPN-сервис или тот, кто настроил вам сервер. "
                    "Никому его не показывайте: по ключу подключается любой.", "muted"),
            dict(ui.field("w.key", self.key, placeholder="vless://…, vpn://… или ссылка на подписку", mono=True,
                          buttons=[ui.button("sheet.paste", "Вставить", icon="copy", tip="Вставить из буфера обмена")]),
                 submit="sheet.key"),
            ui.buttons(ui.button("sheet.key", "Дальше", primary=True, collect=True),
                       ui.button("sheet.nokey", "Без VPN")),
        ]

    def _work(self):
        rows = []
        for key in self.order:
            title, state, detail = self.rows[key]
            mark = {"ok": "✓ ", "fail": "✕ ", "run": "… "}.get(state, "")
            rows.append({"id": key, "title": title, "right": mark + detail, "rightColor": COLORS.get(state),
                         "active": state == "run"})
        picking = self.rows.get("pick", ["", ""])[1] == "run"
        return [
            ui.text("Настраиваю — окно можно не закрывать, это займёт пару минут." if self.running else
                    "Готово.", "muted"),
            {"type": "progress", "value": self.progress},
            {"type": "list", "id": "wizard", "rows": rows},
            ui.buttons(ui.button("sheet.stoppick", "Пропустить подбор", disabled=self.cancel.is_set())
                       if picking else None,
                       ui.button("sheet.done", "Дальше", primary=True, disabled=self.running)),
        ]

    def _done(self):
        core = self.app.core
        items = [ui.text("BypassHub настроен. Всё, что включено, видно на главной: там же — проверка, какие "
                         "сайты открываются, и кнопка «Починить», если что-то сломается.", "muted")]
        items += [ui.text("• " + n) for n in self.notes]
        btns = []
        if self.want["tg"] and core.tg.is_installed():
            btns.append(ui.button("sheet.tg", "Подключить Telegram", icon="send"))
        if self.vpn_added and core.vpn_profiles():
            btns.append(ui.button("sheet.vpn", "Включить VPN", icon="vpn"))
        btns.append(ui.button("sheet.close", "Готово", primary=True))
        return items + [ui.buttons(*btns)]

    # ------------------------------------------------------------------ кнопки
    def _next(self, form):
        form = form if isinstance(form, dict) else {}
        for k in self.want:
            if f"w.{k}" in form:
                self.want[k] = bool(form[f"w.{k}"])
        self.step = "vpnkey" if self.want["vpn"] else "work"
        if self.step == "work":
            self._run()
        return {}

    def _key(self, form):
        self.key = str((form or {}).get("w.key", "") if isinstance(form, dict) else form or "").strip()
        if not self.key:
            self.want["vpn"] = False
        self.step = "work"
        self._run()
        return {"clear": ["w.key"]}

    def _paste(self, _):
        text = self.app.clipboard_get().strip()
        if not text:
            return ui.info("Буфер обмена пуст — скопируйте ключ и нажмите ещё раз.")
        self.key = text
        return {"clear": ["w.key"]}

    def _skip(self, _):
        self._mark_done()
        self.app.sheet = None
        return ui.done("Мастер можно запустить снова: Настройки → «Мастер первого запуска»")

    def _stop_pick(self, _):
        self.cancel.set()
        return {}

    def _finish(self, _):
        self.step = "done"
        return {}

    def _tg(self, _):
        from .home import _tg_open
        return _tg_open(self.app, None)

    def _vpn(self, _):
        self.app.sheet = None
        self.app.toggle("vpn", True)
        return {}

    def on_close(self) -> bool:
        if self.running:  # идёт настройка: закрывается, когда закончит текущий пункт
            self.cancel.set()
            return False
        self._mark_done()
        return True

    def _mark_done(self):
        self.app.core.settings.set("app", "wizard_done", True)

    # ------------------------------------------------------------------ настройка
    def _row(self, key: str, state: str, detail: str = "") -> None:
        self.rows[key][1:] = [state, detail]
        self.app.refresh()

    def _run(self) -> None:
        w, core = self.want, self.app.core
        plan = [("autostart", "Запуск вместе с компьютером", w["autostart"]),
                ("vpn", "VPN: серверы из ключа", w["vpn"] and bool(self.key)),
                ("download", "Скачать компоненты", w["zapret"] or w["tg"]),
                ("zapret", "Zapret", w["zapret"]),
                ("tg", "TG WS Proxy", w["tg"]),
                ("pick", "Стратегия zapret для этой сети", w["zapret"] and w["pick"])]
        self.order = [k for k, _, on in plan if on]
        self.rows = {k: [title, "wait", ""] for k, title, on in plan if on}
        self.running = bool(self.order)
        if not self.order:
            self._mark_done()
            self.step = "done"
            return
        log.info("Мастер первого запуска: %s", ", ".join(self.order))
        threading.Thread(target=self._work_thread, daemon=True, name="wizard").start()

    def _work_thread(self) -> None:
        steps = {"autostart": self._do_autostart, "vpn": self._do_vpn, "download": self._do_download,
                 "zapret": self._do_zapret, "tg": self._do_tg, "pick": self._do_pick}
        try:
            for n, key in enumerate(self.order):
                self.progress = n / len(self.order)
                if self.cancel.is_set() and key != "pick":
                    self._row(key, "skip", "пропущено")
                    continue
                self._row(key, "run", "")
                try:
                    state, detail = steps[key]()
                except Exception as exc:
                    log.error("Мастер: %s: %s", key, exc)
                    state, detail = "fail", str(exc)[:120]
                self._row(key, state, detail)
        finally:
            self.progress = 1.0
            self.running = False
            self._mark_done()
            self.app._schedule_check(2.0)
            self.app.refresh()

    def _do_autostart(self):
        winutil.set_autostart(True)
        self.app.core.settings.set("app", "autostart", True)
        self.app.page_state["settings"]["autostart"] = True
        return "ok", "включено"

    def _do_vpn(self):
        added, problems = self.app.core.vpn_add(self.key)
        self.vpn_added = len(added)
        if added:
            self.notes.append(f"VPN: добавлено серверов — {len(added)}. Включается переключателем на главной.")
            return "ok", f"добавлено: {len(added)}"
        if problems:
            self.notes.append("VPN: ключ не подошёл — " + problems[0] + ". Добавить можно на странице VPN.")
            return "fail", problems[0][:120]
        return "ok", "уже были в списке"

    def _need(self):
        core, w = self.app.core, self.want
        return [c for c, on in (("zapret", w["zapret"]), ("tg", w["tg"]))
                if on and not getattr(core, c).is_installed()]

    def _do_download(self):
        app = self.app
        if not self._need():
            return "ok", "уже скачаны"
        if "updates" not in app.busy:
            app.run_updates()
        deadline = time.monotonic() + DOWNLOAD_TIMEOUT
        time.sleep(0.5)
        while "updates" in app.busy and time.monotonic() < deadline:
            got = "; ".join(f"{c}: {p}" for c, p in app.progress.items())
            if got != self.rows["download"][2]:
                self._row("download", "run", got)
            time.sleep(0.5)
        missing = self._need()
        if missing:
            self.notes.append("Не всё скачалось — проверьте интернет и нажмите «Проверить обновления» на странице "
                              "«Обновления».")
            return "fail", "не скачано: " + ", ".join("zapret" if m == "zapret" else "TG WS Proxy" for m in missing)
        return "ok", "готово"

    def _do_zapret(self):
        core = self.app.core
        if not core.zapret.is_installed():
            return "skip", "не скачан"
        core.zapret_enable()
        return "ok", "включён · " + core.strategy.removesuffix(".bat")

    def _do_tg(self):
        core = self.app.core
        if not core.tg.is_installed():
            return "skip", "не скачан"
        core.tg_enable()
        self.notes.append("Telegram: нажмите «Подключить Telegram» — Telegram спросит, включить ли прокси. "
                          "Нажмите «Подключить».")
        return "ok", "запущен"

    def _do_pick(self):
        core = self.app.core
        if self.cancel.is_set():
            return "skip", "пропущено"
        if not core.zapret.is_installed() or not core.settings.get("zapret", "enabled"):
            return "skip", "zapret не включён"

        def progress(i, total, name):
            self.progress = (len(self.order) - 1 + i / max(1, total)) / len(self.order)
            self._row("pick", "run", f"{i + 1} из {total}: {name.removesuffix('.bat')}")
        best: Optional[str] = core.zapret_autopick(progress, self.cancel)
        if best:
            self.notes.append(f"Zapret: стратегия {best.removesuffix('.bat')} — запомнена для этой сети. В другой "
                              "сети BypassHub предложит подобрать заново, если что-то перестанет открываться.")
            return "ok", best.removesuffix(".bat")
        if self.cancel.is_set():
            return "skip", "остановлено — оставлена " + core.strategy.removesuffix(".bat")
        self.notes.append("Zapret: ни одна стратегия не открыла всё. Попробуйте Game Filter или IPSet на странице "
                          "Zapret — или включите VPN.")
        return "fail", "ни одна не помогла"
