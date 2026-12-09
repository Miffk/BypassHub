"""Состояние окна на HTML и действия: то же, что делают страницы окна Qt, но без виджетов.

Страница (webui) раз в полторы секунды спрашивает poll(страница) и рисует ответ; нажатия приходят
в act(страница, действие, значение). Долгое (включить VPN, обновить) идёт в фоне: на странице —
«занято», по окончании — всплывающее сообщение или окно с ошибкой."""
from __future__ import annotations

import collections
import hashlib
import json
import threading
import time
import traceback
from typing import Any, Callable, Deque, Dict, List, Optional

from .. import __version__, health, netcheck, palette as PL, tgproxy, vpn, winutil
from ..core import Core, UpdateInfo, VpnState
from ..log import log
from ..tgproxy import TgStatus
from ..zapret import ZapretStatus
from . import ui

NAV = [
    ("home", "Главная", "home"), ("zapret", "Zapret", "shield"), ("tg", "TG WS Proxy", "send"),
    ("vpn", "VPN", "vpn"), ("traffic", "Трафик", "route"),
    ("profiles", "Профили", "layers"), ("history", "История", "chart"), ("updates", "Обновления", "sync"), ("changelog", "Что нового", "news"),
    ("settings", "Настройки", "settings"), ("log", "Журнал", "list"),
]
PING_MAX_AGE = 300       # с: при открытии главной/VPN пинг обновляется, если старше
RECHECK_DELAY = 4.0      # с: после подключения VPN (или смены сервера) — проверить IP заново
CHECK_PERIOD = 180       # с: доступность сервисов проверяется сама, пока окно открыто
HISTORY = 24             # точек на графике задержки
SPEED_POINTS = 60        # секунд на графике скорости


class WebApp:
    STATUS_INTERVAL = 3.0

    def __init__(self, core: Core):
        self.core = core
        self.zs, self.ts, self.vs = ZapretStatus(), TgStatus(), VpnState()
        self.busy: Dict[str, str] = {}             # что сейчас занято: «zapret», «vpn», «updates»… → надпись
        self.toasts: List[Dict[str, str]] = []
        self.alerts: List[Dict[str, str]] = []     # окна с ошибкой или сообщением — покажет страница
        self.avail: Dict[str, netcheck.ServiceState] = {}
        self.ip: Optional[netcheck.PublicIp] = None
        self.problem: Optional[Dict[str, Any]] = None   # диагноз «что сломалось» для главной
        self.suggest: Optional[Dict[str, Any]] = None   # предложение: подобрать стратегию zapret
        self.autopick: Optional[Dict[str, Any]] = None  # идёт автоподбор: {i, total, name, cancel}
        self._dismissed: set = set()                    # (сеть, стратегия), для которых предложение скрыли
        self.ip_at = ""
        self.pings: Dict[str, Optional[float]] = {}
        self.pings_real = False
        self.ping_at = 0.0
        self.history: Deque[float] = collections.deque(maxlen=HISTORY)
        self.vpn_since: Optional[float] = None
        self.infos: List[UpdateInfo] = []
        self.progress: Dict[str, str] = {}         # компонент → «12.3 из 40 МБ»
        self.page_state: Dict[str, Dict[str, Any]] = collections.defaultdict(dict)  # память страниц
        self.sheet: Optional[Dict[str, Any]] = None  # окно поверх страницы (подбор стратегии, диагностика)
        self.shown = True                          # окно на экране (не в трее)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._closing = False
        self._last_check = 0.0
        self._route: Optional[tuple] = None        # куда сейчас идёт трафик (VPN, сервер) — сменился: IP заново
        self._recheck: Optional[threading.Timer] = None
        self.window: Any = None                    # окно (pywebview) — для диалогов выбора файла и показа
        self.speed_down: Deque[float] = collections.deque([0.0] * SPEED_POINTS, maxlen=SPEED_POINTS)
        self.speed_up: Deque[float] = collections.deque([0.0] * SPEED_POINTS, maxlen=SPEED_POINTS)
        self.speed_via = ""                        # «через VPN» или «всё подключение»
        self.speed_total = [0, 0]                  # скачано и отдано за сеанс (байт)
        self._speed_prev: Optional[tuple] = None
        from . import pages
        self.pages = pages

    # ------------------------------------------------------------------ фон
    def run(self, key: str, fn: Callable[[], Any], done: Optional[Callable[[Any], Any]] = None,
            busy: str = "", title: str = "") -> bool:
        """fn — в фоне; key занят, пока идёт. Ошибка — окном; done(результат) — в конце (может вернуть
        текст для всплывающего сообщения). False — уже идёт."""
        with self._lock:
            if key in self.busy:
                return False
            self.busy[key] = busy or "…"

        def work():
            try:
                result = fn()
            except BaseException as exc:  # noqa: B902
                log.error("%s: %s", title or key, exc)
                log.debug(traceback.format_exc())
                self.alert(str(exc), title or "Ошибка", "error")
            else:
                if done is not None:
                    try:
                        msg = done(result)
                        if msg:
                            self.toast(msg)
                    except Exception as exc:
                        log.error("%s: %s", title or key, exc)
            finally:
                with self._lock:
                    self.busy.pop(key, None)
                self.refresh()
        threading.Thread(target=work, daemon=True, name=f"web-{key}").start()
        return True

    def toast(self, text: str, kind: str = "") -> None:
        with self._lock:
            self.toasts.append({"text": text, "kind": kind})

    def alert(self, text: str, title: str = "BypassHub", kind: str = "") -> None:
        with self._lock:
            self.alerts.append({"text": text, "title": title, "kind": kind})

    def refresh(self) -> None:
        self._wake.set()

    def start(self) -> None:
        threading.Thread(target=self._status_loop, daemon=True, name="web-status").start()
        threading.Thread(target=self._speed_loop, daemon=True, name="web-speed").start()

    def _speed_loop(self) -> None:
        while not self._closing:
            try:
                self.sample_speed()
            except Exception as exc:
                log.debug("speed: %r", exc)
            time.sleep(1.0)

    def sample_speed(self) -> None:
        """Скорость за последнюю секунду: через адаптер VPN, если он работает, иначе — всего подключения."""
        import psutil
        from .. import awg
        nics = psutil.net_io_counters(pernic=True)
        vpn_nics = [n for n in (vpn.INTERFACE_NAME, awg.TUNNEL_NAME) if n in nics]
        if self.vs.running and vpn_nics:
            names, via = vpn_nics[:1], "через VPN"
        else:
            names = [n for n in nics if n not in vpn_nics and not n.lower().startswith(("lo", "loopback"))]
            via = "всё подключение"
        recv = sum(nics[n].bytes_recv for n in names)
        sent = sum(nics[n].bytes_sent for n in names)
        now = time.monotonic()
        prev = self._speed_prev
        self._speed_prev = (now, recv, sent, via)
        if prev is None or prev[3] != via:
            self.speed_via = via
            return
        dt = max(0.2, now - prev[0])
        down, up = max(0, recv - prev[1]) / dt, max(0, sent - prev[2]) / dt
        self.speed_down.append(down)
        self.speed_up.append(up)
        self.speed_total[0] += max(0, recv - prev[1])
        self.speed_total[1] += max(0, sent - prev[2])
        self.speed_via = via
        self.core.stats.add_traffic(max(0, recv - prev[1]), max(0, sent - prev[2]), via == "через VPN", dt)

    def stop(self) -> None:
        self._closing = True
        self._wake.set()

    def _status_loop(self) -> None:
        while not self._closing:
            try:
                zs, ts, vs = self.core.zapret.status(), self.core.tg.status(), self.core.vpn_state()
                self._apply_status(zs, ts, vs)
            except Exception as exc:
                log.debug("status: %r", exc)
            if self.shown and time.time() - self._last_check > CHECK_PERIOD:
                self.check_services()
            self._wake.wait(self.STATUS_INTERVAL)
            self._wake.clear()

    def _apply_status(self, zs: ZapretStatus, ts: TgStatus, vs: VpnState) -> None:
        route = (bool(vs.running), vs.kind if vs.running else "", vs.current if vs.running else "")
        if route != self._route:
            first = self._route is None
            self._route = route
            if not first:
                self._route_event(vs)
                # VPN подключился, отключился или сменил сервер: прежний внешний IP больше не верен —
                # проверяем заново, когда туннель устоится
                self.ip, self.ip_at = None, ""
                self._schedule_check(RECHECK_DELAY)
        if vs.running and not self.vs.running:
            self.vpn_since = time.time() * 1000
            self.history.clear()
        elif not vs.running:
            self.vpn_since = None
        if vs.running and vs.kind == "vless" and vs.delays:
            self.pings.update({k: float(v) for k, v in vs.delays.items()})
            self.pings_real = True
            cur = self.pings.get(vs.current)
            if cur:
                self.history.append(cur)
        self.zs, self.ts, self.vs = zs, ts, vs
        on_status = getattr(self, "on_status", None)
        if on_status:
            on_status(zs, ts, vs)

    def _route_event(self, vs: VpnState) -> None:
        """В историю: VPN подключился, отключился или сменил сервер."""
        if not vs.running:
            text = "VPN отключён"
        else:
            server = next((p.name for p in self.core.vpn_profiles() if p.id == vs.current), "")
            if self.vs.running:
                text = f"VPN: другой сервер — {server}" if server else "VPN переподключён"
            else:
                text = "VPN подключён" + (f" — {server}" if server else "")
        self.core.stats.event(text, "vpn")

    # ------------------------------------------------------------------ проверки
    def _tg_dc_ip(self):
        """Настройка DC → IP запущенного TG WS Proxy — по ней проверяется его путь к Telegram."""
        try:
            return tgproxy.parse_dc_ip(self.core.tg.load_config().get("dc_ip") or tgproxy.DEFAULT_CONFIG["dc_ip"])
        except Exception:
            return tgproxy.parse_dc_ip(tgproxy.DEFAULT_CONFIG["dc_ip"])

    def check_services(self) -> None:
        self._last_check = time.time()

        route = self._route

        tg_proxy = self._tg_dc_ip() if self.ts.running else None

        def work():
            states, ip = netcheck.check_services(tg_proxy=tg_proxy), netcheck.public_ip()
            # ничего не открывается — выясняем, что именно сломалось (несколько секунд)
            probes = None if ip is not None or any(st.ok or st.partial for st in states) else health.run_probes()
            return states, ip, probes

        def done(res):
            states, ip, probes = res
            self._set_problem(probes)
            self._suggest_autopick(states)
            for st in states:  # почему сервис недоступен — в журнал (только когда это меняется)
                prev = self.avail.get(st.name)
                if not st.ok and st.detail and (prev is None or prev.ok or prev.detail != st.detail):
                    log.info("%s: %s — %s", st.name, "частично" if st.partial else "недоступен", st.detail)
            self.avail = {st.name: st for st in states}
            if self._route != route:
                # пока проверяли, VPN подключился или отключился — адрес уже не тот: проверим ещё раз
                self._schedule_check(1.0)
                return
            if ip is not None:
                if self.ip is None or self.ip.country != ip.country:
                    log.info("Внешний адрес — страна %s (%s)", ip.country or "?",
                             "VPN подключён" if route and route[0] else "без VPN")
                self.ip, self.ip_at = ip, time.strftime("%H:%M")
        self.run("check", work, done, "Проверка…", "Проверка доступности")

    def _set_problem(self, probes) -> None:
        """Диагноз для главной: что сломалось и что с этим сделать (None — всё в порядке)."""
        if probes is None or "vpn" in self.busy or self.vs.reconnecting:
            problem = None  # интернет есть, или VPN как раз переподключается — не пугаем зря
        else:
            strict_offline = bool(self.vs.killswitch and not self.vs.running)
            found = health.diagnose(probes, bool(self.vs.running), strict_offline)
            problem = found.to_dict() if found else None
            if found:
                log.warning("Диагностика: %s%s", found.title, f" ({'; '.join(probes.errors[:3])})" if probes.errors else "")
        if problem is None and self.problem is not None:
            log.info("Диагностика: интернет снова работает")
        self.problem = problem

    def _suggest_autopick(self, states) -> None:
        """Discord или YouTube не открываются, хотя zapret работает (и VPN выключен) — предложить подобрать
        стратегию. Не предлагаем, если интернета нет вообще, идёт подбор или предложение уже скрыли."""
        core, zs = self.core, self.zs
        bad = [st.name for st in states if st.name in ("Discord", "YouTube") and not st.ok and not st.partial]
        key = (core.network, core.strategy)
        if (not bad or self.problem or self.autopick or self.vs.running or core.zapret_testing
                or not core.settings.get("zapret", "enabled") or not (zs.running or zs.service_installed)
                or key in self._dismissed):
            self.suggest = None
            return
        self.suggest = {"kind": "zapret_strategy", "level": "warn",
                        "title": f"{' и '.join(bad)} не открыва{'ю' if len(bad) > 1 else 'е'}тся с текущей стратегией zapret",
                        "detail": f"Стратегия {core.strategy.removesuffix('.bat')} больше не помогает — провайдер мог "
                                  "поменять блокировку. BypassHub проверит все стратегии и включит лучшую: 2–3 минуты, "
                                  "обход на это время будет прерываться.",
                        "fix": "zapret.autopick", "fix_label": "Подобрать", "dismiss": True}

    def dismiss_suggestion(self) -> None:
        self._dismissed.add((self.core.network, self.core.strategy))
        self.suggest = None

    def start_autopick(self) -> None:
        if self.autopick is not None:
            return
        cancel = threading.Event()
        self.autopick = {"i": 0, "total": 0, "name": "", "cancel": cancel}
        self.suggest = None

        def progress(i, total, name):
            if self.autopick is not None:
                self.autopick.update(i=i, total=total, name=name)

        def done(best):
            self.autopick = None
            self._schedule_check(3.0)
            if best:
                return f"Zapret: включена стратегия {best.removesuffix('.bat')} — запомнена для этой сети"
            self.alert("Ни одна стратегия не помогла. Попробуйте включить Game Filter или IPSet на странице Zapret "
                       "— или включите VPN.", "Подбор стратегии")
            return None

        def work():
            try:
                return self.core.zapret_autopick(progress, cancel)
            finally:
                self.autopick = None
        self.run("autopick", work, done, "Подбор стратегии…", "Подбор стратегии")

    def stop_autopick(self) -> None:
        if self.autopick is not None:
            self.autopick["cancel"].set()

    def home_banner(self) -> Optional[Dict[str, Any]]:
        """Что показать вверху главной: подбор идёт → его ход; иначе диагноз; иначе предложение."""
        ap = self.autopick
        if ap is not None:
            stopping = ap["cancel"].is_set()
            step = f"Проверяю {ap['i'] + 1} из {ap['total']}: {ap['name']}" if ap["total"] and ap["name"] else "Готовлюсь…"
            return {"kind": "autopick", "level": "info", "title": "Подбираю стратегию zapret",
                    "detail": ("Останавливаю после текущей стратегии…" if stopping else step)
                    + " — обход на это время прерывается.",
                    "fix": "" if stopping else "zapret.autopick.stop", "fix_label": "Остановить",
                    "progress": (ap["i"] / ap["total"]) if ap["total"] else 0.0}
        if self.problem:
            return dict(self.problem, busy="repair" in self.busy)
        return self.suggest

    def repair(self) -> None:
        def done(steps):
            self.problem = None
            self._schedule_check(3.0)  # и сразу проверить, помогло ли
            return "Готово: " + ", ".join(steps) if steps else "Готово"
        self.run("repair", self.core.repair_network, done, "Чиню…", "Починка интернета")

    def ping_servers(self, max_age: float = 0) -> None:
        core = self.core
        if not core.vpn_vless() or time.time() - self.ping_at < max_age:
            return

        def done(res):
            self.ping_at = time.time()
            if res:
                self.pings, self.pings_real = dict(res[0]), res[1]
        self.run("ping", core.vpn_ping, done, "Проверка…", "Пинг серверов")

    # ------------------------------------------------------------------ сервисы
    def toggle(self, service: str, on: Optional[bool] = None) -> None:
        core = self.core
        if service == "zapret":
            on = (not self.zs.running) if on is None else on
            self.run("zapret", core.zapret_enable if on else core.zapret_disable,
                     lambda _: self._after_toggle("Zapret", "zapret"), "Включение…" if on else "Выключение…", "Zapret")
        elif service == "tg":
            on = (not self.ts.running) if on is None else on
            self.run("tg", core.tg_enable if on else core.tg_disable,
                     lambda _: self._after_toggle("TG WS Proxy", "tg"), "Запуск…" if on else "Остановка…",
                     "TG WS Proxy")
        elif service == "vpn":
            on = (not self.vs.active) if on is None else on
            if on and not core.vpn_profiles():
                self.alert("Сначала добавьте свой сервер: вкладка VPN → вставьте ключ vless://… или ключ "
                           "AmneziaVPN vpn://…", "VPN")
                return

            def progress(component: str, done: int, total: int) -> None:
                self.busy["vpn"] = (f"Загрузка: {done / 1048576:.1f}" + (f" из {total / 1048576:.1f}" if total else "")
                                    + " МБ")
            fn = (lambda: core.vpn_enable(progress)) if on else core.vpn_disable
            self.run("vpn", fn, lambda _: self._after_toggle("VPN", "vpn"), "Подключение…" if on else "Отключение…",
                     "VPN")

    def _schedule_check(self, delay: float) -> None:
        if self._recheck is not None:
            self._recheck.cancel()
        self._recheck = threading.Timer(delay, self.check_services)
        self._recheck.daemon = True
        self._recheck.start()

    def _after_toggle(self, title: str, key: str) -> str:
        on = self.core.settings.get(key, "enabled")
        self._schedule_check(2.5)
        return f"{title} включён" if on else f"{title} выключен"

    def apply_vpn(self) -> None:
        """Настройки VPN изменились — перезапустить его, если включён."""
        if self.vs.active:
            self.run("vpn", self.core.vpn_apply, None, "Применение настроек…", "VPN")

    def select_server(self, pid: str) -> None:
        core = self.core
        if core.settings.get("vpn", "active") == pid:
            return
        core.vpn_select(pid)
        if self.vs.active:
            self.run("vpn", core.vpn_switch, None, "Переключение…", "VPN")

    def apply_zapret(self, what: str) -> None:
        if self.zs.running or self.zs.service_installed:
            self.run("zapret", self.core.zapret_apply, None, f"Применение: {what}…", "Zapret")

    # ------------------------------------------------------------------ обновления
    def run_updates(self, force_install: bool = False, background: bool = False) -> None:
        def progress(component: str, done: int, total: int) -> None:
            self.progress[component] = (f"{done / 1048576:.1f}" + (f" из {total / 1048576:.1f}" if total else "")
                                        + " МБ")

        def done(infos):
            self.progress.clear()
            self.infos = infos
            if self.core.restarting_for_update:
                self.quit()
                return ""
            pending = [i for i in infos if i.available]
            if pending and background:
                self.notify("Доступны обновления: " + ", ".join(f"{i.title} {i.latest}" for i in pending))
            return ""
        self.run("updates", lambda: self.core.update_cycle(force_install=force_install, progress=progress), done,
                 "Проверка обновлений…", "Обновления")

    # окно и трей подставляет window.py
    def notify(self, text: str) -> None:
        log.info("%s", text)

    def quit(self) -> None:
        pass

    def show_window(self) -> None:
        pass

    def open_url(self, url: str) -> None:
        winutil.open_url(url)

    def clipboard_set(self, value: str) -> None:
        pass

    def clipboard_get(self) -> str:
        return ""

    def pick_files(self, title: str, kinds: str = "", many: bool = False) -> List[str]:
        return []

    def save_file(self, title: str, name: str) -> str:
        return ""

    def apply_hotkeys(self) -> List[str]:
        return []

    # ------------------------------------------------------------------ связь со страницей
    def theme(self) -> Dict[str, Any]:
        a = self.core.settings.data["appearance"]
        mode = a.get("mode", "dark")
        if mode == "system":
            mode = PL.system_mode()
        return {"mode": mode, "accents": PL.normalize_colors(a.get("colors")), "tint": int(a.get("tint", 70)),
                "flutter": str(a.get("flutter") or "off")}

    def dots(self) -> Dict[str, bool]:
        seen = self.core.settings.get("app", "seen_changelog") or ""
        if not seen:
            self.core.settings.set("app", "seen_changelog", __version__)
            seen = __version__
        return {"changelog": seen != __version__}

    def boot(self) -> Dict[str, Any]:
        from .pages.wizard import WizardSheet, should_show
        if self.sheet is None and should_show(self.core.settings):  # до dots(): та отмечает «окно открывали»
            self.sheet = WizardSheet(self)
        expanded = self.core.settings.get("ui", "expanded") or []
        from .flutter import animations
        return {"nav": NAV, "version": __version__, "theme": self.theme(), "dots": self.dots(),
                "flutter": animations(),
                "open": {k: True for k in expanded}, "page": "home", "interval": 1500,
                "lang": self.core.settings.get("app", "lang") or "ru"}

    def poll(self, page: str) -> Dict[str, Any]:
        with self._lock:
            toasts, self.toasts = self.toasts, []
            alerts, self.alerts = self.alerts, []
        res: Dict[str, Any] = {"theme": self.theme(), "dots": self.dots(), "toasts": toasts, "alerts": alerts}
        try:
            if page == "home":
                res["home"] = self.pages.home_state(self)
                res["sheet"] = self.sheet.schema() if self.sheet else None
            else:
                schema = self.pages.build(self, page)
                if self.sheet:
                    schema["sheet"] = self.sheet.schema()
                res["page"] = schema
                res["rev"] = hashlib.sha1(json.dumps(schema, ensure_ascii=False, sort_keys=True,
                                                     default=str).encode()).hexdigest()[:16]
        except Exception:
            log.error("Страница %s:\n%s", page, traceback.format_exc())
            res["page"] = ui.page("Ошибка", [ui.notice("Не удалось показать страницу — подробности в журнале.")])
        return res

    def act(self, page: str, action: str, value: Any = None) -> Dict[str, Any]:
        try:
            return self.pages.act(self, page, action, value) or {}
        except Exception as exc:
            log.error("Действие %s/%s: %s\n%s", page, action, exc, traceback.format_exc())
            return ui.error(str(exc))
