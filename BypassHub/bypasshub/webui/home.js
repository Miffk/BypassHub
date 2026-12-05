// Главная: VPN крупно, сервисы, быстрые настройки, серверы, подключение, доступность, обновления.
"use strict";

window.Home = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const pingClass = (ms) => (ms == null ? "" : ms < 150 ? "g" : ms < 350 ? "y" : "r");
  let since = null;

  const html = () => `
    <header class="page-head">
      <div><h1>Главная</h1><p class="summary" id="summary"></p></div>
      <div class="head-right">
        <button class="upd-pill" id="upd-pill" data-page="updates"></button>
        <button class="btn" data-act="check" id="check">${icon("refresh")}Проверить</button>
      </div>
    </header>
    <section class="card problem" id="problem" hidden></section>
    <div class="top-row">
    <section class="card hero" id="hero">
      <button class="power" data-act="vpn" aria-label="Включить или выключить VPN"><span class="ring"></span>
        <span class="core">${icon("power")}</span></button>
      <div class="hero-body">
        <div class="hero-top"><span class="eyebrow">VPN</span><span class="timer" id="timer"></span></div>
        <div class="hero-status" id="hero-status"></div>
        <div class="hero-server" id="hero-server"></div>
        <div class="chips" id="chips"></div>
      </div>
    </section>
    <div class="mini-col">
      <section class="card mini" id="mini-zapret" data-act="zapret" role="button" aria-label="Включить или выключить Zapret"></section>
      <section class="card mini" id="mini-tg" data-act="tg" role="button" aria-label="Включить или выключить TG WS Proxy"></section>
    </div>
    </div>
    <div class="grid mid">
      <section class="card servers">
        <div class="card-head"><h2>Серверы</h2>
          <button class="btn small" data-act="ping" id="ping">Проверить пинг</button></div>
        <div class="server-list" id="servers"></div>
      </section>
      <div class="col">
        <section class="card quick">
          <h2>Быстрые настройки VPN</h2>
          <label class="switch-row"><span>Российское — напрямую</span>
            <input type="checkbox" class="switch" data-toggle="ru_direct" id="q-ru"></label>
          <label class="switch-row"><span>Kill switch: без VPN — без интернета</span>
            <input type="checkbox" class="switch" data-toggle="killswitch" id="q-ks"></label>
          <label class="switch-row"><span>Строгий режим: и при выключенном VPN</span>
            <input type="checkbox" class="switch" data-toggle="strict" id="q-strict"
              data-confirm-on="Строгий режим: пока VPN выключен, интернет будет закрыт для всех программ, кроме BypassHub и локальной сети. Он откроется, когда вы включите VPN или закроете BypassHub.&#10;&#10;Включить?"></label>
        </section>
        <section class="card speed" id="speed"></section>
      </div>
    </div>
    <section class="card avail"><h2>Доступность</h2>
      <div class="avail-row"><div class="avail-svcs" id="avail"></div>
        <div class="status-tile" id="st-zapret" data-page="zapret"></div>
        <div class="status-tile" id="st-tg" data-page="tg"></div></div>
    </section>`;

  function hero(v) {
    const el = document.getElementById("hero");
    el.classList.toggle("on", v.on && !v.busy);
    el.classList.toggle("busy", !!v.busy);
    document.getElementById("hero-status").textContent = v.status;
    morph(document.getElementById("hero-server"), v.server
      ? icon("vpn") + `<span>${esc(v.server)}</span>` + (v.on && v.ping ? `<span class="ping ${pingClass(v.ping)}">${Math.round(v.ping)} мс</span>` : "")
      : "");
    morph(document.getElementById("chips"), v.on && !v.busy
      ? (v.chips || []).map((c) => `<span class="chip">${c === "kill switch" ? icon("lock") : ""}${esc(c)}</span>`).join("")
      : `<p class="hint">${esc(v.hint || "Нажмите на кнопку, чтобы подключиться")}</p>`);
    since = v.on && !v.busy && v.since ? v.since : null;
    tick();
  }

  function tick() {
    const t = document.getElementById("timer");
    if (!t) return;
    if (!since) { t.textContent = ""; return; }
    const sec = Math.max(0, Math.floor((Date.now() - since) / 1000));
    const pad = (n) => String(n).padStart(2, "0");
    t.textContent = `подключено ${pad(Math.floor(sec / 3600))}:${pad(Math.floor(sec % 3600 / 60))}:${pad(sec % 60)}`;
  }

  function mini(id, title, t) {
    const el = document.getElementById(id);
    el.classList.toggle("on", !!t.on && !t.warn);
    el.classList.toggle("warn", !!t.warn);
    el.classList.toggle("busy", !!t.busy);
    morph(el, `<span class="mini-core">${icon("power")}</span><span class="mini-label">${title}</span>`);
  }

  function statusTile(id, title, ic, t, sub) {
    const el = document.getElementById(id);
    el.classList.toggle("on", !!t.on);
    morph(el, `<div class="squircle">${icon(ic)}</div>
      <div class="st-body"><div class="st-title">${title}</div>
        <div class="state ${t.warn ? "warn" : ""}"><i></i>${esc(t.status)}</div>
        <div class="sub" title="${esc(sub)}">${esc(sub)}</div></div>`);
  }

  function servers(list) {
    const el = document.getElementById("servers");
    morph(el, list.length ? list.map((sv) => `
      <div class="server ${sv.active ? "active" : ""}" data-server="${esc(sv.id)}">
        <div class="flag">${sv.id === "auto" ? icon("bolt") : esc(sv.code || "—")}</div>
        <div class="grow"><div class="name">${esc(sv.name)}</div><div class="kind">${esc(sv.kind)}</div></div>
        ${sv.now ? `<span class="now">сейчас</span>` : ""}
        ${sv.ping != null ? `<span class="ping ${pingClass(sv.ping)}">${sv.ping === false ? "нет ответа" : Math.round(sv.ping) + " мс"}</span>` : ""}
      </div>`).join("")
      : `<div class="empty"><p>Серверов пока нет — добавьте ключ VLESS, Hysteria2 или AmneziaVPN.</p>
         <button class="btn small primary" data-page="vpn">Добавить сервер</button></div>`);
  }

  const fmt = (bps) => {
    const v = bps * 8;  // скорость — в битах, как у провайдеров
    if (v >= 1e9) return [(v / 1e9).toFixed(1), "Гбит/с"];
    if (v >= 1e6) return [(v / 1e6).toFixed(v >= 1e8 ? 0 : 1), "Мбит/с"];
    if (v >= 1e3) return [(v / 1e3).toFixed(0), "Кбит/с"];
    return [String(Math.round(v)), "бит/с"];
  };
  const size = (b) => (b >= 1e9 ? (b / 1e9).toFixed(2) + " ГБ" : b >= 1e6 ? (b / 1e6).toFixed(1) + " МБ"
    : (b / 1e3).toFixed(0) + " КБ");

  function chart(down, up) {
    const w = 300, h = 74, n = down.length;
    const max = Math.max(1, ...down, ...up) * 1.1;
    const path = (d) => d.map((v, i) => (i ? "L" : "M") + (i * w / (n - 1)).toFixed(1) + " " + (h - v / max * h).toFixed(1)).join(" ");
    const pd = path(down), pu = path(up);
    return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" class="speed-chart">
      <defs><linearGradient id="gd" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--accent-2)" stop-opacity=".45"/>
      <stop offset="1" stop-color="var(--accent-2)" stop-opacity="0"/></linearGradient></defs>
      <path d="${pd} L${w} ${h} L0 ${h} Z" fill="url(#gd)"/>
      <path d="${pd}" fill="none" stroke="var(--accent-2)" stroke-width="2" stroke-linejoin="round"/>
      <path d="${pu}" fill="none" stroke="var(--accent-3)" stroke-width="1.6" stroke-linejoin="round" stroke-dasharray="4 3" opacity=".9"/>
    </svg>`;
  }

  function speed(sp) {
    if (!sp) return;
    const d = sp.down || [], u = sp.up || [];
    const [dv, du] = fmt(d[d.length - 1] || 0), [uv, uu] = fmt(u[u.length - 1] || 0);
    morph(document.getElementById("speed"), `<div class="card-head" style="margin:0"><h2>Скорость</h2>
        <span class="via">${esc(sp.via)}</span></div>
      <div class="rates"><div class="rate down">${icon("download")}<b>${dv}</b><small>${du}</small></div>
        <div class="rate up">${icon("download")}<b>${uv}</b><small>${uu}</small></div></div>
      ${chart(d, u)}
      <div class="speed-foot"><span>за сеанс: ↓ ${size(sp.total[0])} · ↑ ${size(sp.total[1])}</span>
        ${sp.ip ? `<span>${esc(sp.ip)}</span>` : ""}</div>`);
  }

  function avail(items) {
    const label = { ok: "Доступен", part: "Частично", bad: "Недоступен", wait: "Проверка…", none: "Не проверено" };
    morph(document.getElementById("avail"), items.map((a) => {
      const pct = a.ms == null ? (a.state === "part" ? 45 : a.state === "bad" ? 8 : 0) : Math.max(8, 100 - a.ms / 4);
      return `<div class="svc ${a.state}"><div class="squircle">${icon(a.icon)}</div>
        <div style="flex:1;min-width:0"><div class="n"><span>${esc(a.name)}</span>${a.ms != null ? `<small>${Math.round(a.ms)} мс</small>` : ""}</div>
        <div class="s">${label[a.state] || "—"}</div>
        <div class="bar"><span style="width:${pct}%"></span></div></div></div>`;
    }).join(""));
  }

  function updates(u) {
    const pending = u.pending || [];
    const el = document.getElementById("upd-pill");
    el.classList.toggle("pending", pending.length > 0);
    el.title = pending.length ? "Открыть обновления" : `BypassHub ${u.version || ""}`;
    morph(el, `<i></i>${pending.length ? "Доступно: " + pending.map(esc).join(", ") : esc(u.note || "Всё актуально")}`);
  }

  function problem(p) {
    const el = document.getElementById("problem");
    el.hidden = !p;
    if (!p) return;
    el.classList.toggle("warn", p.level === "warn");
    el.classList.toggle("info", p.level === "info");
    const ic = p.kind === "autopick" || p.kind === "zapret_strategy" ? "shield" : p.level === "warn" ? "lock" : "stethoscope";
    morph(el, `<div class="squircle">${icon(ic)}</div>
      <div class="pr-body"><div class="pr-title">${esc(p.title)}</div><div class="pr-detail">${esc(p.detail)}</div>
        ${p.progress != null ? `<div class="progress"><span style="width:${Math.round(p.progress * 100)}%"></span></div>` : ""}</div>
      ${p.dismiss ? `<button class="btn" data-act="problem.dismiss">Не сейчас</button>` : ""}
      ${p.fix ? `<button class="btn primary" data-act="${esc(p.fix)}" ${p.busy ? "disabled" : ""}>${p.busy ? "Чиню…" : esc(p.fix_label)}</button>` : ""}`);
  }

  function render(s) {
    const on = [["VPN", s.vpn.on], ["Zapret", s.zapret.on], ["TG WS Proxy", s.tg.on]].filter((x) => x[1]).map((x) => x[0]);
    document.getElementById("summary").textContent = on.length ? "Работает: " + on.join(", ")
      : "Всё выключено — нажмите на сервис, чтобы включить";
    const check = document.getElementById("check");
    check.disabled = !!s.checking;
    morph(check, icon("refresh") + (s.checking ? "Проверка…" : "Проверить"));
    const ping = document.getElementById("ping");
    ping.disabled = !!s.pinging;
    ping.textContent = s.pinging ? "Проверка…" : "Проверить пинг";
    problem(s.problem);
    hero(s.vpn);
    mini("mini-zapret", "Zapret", s.zapret);
    mini("mini-tg", "TG прокси", s.tg);
    // в плитках внизу — без повторов заголовка: «Стратегия general (ALT9)» → «general (ALT9)»
    statusTile("st-zapret", "Стратегия", "shield", s.zapret, (s.zapret.sub || "").replace(/^Стратегия\s+/, ""));
    statusTile("st-tg", "Прокси", "send", s.tg, (s.tg.sub || "").replace(/^Прокси\s+/, ""));
    document.getElementById("q-ru").checked = !!s.quick.ru;
    document.getElementById("q-ks").checked = !!s.quick.ks;
    const strict = document.getElementById("q-strict");
    strict.checked = !!s.quick.strict;
    strict.disabled = !!s.quick.lockdown;  // включён сверхстрогим режимом — выключается только там
    strict.title = s.quick.lockdown ? "Включён сверхстрогим режимом (Настройки → Режим разработчика)" : "";
    servers(s.servers || []);
    speed(s.speed);
    avail(s.avail || []);
    updates(s.updates || {});
  }

  setInterval(tick, 1000);
  return { html, render };
})();
