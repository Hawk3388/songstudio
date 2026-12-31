"use strict";
// Bausteine der Oberfläche: Symbole, Menüs und Fenster im Songstudio-Design.
(function (root) {
  const SYMBOLS = "wave new open save export plus down undo redo play pause stop record back mic keys guide beat sliders more volume compare check arrow".split(" ");
  const TONES = ["light", "muted", "dark", "accent", "disabled"];

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function setIcon(node, name, tone = "light") {
    const x = SYMBOLS.indexOf(name), y = TONES.indexOf(tone);
    node.classList.add("ic");
    node.style.backgroundPosition = `${-20 * Math.max(0, x)}px ${-20 * Math.max(0, y)}px`;
    node.dataset.ic = name;
    node.dataset.tone = tone;
    return node;
  }

  function icon(name, tone) {
    return setIcon(el("i"), name, tone);
  }

  function button(text, action, cls = "field", iconName = null, tone = "light") {
    const b = el("button", "btn " + cls);
    if (iconName) b.appendChild(icon(iconName, tone));
    if (text) b.appendChild(el("span", null, text));
    if (action) b.addEventListener("click", action);
    b.type = "button";
    return b;
  }

  let openMenu = null;

  class Dropdown {
    constructor(prepare) {
      this.items = [];
      this.prepare = prepare;
      this.node = null;
    }

    add(item) { this.items.push(Object.assign({ type: "command" }, item)); return this; }
    separator() { this.items.push({ type: "separator" }); return this; }
    heading(text) { this.items.push({ type: "heading", label: text }); return this; }

    open(anchor) {
      const r = anchor.getBoundingClientRect();
      this.popup(r.left, r.bottom + 5, anchor);
    }

    popup(x, y, anchor = null) {
      if (openMenu) openMenu.dismiss();
      if (this.prepare) this.prepare(this);
      const menu = el("div", "dropdown");
      menu.setAttribute("role", "menu");
      this.rows = [];
      for (const item of this.items) {
        if (item.type === "separator") { menu.appendChild(el("div", "sep")); continue; }
        if (item.type === "heading") { menu.appendChild(el("div", "heading", typeof item.label === "function" ? item.label() : item.label)); continue; }
        const row = el("button", "item");
        row.type = "button";
        const disabled = typeof item.disabled === "function" ? item.disabled() : Boolean(item.disabled);
        const checked = typeof item.checked === "function" ? item.checked() : item.checked;
        row.disabled = disabled;
        row.appendChild(checked !== undefined ? el("span", "check", checked ? "✓" : "") : item.icon ? icon(item.icon, disabled ? "disabled" : "muted") : el("span", "gap"));
        row.appendChild(el("span", "label", typeof item.label === "function" ? item.label() : item.label));
        if (item.accel) row.appendChild(el("span", "accel", item.accel));
        row.addEventListener("click", () => { this.dismiss(); item.command(); });
        row.addEventListener("mouseenter", () => row.focus({ preventScroll: true }));
        menu.appendChild(row);
        this.rows.push(row);
      }
      document.body.appendChild(menu);
      const w = menu.offsetWidth, h = menu.offsetHeight;
      menu.style.left = Math.max(4, Math.min(x, innerWidth - w - 6)) + "px";
      menu.style.top = (y + h > innerHeight - 6 ? Math.max(4, y - h - (anchor ? anchor.offsetHeight + 10 : 0)) : y) + "px";
      this.node = menu;
      this.anchor = anchor;
      if (anchor) anchor.classList.add("open");
      openMenu = this;
      this.outside = e => { if (!menu.contains(e.target) && e.target !== anchor && !(anchor && anchor.contains(e.target))) this.dismiss(); };
      this.keys = e => {
        const index = this.rows.indexOf(document.activeElement);
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); this.dismiss(); if (anchor) anchor.focus(); }
        else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault(); e.stopPropagation();
          const enabled = this.rows.filter(r => !r.disabled);
          if (!enabled.length) return;
          const pos = enabled.indexOf(this.rows[index]);
          const next = e.key === "ArrowDown" ? enabled[(pos + 1) % enabled.length] : enabled[(pos - 1 + enabled.length) % enabled.length];
          next.focus();
        } else if (e.key !== "Enter" && e.key !== " ") {
          e.stopPropagation();
          if (!e.ctrlKey && !e.metaKey) e.preventDefault();
          this.dismiss();
        }
      };
      setTimeout(() => {
        document.addEventListener("mousedown", this.outside, true);
        document.addEventListener("keydown", this.keys, true);
        root.addEventListener("blur", this.blur = () => this.dismiss());
      });
      const first = this.rows.find(r => !r.disabled);
      if (first && !anchor) first.focus({ preventScroll: true });
    }

    dismiss() {
      if (!this.node) return;
      this.node.remove();
      this.node = null;
      if (this.anchor) this.anchor.classList.remove("open");
      document.removeEventListener("mousedown", this.outside, true);
      document.removeEventListener("keydown", this.keys, true);
      root.removeEventListener("blur", this.blur);
      if (openMenu === this) openMenu = null;
    }
  }

  const stack = [];

  /** A dialog with its own title row, like the windows of the desktop app. */
  class Window {
    constructor(title, { closable = true, width = 420 } = {}) {
      if (openMenu) openMenu.dismiss();
      this.backdrop = el("div", "backdrop");
      this.node = el("div", "window");
      this.node.style.width = width + "px";
      this.node.setAttribute("role", "dialog");
      this.node.setAttribute("aria-modal", "true");
      const head = el("div", "window-head");
      head.appendChild(el("h2", null, title));
      this.node.setAttribute("aria-label", title);
      if (closable) {
        const close = el("button", "close", "✕");
        close.type = "button";
        close.title = "Schließen (Esc)";
        close.addEventListener("click", () => this.cancel());
        head.appendChild(close);
      }
      this.body = el("div", "window-body");
      this.node.append(head, this.body);
      this.backdrop.appendChild(this.node);
      this.closable = closable;
      this.onCancel = null;
      this.keys = e => {
        if (stack[stack.length - 1] !== this) return;
        if (e.key === "Escape" && this.closable) { e.preventDefault(); e.stopPropagation(); this.cancel(); }
      };
      let drag = null;
      head.addEventListener("pointerdown", e => {
        if (e.target.closest("button")) return;
        const r = this.node.getBoundingClientRect();
        drag = { x: e.clientX - r.left, y: e.clientY - r.top };
        head.setPointerCapture(e.pointerId);
      });
      head.addEventListener("pointermove", e => {
        if (!drag) return;
        this.node.style.position = "absolute";
        this.node.style.left = Math.max(0, Math.min(innerWidth - 80, e.clientX - drag.x)) + "px";
        this.node.style.top = Math.max(0, Math.min(innerHeight - 40, e.clientY - drag.y)) + "px";
      });
      head.addEventListener("pointerup", () => { drag = null; });
    }

    present(focus) {
      this.previous = document.activeElement;
      document.body.appendChild(this.backdrop);
      stack.push(this);
      document.addEventListener("keydown", this.keys, true);
      const target = focus || this.body.querySelector("input:not([type=checkbox]), select, .btn.accent") || this.body.querySelector("button");
      if (target) setTimeout(() => target.focus(), 0);
      return this;
    }

    cancel() {
      if (this.onCancel) this.onCancel();
      this.dismiss();
    }

    dismiss() {
      if (!this.backdrop.isConnected) return;
      this.backdrop.remove();
      document.removeEventListener("keydown", this.keys, true);
      const i = stack.indexOf(this);
      if (i >= 0) stack.splice(i, 1);
      if (this.previous && this.previous.focus) this.previous.focus();
    }

    buttons(list) {
      const row = el("div", "window-buttons");
      for (const b of list) row.appendChild(b);
      this.body.appendChild(row);
      return row;
    }
  }

  function anyWindow() {
    return stack.length > 0;
  }

  /** choices: [[label, value, accent?]]. Resolves with the value, or null when closed. */
  function message(title, text, choices = [["OK", true, true]]) {
    return new Promise(resolve => {
      const win = new Window(title);
      for (const line of String(text).split("\n")) win.body.appendChild(el("p", "text", line));
      win.onCancel = () => resolve(null);
      let focus = null;
      win.buttons(choices.map(([label, value, accent]) => {
        const b = button(label, () => { win.dismiss(); resolve(value); }, accent ? "accent" : "field");
        if (accent) focus = b;
        return b;
      }));
      win.present(focus);
    });
  }

  function prompt(title, caption, value = "") {
    return new Promise(resolve => {
      const win = new Window(title);
      win.body.appendChild(el("label", "caption", caption));
      const input = el("input", "text-input");
      input.value = value;
      input.maxLength = 60;
      win.body.appendChild(input);
      const accept = () => {
        const v = input.value.trim();
        if (!v) { input.focus(); return; }
        win.dismiss();
        resolve(v);
      };
      input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); accept(); } });
      win.onCancel = () => resolve(null);
      win.buttons([button("Abbrechen", () => win.cancel()), button("Übernehmen", accept, "accent")]);
      win.present(input);
      setTimeout(() => input.select(), 0);
    });
  }

  function choose(accept, multiple = false) {
    return new Promise(resolve => {
      const input = document.createElement("input");
      input.type = "file";
      input.accept = accept;
      input.multiple = multiple;
      input.style.display = "none";
      input.addEventListener("change", () => { resolve(Array.from(input.files || [])); input.remove(); });
      input.addEventListener("cancel", () => { resolve([]); input.remove(); });
      document.body.appendChild(input);
      input.click();
    });
  }

  function download(parts, name, type) {
    const blob = new Blob(parts, { type });
    const url = URL.createObjectURL(blob);
    const a = el("a");
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }

  root.SW.ui = { el, icon, setIcon, button, Dropdown, Window, message, prompt, choose, download, anyWindow, SYMBOLS };
})(window);
