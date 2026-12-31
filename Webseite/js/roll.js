"use strict";
// Piano-Roll für Bass- und Melodiespuren, angelehnt an Studioquelle/pianoroll.py.
(function (root) {
  const M = root.SW.model, U = root.SW.ui, B = root.SW.boardConst;
  const RATE = M.RATE;
  const KEY = 90, RULER = 38, ROW = 22;
  const BLACK = new Set([1, 3, 6, 8, 10]);
  const GRIDS = { "1/4": 1, "1/8": 2, "1/16": 4, "1/32": 8, "Triolen": 3 };
  const TOUCH = { "Sanft": 32, "Leise": 55, "Normal": 96, "Kräftig": 124 };
  const LOAD_SOUND = "Klang laden …";
  const HINTS = {
    draw: "Klick setzt Note · Ränder ziehen ändert Anfang oder Ende · Markierte Noten gemeinsam ziehen · Rechts ziehen löscht",
    select: "Rahmen ziehen markiert · Markierte Noten ziehen oder mit Pfeiltasten verschieben · Strg+D wiederholt · Entf löscht",
  };

  class Roll {
    constructor(app, node) {
      this.app = app;
      this.node = node;
      this.row = -1;
      this.top = 72;
      this.start = 0;
      this.ppb = 80;
      this.division = 4;
      this.velocity = 96;
      this.curve = [];  // for new notes, like the velocity
      this.selection = new Set();
      this.mouse = null;
      this.pasteAtHead = false;
      this.tool = "draw";
      this.erase = null;
      this.build();
    }

    build() {
      const bar = U.el("div", "roll-bar");
      this.back = U.button("‹  Alle Spuren", () => this.app.closeRoll(), "field");
      this.back.title = "Zurück zur Übersicht (Esc)";
      this.title = U.el("span", "roll-title");
      const select = (label, options, change) => {
        const wrap = U.el("label", "roll-field");
        wrap.appendChild(U.el("span", null, label));
        const s = U.el("select");
        for (const o of options) s.appendChild(new Option(o, o));
        s.addEventListener("change", () => { change(s.value); this.canvas.focus(); });
        wrap.appendChild(s);
        return [wrap, s];
      };
      let wrap;
      [wrap, this.sound] = select("Klang", [], v => this.app.setSound(this.row, v));
      for (const [title, sounds] of [["Bass", M.LOW_SOUNDS], ["Melodie", M.MELODIES], ["Drums & Effekte", M.DRUMS], ["Eigene", [M.CUSTOM, LOAD_SOUND]]]) {
        const group = U.el("optgroup");
        group.label = title;
        for (const s of sounds) group.appendChild(new Option(s, s));
        this.sound.appendChild(group);
      }
      this.tools = U.el("div", "segmented roll-tools");
      this.toolButtons = {};
      for (const [tool, label, tip] of [["draw", "Zeichnen", "Klick ins Raster setzt Noten"], ["select", "Auswählen", "Ziehen im Raster markiert mit einem Rahmen"]]) {
        const b = U.el("button", tool === this.tool ? "on" : "", label);
        b.type = "button";
        b.title = tip;
        b.addEventListener("click", () => this.setTool(tool));
        this.tools.appendChild(b);
        this.toolButtons[tool] = b;
      }
      bar.append(this.back, this.title, this.tools, wrap);
      const tempo = U.el("label", "roll-field");
      tempo.appendChild(U.el("span", null, "Tempo"));
      this.tempo = U.el("input");
      this.tempo.type = "number"; this.tempo.min = 40; this.tempo.max = 240; this.tempo.step = 1;
      const commit = () => {
        const v = Math.round(Number(this.tempo.value));
        if (v >= 40 && v <= 240) this.app.setTempo(v); else this.tempo.value = this.track().bpm;
      };
      this.tempo.addEventListener("change", commit);
      this.tempo.addEventListener("keydown", e => {
        if (e.key === "Enter") { e.preventDefault(); commit(); this.canvas.focus(); }
        e.stopPropagation();
      });
      tempo.append(this.tempo, U.el("span", "unit", "BPM"));
      bar.appendChild(tempo);
      [wrap, this.grid] = select("Raster", Object.keys(GRIDS), v => { this.division = GRIDS[v]; this.gridChosen = true; this.draw(); });
      this.grid.value = "1/16";
      bar.appendChild(wrap);
      [wrap, this.touch] = select("Anschlag", Object.keys(TOUCH), v => {
        this.velocity = TOUCH[v];
        if (this.selection.size) {
          const notes = this.track().notes.map(n => (this.selection.has(n) ? [n[0], n[1], n[2], this.velocity, ...n.slice(4)] : n));
          this.commit(notes, notes.filter((n, i) => this.selection.has(this.track().notes[i])), "Anschlag geändert.");
        }
      });
      this.touch.value = "Normal";
      bar.appendChild(wrap);
      this.hint = U.el("div", "roll-hint");
      this.canvas = U.el("canvas", "roll-canvas");
      this.canvas.tabIndex = 0;
      this.node.append(bar, this.canvas, this.hint);
      this.ctx = this.canvas.getContext("2d");
      const c = this.canvas;
      c.addEventListener("pointerdown", e => this.down(e));
      c.addEventListener("pointermove", e => this.moveMouse(e));
      c.addEventListener("pointerup", e => this.up(e));
      c.addEventListener("pointerleave", () => { this.mouse = null; });
      c.addEventListener("contextmenu", e => e.preventDefault());
      c.addEventListener("wheel", e => this.wheel(e), { passive: false });
    }

    track() { return this.app.tracks[this.row]; }
    beat() { return RATE * 60 / this.track().bpm; }
    step() { return this.beat() / this.division; }
    rows() { return Math.floor((this.canvas.clientHeight - RULER) / ROW); }
    x(frame) { return KEY + (frame / this.beat() - this.start) * this.ppb; }
    frame(x) { return Math.max(0, (this.start + (x - KEY) / this.ppb) * this.beat()); }
    snap(frame) { const s = this.step(); return Math.round(Math.round(frame / s) * s); }
    floor(frame) { const s = this.step(); return Math.round(Math.floor(frame / s + 1e-6) * s); }
    y(pitch) { return RULER + (this.top - pitch) * ROW; }
    pitch(y) { return this.top - Math.floor((y - RULER) / ROW); }

    open(row, frame = null, clicked = false) {
      this.row = row;
      // The second click of a double click must not set a note.
      this.quietUntil = clicked ? performance.now() + 400 : 0;
      const t = this.track();
      const curves = new Set(t.notes.map(n => JSON.stringify(n[4] || [])));
      // Notes copied in the overview go to the start point, others to the mouse.
      this.pasteAtHead = Boolean(this.app.noteOrigin);
      // The grid becomes finer by itself until one is chosen.
      this.gridChosen = false;
      this.curve = curves.size === 1 ? JSON.parse(Array.from(curves)[0]) : [];
      this.selection.clear();
      if (t.notes.length) {
        // Fine enough for every note.
        this.grid.value = M.finestGrid(t.notes, this.beat());
        this.division = GRIDS[this.grid.value];
      }
      this.showSound(t.instrument);
      this.tempo.value = t.bpm;
      this.title.textContent = t.name;
      this.node.hidden = false;
      this.resize();
      if (t.notes.length) {
        const near = frame == null ? null : t.notes.reduce((a, b) => (Math.abs(b[0] - frame) < Math.abs(a[0] - frame) ? b : a));
        const first = near ? Math.floor(frame / this.beat() / 4) * 4 : 0;
        const around = near ? t.notes.filter(n => n === near || (n[0] >= first * this.beat() && n[0] < (first + 8) * this.beat())) : t.notes;
        const pitches = around.map(n => n[2]);
        this.top = Math.min(M.HIGH, Math.max(...pitches) + 4);
        this.start = near ? first : Math.max(0, Math.floor(t.notes[0][0] / this.beat() / 4) * 4);
      } else {
        this.top = t.instrument === M.CUSTOM ? t.sample.root + 16 : M.BASSES.includes(t.instrument) ? 52 : 76;
        this.start = Math.max(0, Math.floor(this.app.cursor / this.beat() / 4) * 4);
      }
      this.top = Math.max(this.top, M.LOW + this.rows() - 1);
      this.say(t.notes.length || this.tool === "select" ? HINTS[this.tool] :
        "Klicke ins Raster für eine Note oder ziehe für einen längeren Ton. Links kannst du vorhören.");
      this.draw();
      setTimeout(() => this.canvas.focus(), 0);
    }

    close() {
      this.node.hidden = true;
      this.row = -1;
    }

    /** A sound of an older project that is no longer on offer gets its own entry. */
    showSound(sound) {
      if (this.oldSound) { this.oldSound.remove(); this.oldSound = null; }
      if (M.OLD_SOUNDS.includes(sound)) {
        this.oldSound = new Option(sound, sound);
        this.sound.prepend(this.oldSound);
      }
      this.sound.value = sound;
    }

    refresh() {
      if (this.row < 0) return;
      const t = this.track();
      if (!t || !t.instrument) { this.app.closeRoll(); return; }
      this.showSound(t.instrument);
      if (document.activeElement !== this.tempo) this.tempo.value = t.bpm;
      this.title.textContent = t.name;
      const current = new Set(t.notes);
      for (const n of Array.from(this.selection)) if (!current.has(n)) this.selection.delete(n);
      this.draw();
    }

    say(text) { this.hint.textContent = text; }

    setTool(tool) {
      this.tool = tool;
      this.drag = null;
      this.band = null;
      for (const [name, b] of Object.entries(this.toolButtons)) b.classList.toggle("on", name === tool);
      this.say(HINTS[tool]);
      this.canvas.focus();
      this.draw();
    }

    /** Both ends of a note can be dragged. Short notes keep a middle for moving. */
    edge(note, x) {
      const left = this.x(note[0]), right = this.x(note[1]);
      const grip = Math.min(7, (right - left) * .3);
      return x >= right - grip ? "resize" : x <= left + grip ? "start" : "move";
    }

    resize() {
      const ratio = root.devicePixelRatio || 1;
      const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
      if (this.canvas.width !== Math.round(w * ratio) || this.canvas.height !== Math.round(h * ratio)) {
        this.canvas.width = Math.round(w * ratio);
        this.canvas.height = Math.round(h * ratio);
      }
      this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    }

    // ---------- Drawing ----------
    draw() {
      if (this.row < 0 || this.node.hidden) return;
      this.resize();
      const c = this.ctx, w = this.canvas.clientWidth, h = this.canvas.clientHeight;
      const t = this.track();
      const color = M.BASSES.includes(t.instrument) ? "#b9a2ff" : B.COLORS.Keyboard;
      c.fillStyle = B.C.BG;
      c.fillRect(0, 0, w, h);
      for (let p = this.top; p > this.top - this.rows() - 1 && p >= M.LOW; p--) {
        const y = this.y(p);
        c.fillStyle = BLACK.has(p % 12) ? "#121722" : "#171c29";
        c.fillRect(KEY, y, w - KEY, ROW);
        c.fillStyle = p % 12 === 0 ? "#2c3550" : "#1d2333";
        c.fillRect(KEY, y + ROW - 1, w - KEY, 1);
      }
      const beat = this.beat(), step = this.division;
      const first = Math.floor(this.start * step), last = Math.ceil((this.start + (w - KEY) / this.ppb) * step);
      for (let i = first; i <= last; i++) {
        const b = i / step, x = KEY + (b - this.start) * this.ppb;
        const bar = Math.abs(b % 4) < 1e-6, whole = Math.abs(b - Math.round(b)) < 1e-6;
        if (!whole && this.ppb / step < 7) continue;
        c.fillStyle = bar ? "#3a4560" : whole ? "#283146" : "#1e2535";
        c.fillRect(Math.round(x), RULER, 1, h - RULER);
      }
      this.app.refreshCurve();
      this.drawRegion(h);
      for (const n of t.notes) {
        if (this.erase && this.erase.has(n)) continue;
        const a = this.x(n[0]), b = this.x(n[1]), y = this.y(n[2]);
        if (b < KEY || a > w || y < RULER - ROW || y > h) continue;
        const selected = this.selection.has(n);
        c.globalAlpha = .45 + .55 * (n[3] / 127);
        c.fillStyle = selected ? "#f0f4fc" : color;
        const left = Math.max(KEY, a) + 1, wide = Math.max(3, b - Math.max(KEY, a) - 2);
        let dark = true;
        if (n[4] && b - a > 6) {
          // The bright part of the tile is its volume over time.
          const height = root.SW.curve.shape(n[4]), low = y + ROW - 2, at = x => height(100 * (x - a) / (b - a));
          const alpha = c.globalAlpha;
          c.globalAlpha = .28;
          c.fillRect(left, y + 2, wide, ROW - 4);
          c.globalAlpha = alpha;
          c.beginPath(); c.moveTo(left, low);
          for (let k = 0; k <= 24; k++) c.lineTo(left + wide * k / 24, low - (ROW - 4) * at(left + wide * k / 24) / 100);
          c.lineTo(left + wide, low); c.fill();
          dark = at(left + 14) > 60;
        } else c.fillRect(left, y + 2, wide, ROW - 4);
        c.globalAlpha = 1;
        if (selected) { c.strokeStyle = color; c.lineWidth = 2; c.strokeRect(Math.max(KEY, a) + 1, y + 2, Math.max(3, b - Math.max(KEY, a) - 2), ROW - 4); }
        if (b - a > 34) {
          c.fillStyle = !dark ? "#f0f4fc" : selected ? "#10131c" : "#0d1018";
          c.font = `600 11px ${'"Segoe UI", system-ui, sans-serif'}`;
          c.textBaseline = "middle"; c.textAlign = "left";
          c.fillText(M.noteName(n[2]), Math.max(KEY, a) + 5, y + ROW / 2);
        }
      }
      if (this.band) {
        const { x1, y1, x2, y2 } = this.band;
        c.fillStyle = "rgba(120, 187, 255, 0.15)";
        c.fillRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1));
        c.strokeStyle = "rgba(120, 187, 255, 0.7)"; c.lineWidth = 1;
        c.strokeRect(Math.min(x1, x2) + .5, Math.min(y1, y2) + .5, Math.abs(x2 - x1), Math.abs(y2 - y1));
      }
      // Keys
      for (let p = this.top; p > this.top - this.rows() - 1 && p >= M.LOW; p--) {
        const y = this.y(p), black = BLACK.has(p % 12);
        c.fillStyle = this.pressed === p ? B.C.ACCENT : black ? "#1d2230" : "#d8dee9";
        c.fillRect(0, y, KEY - 1, ROW - 1);
        if (p % 12 === 0 || this.hoverPitch === p) {
          c.fillStyle = black ? "#d8dee9" : "#1d2230";
          c.font = `${p % 12 === 0 ? "bold" : "normal"} 11px "Segoe UI", system-ui, sans-serif`;
          c.textAlign = "right"; c.textBaseline = "middle";
          c.fillText(M.noteName(p), KEY - 8, y + ROW / 2);
        }
      }
      // Ruler
      c.fillStyle = "#1c2332";
      c.fillRect(0, 0, w, RULER);
      c.fillStyle = B.C.SOFT;
      c.font = '11px "Segoe UI", system-ui, sans-serif';
      c.textAlign = "left"; c.textBaseline = "middle";
      c.fillText("Takt", 14, RULER / 2);
      for (let b = Math.floor(this.start / 4) * 4; b < this.start + (w - KEY) / this.ppb; b += 4) {
        const x = KEY + (b - this.start) * this.ppb;
        if (x < KEY) continue;
        c.fillStyle = "#3a4560";
        c.fillRect(Math.round(x), RULER - 10, 1, 10);
        c.fillStyle = B.C.SOFT;
        c.fillText(String(b / 4 + 1), x + 5, RULER / 2);
      }
      c.fillStyle = B.C.EDGE;
      c.fillRect(0, RULER - 1, w, 1);
      c.fillRect(KEY - 1, 0, 1, h);
      const from = this.x(this.app.startPoint());
      if (this.app.engine.mode && from >= KEY && from <= w) {
        // The start point stays visible: Stop returns to it and Play starts there again.
        c.fillStyle = B.C.ACCENT;
        for (let y = RULER; y < h; y += 7) c.fillRect(Math.round(from), y, 1, 3);
        c.beginPath(); c.moveTo(from - 6, RULER - 12); c.lineTo(from + 7, RULER - 12); c.lineTo(from + .5, RULER - 2); c.closePath(); c.fill();
      }
      const head = this.x(this.app.playhead());
      if (head >= KEY && head <= w) {
        c.fillStyle = this.app.engine.mode ? "#f6f8fc" : B.C.ACCENT;
        c.fillRect(Math.round(head), RULER, 1, h - RULER);
        c.beginPath(); c.moveTo(head - 5, RULER - 9); c.lineTo(head + 6, RULER - 9); c.lineTo(head + .5, RULER - 2); c.closePath(); c.fill();
      }
    }

    drawRegion(h) {
      const region = this.app.region;
      if (!region) return;
      const a = Math.max(KEY, this.x(region[0])), b = this.x(region[1]);
      if (b <= a) return;
      this.ctx.fillStyle = "rgba(98, 226, 194, 0.08)";
      this.ctx.fillRect(a, RULER, b - a, h - RULER);
      this.ctx.fillStyle = "rgba(98, 226, 194, 0.25)";
      this.ctx.fillRect(a, 0, b - a, RULER);
    }

    // ---------- Editing ----------
    commit(notes, selection, status) {
      this.selection = new Set(selection);
      this.app.changeNotes(this.row, notes, status);
      this.selection = new Set(selection.filter(n => this.track().notes.includes(n)));
      const found = M.finestGrid(this.track().notes, this.beat());
      if (!this.gridChosen && GRIDS[found] > this.division) {
        this.division = GRIDS[found];
        this.grid.value = found;
      }
      if (status) this.say(status);
      this.draw();
    }

    /** Marked notes get the curve, otherwise the next new ones. */
    setCurve(curve) {
      this.curve = curve;
      if (this.selection.size) {
        const chosen = [], notes = this.track().notes.map(n => {
          if (!this.selection.has(n)) return n;
          const m = M.withCurve(n, curve);
          chosen.push(m);
          return m;
        });
        this.commit(notes, chosen, "Lautstärkekurve geändert.");
      } else {
        this.say("Die Kurve gilt für neue Noten · Markiere Noten, um ihre Kurve zu ändern · Strg+A markiert alle.");
      }
      const first = Array.from(this.selection)[0] || this.track().notes[0];
      this.hear(first ? first[2] : M.BASSES.includes(this.track().instrument) ? 36 : 60);
      this.canvas.focus();
    }

    noteAt(x, y) {
      const notes = this.track().notes, pitch = this.pitch(y), frame = this.frame(x);
      for (let i = notes.length - 1; i >= 0; i--) {
        const n = notes[i];
        if (n[2] === pitch && n[0] <= frame && frame < n[1]) return n;
      }
      return null;
    }

    hear(pitch, velocity = this.velocity) {
      const t = this.track();
      try {
        const ctx = this.app.engine.context();
        // Slides and old risers need time to climb.
        let seconds = { "Riser": 2, "808 Slide": 1 }[t.instrument] || .45;
        const asset = t.instrument === M.CUSTOM && this.app.assets.get(t.sample.asset);
        // A sampled sound is heard whole, up to two seconds.
        if (asset) seconds = Math.min(2, Math.max(.1, asset.length / M.RATE * Math.pow(2, (t.sample.root - pitch) / 12)));
        if (this.curve.length) seconds = Math.max(1, seconds);
        root.SW.synth.preview(ctx, this.app.engine.master, t.instrument, pitch, velocity, t.timbre, seconds, t.sample, this.curve);
      } catch (e) { /* no audio available */ }
    }

    point(e) {
      const r = this.canvas.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }

    down(e) {
      if (e.button === 2) { this.eraseStart(e); return; }
      if (e.button !== 0 || performance.now() < this.quietUntil) return;
      this.canvas.focus();
      const { x, y } = this.point(e);
      this.canvas.setPointerCapture(e.pointerId);
      if (y < RULER) {
        const at = this.snap(this.frame(Math.max(KEY, x)));
        this.app.setCursor(at);
        this.pasteAtHead = true;
        this.drag = { kind: "ruler", anchor: at, resume: this.app.engine.mode === "play" };
        return;
      }
      const pitch = this.pitch(y);
      if (pitch < M.LOW || pitch > M.HIGH) return;
      if (x < KEY) {
        this.pressed = pitch;
        this.hear(pitch);
        this.draw();
        return;
      }
      const t = this.track();
      const note = this.noteAt(x, y);
      if (note) {
        if (e.shiftKey || e.ctrlKey || e.metaKey) {
          if (this.selection.has(note)) this.selection.delete(note); else this.selection.add(note);
          this.draw();
          return;
        }
        if (!this.selection.has(note)) this.selection = new Set([note]);
        this.drag = { kind: this.edge(note, x), x, y, note, before: t.notes, moved: false };
        this.velocity = note[3];
        this.curve = note[4] || [];
        this.touch.value = Object.keys(TOUCH).find(k => TOUCH[k] === note[3]) || this.touch.value;
        this.hear(note[2], note[3]);
        this.draw();
        return;
      }
      if (e.shiftKey || e.ctrlKey || e.metaKey || this.tool === "select") {
        // A frame in the empty grid marks notes. With Ctrl it adds to the marking.
        const base = e.ctrlKey || e.metaKey ? new Set(this.selection) : new Set();
        this.selection = new Set(base);
        this.drag = { kind: "band", x, y, base };
        this.band = { x1: x, y1: y, x2: x, y2: y };
        this.draw();
        return;
      }
      const start = this.floor(this.frame(x));
      // A new note is one grid step long, as in the desktop app. Dragging makes it longer.
      const created = [start, start + Math.max(1, Math.round(this.step())), pitch, this.velocity].concat(this.curve.length ? [this.curve] : []);
      this.selection = new Set([created]);
      this.drag = { kind: "create", note: created, before: t.notes, x, start };
      this.app.tracks = this.app.tracks.map((tr, i) => (i === this.row ? Object.assign({}, tr, { notes: tr.notes.concat([created]) }) : tr));
      this.hear(pitch);
      this.draw();
    }

    moveMouse(e) {
      const { x, y } = this.point(e);
      this.mouse = { x, y };
      if (this.erase) { this.eraseAt(x, y); return; }
      const d = this.drag;
      if (!d) {
        const note = y >= RULER && x >= KEY ? this.noteAt(x, y) : null;
        this.canvas.style.cursor = note ? (this.edge(note, x) === "move" ? "grab" : "ew-resize") :
          x < KEY || y < RULER ? "pointer" : this.tool === "draw" ? "crosshair" : "default";
        const hover = x < KEY && y >= RULER ? this.pitch(y) : null;
        if (hover !== this.hoverPitch) { this.hoverPitch = hover; this.draw(); }
        return;
      }
      const t = this.track();
      if (d.kind === "ruler") {
        const at = this.snap(this.frame(Math.max(KEY, x)));
        if (at !== d.anchor) {
          this.app.region = [Math.min(at, d.anchor), Math.max(at, d.anchor)];
          this.app.rows = [this.row];
          this.app.selected = this.row;
          this.app.cursor = Math.min(at, d.anchor);
          this.app.updateRangeLabel();
        }
        this.draw();
      } else if (d.kind === "create") {
        const end = Math.max(d.start + Math.round(this.step()), this.snap(this.frame(x)));
        const created = [d.start, end, ...d.note.slice(2)];
        this.selection = new Set([created]);
        this.app.tracks = this.app.tracks.map((tr, i) => (i === this.row ? Object.assign({}, tr, { notes: d.before.concat([created]) }) : tr));
        d.note = created;
        this.draw();
      } else if (d.kind === "move") {
        const dx = Math.round((x - d.x) / this.ppb * this.division);
        const dy = -Math.round((y - d.y) / ROW);
        if (!dx && !dy && !d.moved) return;
        d.moved = true;
        this.canvas.style.cursor = "grabbing";
        const chosen = new Set(this.selection.size ? Array.from(this.selection).map(n => d.before.indexOf(n)).filter(i => i >= 0) : []);
        if (!d.indices) d.indices = chosen.size ? chosen : new Set([d.before.indexOf(d.note)]);
        const place = this.shifter(Array.from(d.indices).map(i => d.before[i]), dx);
        const pitches = Array.from(d.indices).map(i => d.before[i][2]);
        const lift = Math.max(M.LOW - Math.min(...pitches), Math.min(M.HIGH - Math.max(...pitches), dy));
        const moved = [];
        const notes = d.before.map((n, i) => {
          if (!d.indices.has(i)) return n;
          const m = [...place(n), n[2] + lift, ...n.slice(3)];
          moved.push(m);
          return m;
        });
        if (lift !== d.lift && lift) this.hear(d.note[2] + lift, d.note[3]);
        d.lift = lift;
        this.selection = new Set(moved);
        this.app.tracks = this.app.tracks.map((tr, i) => (i === this.row ? Object.assign({}, tr, { notes }) : tr));
        this.draw();
      } else if (d.kind === "resize") {
        d.moved = true;
        const end = Math.max(d.note[0] + Math.round(this.step()), this.snap(this.frame(x)));
        const delta = end - d.note[1];
        if (!d.resizedSet) d.resizedSet = new Set(d.before.filter(n => this.selection.has(n) || n === d.note));
        const set = d.resizedSet;
        const fixed = d.before.map(n => (set.has(n) ? [n[0], Math.max(n[0] + Math.round(this.step()), n[1] + delta), ...n.slice(2)] : n));
        this.selection = new Set(fixed.filter((n, i) => set.has(d.before[i])));
        this.app.tracks = this.app.tracks.map((tr, i) => (i === this.row ? Object.assign({}, tr, { notes: fixed }) : tr));
        this.draw();
      } else if (d.kind === "start") {
        d.moved = true;
        const step = Math.round(this.step());
        const delta = this.snap(this.frame(Math.max(KEY, x))) - d.note[0];
        if (!d.set) d.set = new Set(d.before.filter(n => this.selection.has(n) || n === d.note));
        const set = d.set;
        const fixed = d.before.map(n => (set.has(n) ? [Math.max(0, Math.min(n[1] - Math.min(step, n[1] - n[0]), n[0] + delta)), n[1], ...n.slice(2)] : n));
        this.selection = new Set(fixed.filter((n, i) => set.has(d.before[i])));
        this.app.tracks = this.app.tracks.map((tr, i) => (i === this.row ? Object.assign({}, tr, { notes: fixed }) : tr));
        this.draw();
      } else if (d.kind === "band") {
        this.band.x2 = x; this.band.y2 = y;
        const lo = this.frame(Math.min(this.band.x1, x)), hi = this.frame(Math.max(this.band.x1, x));
        const p1 = this.pitch(Math.max(this.band.y1, y)), p2 = this.pitch(Math.min(this.band.y1, y));
        this.selection = new Set([...d.base, ...t.notes.filter(n => n[1] > lo && n[0] < hi && n[2] >= p1 && n[2] <= p2)]);
        this.draw();
      }
    }

    up() {
      if (this.erase) { this.eraseEnd(); return; }
      const d = this.drag;
      this.drag = null;
      this.band = null;
      if (this.pressed != null) { this.pressed = null; this.draw(); }
      if (!d) return;
      const t = this.track();
      if (d.kind === "create") {
        const notes = t.notes;
        this.app.tracks = this.app.tracks.map((tr, i) => (i === this.row ? Object.assign({}, tr, { notes: d.before }) : tr));
        this.commit(notes, [d.note], `${M.noteName(d.note[2])} gesetzt · Rechtsklick löscht die Note.`);
      } else if (d.kind === "move" && !d.moved && this.selection.size > 1) {
        // A plain click on a marked note keeps only that note.
        this.selection = new Set([d.note]);
      } else if ((d.kind === "move" || d.kind === "resize" || d.kind === "start") && d.moved) {
        const notes = t.notes, selection = Array.from(this.selection);
        this.app.tracks = this.app.tracks.map((tr, i) => (i === this.row ? Object.assign({}, tr, { notes: d.before }) : tr));
        this.commit(notes, selection, d.kind === "move" ? "Verschoben." : "Länge geändert.");
      } else if (d.kind === "ruler") {
        this.app.updateRangeLabel();
        if (d.resume && this.app.engine.mode === "play") this.app.playFromStart();
      } else if (d.kind === "band") {
        const count = this.selection.size;
        this.say(count ? `${count} ${count === 1 ? "Note" : "Noten"} markiert · Eine davon ziehen oder Pfeiltasten verschiebt alle · Ränder ziehen ändert die Länge · Entf löscht` :
          "Keine Noten im Rahmen.");
      }
      this.draw();
    }

    /** Right click deletes a note. Dragging deletes every note it touches, as one step. */
    eraseStart(e) {
      if (!this.app.editable()) return;
      this.canvas.focus();
      this.canvas.setPointerCapture(e.pointerId);
      this.erase = new Set();
      const { x, y } = this.point(e);
      this.eraseAt(x, y);
    }

    eraseAt(x, y) {
      if (y < RULER || x < KEY) return;
      const note = this.noteAt(x, y);
      if (note && !this.erase.has(note)) { this.erase.add(note); this.draw(); }
    }

    eraseEnd() {
      const erased = this.erase;
      this.erase = null;
      if (!erased.size) return;
      for (const n of erased) this.selection.delete(n);
      const count = erased.size;
      this.commit(this.track().notes.filter(n => !erased.has(n)), Array.from(this.selection),
        `${count} ${count === 1 ? "Note" : "Noten"} gelöscht · Strg+Z holt sie zurück.`);
    }

    wheel(e) {
      e.preventDefault();
      const { x } = this.point(e);
      if (e.ctrlKey || e.metaKey) {
        const at = this.start + (Math.max(KEY, x) - KEY) / this.ppb;
        this.ppb = Math.max(12, Math.min(600, this.ppb * (e.deltaY < 0 ? 1.2 : 1 / 1.2)));
        this.start = Math.max(0, at - (Math.max(KEY, x) - KEY) / this.ppb);
      } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        this.start = Math.max(0, this.start + ((e.shiftKey ? e.deltaY : e.deltaX) || e.deltaY) / this.ppb);
      } else {
        const rows = Math.sign(e.deltaY) * Math.max(1, Math.round(Math.abs(e.deltaY) / 40));
        this.top = Math.max(M.LOW + this.rows() - 1, Math.min(M.HIGH, this.top - rows));
      }
      this.draw();
    }

    selected() {
      return this.track().notes.filter(n => this.selection.has(n));
    }

    /** Move by grid steps. Several notes keep their rhythm, even off the grid. A single one snaps to it. */
    shifter(notes, dx) {
      const step = this.step(), first = Math.min(...notes.map(n => n[0])) / step;
      const loose = notes.length > 1 && notes.some(n => Math.abs(n[0] - Math.round(n[0] / step) * step) >= 2);
      dx = Math.max(dx, loose ? -Math.floor(first + .01) : -Math.round(first));
      return n => {
        if (!dx) return [n[0], n[1]];
        if (loose) return [Math.max(0, n[0] + Math.round(dx * step)), n[1] + Math.round(dx * step)];
        const start = Math.max(0, Math.round((Math.round(n[0] / step) + dx) * step)), ends = Math.round(n[1] / step);
        return [start, Math.abs(n[1] - ends * step) < 1 ? Math.max(start + 1, Math.round((ends + dx) * step)) : start + n[1] - n[0]];
      };
    }

    nudge(dx, dy) {
      const chosen = this.selected();
      if (!chosen.length) return;
      const place = this.shifter(chosen, dx);
      const lift = Math.max(M.LOW - Math.min(...chosen.map(n => n[2])), Math.min(M.HIGH - Math.max(...chosen.map(n => n[2])), dy));
      const moved = [];
      const notes = this.track().notes.map(n => {
        if (!this.selection.has(n)) return n;
        const m = [...place(n), n[2] + lift, ...n.slice(3)];
        moved.push(m);
        return m;
      });
      if (lift) this.hear(Math.min(...moved.map(n => n[2])));
      this.commit(notes, moved, "Verschoben.");
      const p = moved[0][2];
      if (p > this.top) this.top = Math.min(M.HIGH, p + 2);
      if (p <= this.top - this.rows()) this.top = Math.max(M.LOW + this.rows() - 1, p + this.rows() - 3);
      this.draw();
    }

    copy() {
      const chosen = this.selected();
      if (!chosen.length) { this.say("Markiere zuerst Noten: Klick, Umschalt+Klick oder Umschalt+Ziehen."); return; }
      const first = Math.min(...chosen.map(n => n[0]));
      this.app.noteCopy = chosen.map(n => [n[0] - first, n[1] - first, ...n.slice(2)]);
      // The overview pastes the same phrase as a section of a note track.
      const copy = this.app.noteCopy, length = Math.max(...copy.map(n => n[1]));
      this.app.clipboard = { length, lanes: [M.withContent(this.track(), [], copy)], start: first, rows: [this.row] };
      this.app.copied = this.app.noteOrigin = null;
      this.pasteAtHead = false;
      this.say(`${chosen.length} ${chosen.length === 1 ? "Note" : "Noten"} kopiert · Strg+V fügt an der Maus ein, auch in einer anderen Notenspur.`);
    }

    paste() {
      this.app.fitCopy();
      const copied = this.app.noteCopy;
      if (!copied || !copied.length) {
        this.say(this.app.clipboard ? "In die Piano-Roll passen nur Noten. Füge Aufnahmen in der Übersicht ein." :
          "Markiere zuerst Noten und kopiere sie mit Strg+C.");
        return;
      }
      let start = !this.mouse || this.mouse.x < KEY || this.pasteAtHead ? this.snap(this.app.cursor) : this.floor(this.frame(this.mouse.x));
      this.app.placing = null;
      const origin = this.app.noteOrigin;
      if (origin && this.pasteAtHead) {
        // The phrase keeps the rest before its first note and, moved, its place in the bar.
        const sixteenth = this.beat() / 4;
        start = Math.max(0, origin[1] + Math.round(Math.round((this.app.cursor - origin[0]) / sixteenth) * sixteenth));
      }
      const step = this.step();
      const steps = Math.max(1, Math.ceil(Math.max(...copied.map(n => n[1])) / step - .01));
      const present = new Set(this.track().notes.map(n => n.join(",")));
      // Repeated pasting continues behind the phrase instead of hiding copies on top of it.
      for (let guard = 0; guard < 500 && copied.every(n => present.has([n[0] + start, n[1] + start, ...n.slice(2)].join(","))); guard++) {
        start = Math.round(Math.round(start / step + steps) * step);
      }
      const added = copied.map(n => [n[0] + start, n[1] + start, ...n.slice(2)]);
      const notes = this.track().notes.concat(added);
      if (!(this.start * this.beat() <= start && start < (this.start + (this.canvas.clientWidth - KEY) / this.ppb - .5) * this.beat())) {
        this.start = Math.max(0, Math.floor(start / this.beat() / 4) * 4);
      }
      this.commit(notes, added, `${added.length} ${added.length === 1 ? "Note" : "Noten"} eingefügt · Strg+Z macht den Schritt rückgängig.`);
    }

    duplicate() {
      const chosen = this.selected();
      if (!chosen.length) { this.say("Markiere zuerst Noten, die du wiederholen möchtest."); return; }
      const first = Math.min(...chosen.map(n => n[0])), last = Math.max(...chosen.map(n => n[1]));
      const step = this.step();
      const length = Math.ceil((last - first) / step - .01) * step;
      const added = chosen.map(n => [Math.round(n[0] + length), Math.round(n[1] + length), ...n.slice(2)]);
      this.commit(this.track().notes.concat(added), added, "Wiederholt.");
    }

    deleteSelection() {
      const chosen = this.selected();
      if (!chosen.length) return;
      this.commit(this.track().notes.filter(n => !this.selection.has(n)), [], `${chosen.length} ${chosen.length === 1 ? "Note" : "Noten"} gelöscht.`);
    }

    selectAll() {
      this.selection = new Set(this.track().notes);
      this.draw();
    }

    /** Keys while the piano roll is open. Returns true when handled. */
    key(e) {
      const ctrl = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (ctrl && k === "c") { this.copy(); return true; }
      if (ctrl && k === "v") { this.paste(); return true; }
      if (ctrl && k === "d") { this.duplicate(); return true; }
      if (ctrl && k === "a") { this.selectAll(); return true; }
      if (ctrl && k === "x") { this.copy(); this.deleteSelection(); return true; }
      if (e.key === "Delete" || e.key === "Backspace") { this.deleteSelection(); return true; }
      if (e.key === "Escape") {
        if (this.selection.size) { this.selection.clear(); this.draw(); } else this.app.closeRoll();
        return true;
      }
      if (e.key.startsWith("Arrow") && !ctrl) {
        if (!this.selection.size) return false;
        const dx = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
        const dy = e.key === "ArrowUp" ? 1 : e.key === "ArrowDown" ? -1 : 0;
        this.nudge(dx, dy * (e.shiftKey ? 12 : 1));
        return true;
      }
      return false;
    }
  }

  Roll.LOAD_SOUND = LOAD_SOUND;
  root.SW.Roll = Roll;
})(window);
