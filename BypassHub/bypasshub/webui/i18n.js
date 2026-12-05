// Язык интерфейса. Страницы описывает программа по-русски; на английском перевод подставляется здесь:
// в текст и подсказки (title, placeholder, aria-label) перед показом (morph) и во всё, что появилось иначе
// (главная, всплывающие сообщения, окна подтверждения). Значения data-* не трогаются — действия работают как прежде.
// Сначала ищется фраза целиком, затем её части (длинные раньше коротких): так переводятся и сообщения,
// собранные из кусков («Профиль «Дом» включён»). Если перевести удалось меньше двух третей фразы (например,
// записи «Что нового» — они только по-русски), она остаётся русской целиком.
"use strict";

window.I18n = (() => {
  let dict = null;      // null — русский, перевод не нужен
  let re = null;
  const CYR = /[А-Яа-яЁё]/;
  const ATTRS = ["title", "placeholder", "aria-label", "alt"];
  const escRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

  function setLang(lang) {
    dict = lang === "en" ? (window.I18N_EN || {}) : null;
    document.documentElement.lang = dict ? "en" : "ru";
    if (!dict) { re = null; return; }
    const parts = Object.keys(dict).filter((k) => CYR.test(k))
      .sort((a, b) => b.length - a.length)
      .map((k) => (CYR.test(k[0]) ? "(?<![А-Яа-яЁё])" : "") + escRe(k) + (CYR.test(k[k.length - 1]) ? "(?![А-Яа-яЁё])" : ""));
    re = new RegExp(parts.join("|"), "g");
  }

  function t(s) {
    if (!dict || !s || !CYR.test(s)) return s;
    const core = s.trim();
    if (dict[core] !== undefined) return s.replace(core, dict[core]);
    const out = s.replace(re, (m) => dict[m] ?? m);
    // переведено меньше двух третей — лучше оставить фразу целиком по-русски, чем мешать языки
    return cyr(out) * 3 > cyr(s) ? s : out;
  }

  const cyr = (s) => (s.match(/[А-Яа-яЁё]/g) || []).length;

  function tree(root) {
    if (!dict || !root) return root;
    if (root.nodeType === 3) { const v = t(root.nodeValue); if (v !== root.nodeValue) root.nodeValue = v; return root; }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.parentNode && /^(SCRIPT|STYLE|TEXTAREA)$/.test(n.parentNode.nodeName)) continue;
      const v = t(n.nodeValue);
      if (v !== n.nodeValue) n.nodeValue = v;
    }
    if (root.nodeType === 1) attrs(root);
    if (root.querySelectorAll) root.querySelectorAll("[title],[placeholder],[aria-label],[alt]").forEach(attrs);
    return root;
  }

  function attrs(el) {
    for (const a of ATTRS) {
      const old = el.getAttribute(a);
      if (old && CYR.test(old)) { const v = t(old); if (v !== old) el.setAttribute(a, v); }
    }
  }

  // всё, что попало на страницу не через morph
  let observer = null;
  function watch() {
    if (!dict) return;
    tree(document.body);
    if (observer) return;
    observer = new MutationObserver((list) => {
      for (const m of list) {
        if (m.type === "characterData") tree(m.target);
        else if (m.type === "attributes") attrs(m.target);
        else m.addedNodes.forEach((n) => (n.nodeType === 1 || n.nodeType === 3) && tree(n));
      }
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true,
      attributeFilter: ATTRS });
  }

  return { setLang, t, tree, watch, get on() { return !!dict; } };
})();
