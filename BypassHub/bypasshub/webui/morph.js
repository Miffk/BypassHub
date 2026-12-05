// Обновление без мерцания: вместо замены всего блока (innerHTML) меняем только то, что отличается.
// Узлы, которые не изменились, остаются на месте — не перезапускаются анимации и переходы,
// не перерисовывается размытое «стекло», не сбрасываются прокрутка и фокус.
"use strict";

window.morph = (() => {
  const same = (a, b) => a.nodeType === b.nodeType && a.nodeName === b.nodeName &&
    (a.nodeType !== 1 || (a.id || "") === (b.id || ""));

  function attrs(a, b) {
    for (const { name } of Array.from(a.attributes)) if (!b.hasAttribute(name)) a.removeAttribute(name);
    for (const { name, value } of Array.from(b.attributes)) if (a.getAttribute(name) !== value) a.setAttribute(name, value);
  }

  function formState(a, b) {
    const focused = a === document.activeElement;
    if (a.tagName === "INPUT") {
      if (a.type === "checkbox" || a.type === "radio") a.checked = b.hasAttribute("checked");
      else if (!focused) { const v = b.getAttribute("value") ?? ""; if (a.value !== v) a.value = v; }
    } else if (a.tagName === "TEXTAREA") {
      if (!focused && a.value !== b.value) a.value = b.value;
    } else if (a.tagName === "SELECT") {
      if (!focused && a.value !== b.value) a.value = b.value;
    }
  }

  function node(a, b) {
    if (a.nodeType === 3 || a.nodeType === 8) {
      if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue;
      return;
    }
    attrs(a, b);
    children(a, b);
    formState(a, b);
  }

  function children(oldParent, newParent) {
    const olds = Array.from(oldParent.childNodes);
    const news = Array.from(newParent.childNodes);
    for (let i = 0; i < news.length; i++) {
      const a = olds[i], b = news[i];
      if (!a) oldParent.appendChild(b);
      else if (same(a, b)) node(a, b);
      else oldParent.replaceChild(b, a);
    }
    for (let i = news.length; i < olds.length; i++) oldParent.removeChild(olds[i]);
  }

  // el — что обновить, html — новое содержимое (как для innerHTML)
  return function morph(el, html) {
    if (!el) return;
    const tpl = document.createElement("template");
    tpl.innerHTML = html;
    if (window.I18n) I18n.tree(tpl.content);   // перевод — до сравнения, чтобы не менять текст туда-обратно
    children(el, tpl.content);
  };
})();
