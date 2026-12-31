"use strict";
// Songstudio Web: verbindet Spuransicht, Piano-Roll, Wiedergabe, Aufnahme und Sitzung.
(function (root) {
  const SW = root.SW, M = SW.model, F = SW.files, U = SW.ui, B = SW.boardConst;
  const RATE = M.RATE;
  const VERSION = "0.8.13";
  const $ = id => document.getElementById(id);
  const AUDIO_TYPES = "audio/*,.wav,.mp3,.flac,.ogg,.oga,.opus,.m4a,.aac,.aif,.aiff,.webm";
  const ROLE_FILES = { Beat: "Instrumental", Gesang: "Gesang", Keyboard: "Keyboard", Melodievorlage: "Melodievorlage" };

  class App {
    constructor() {
      this.tracks = [];
      this.assets = new Map();
      SW.synth.useAssets(id => this.assets.get(id));
      this.undoStack = [];
      this.redoStack = [];
      this.selected = -1;
      this.rows = [];
      this.region = null;
      // Single parts on any tracks, marked with Ctrl. The region then spans all of them.
      // They only count as long as rows and region are still the same.
      this.picked = null;
      // Where the context menu was opened. Its paste goes there.
      this.spot = null;
      this.cursor = 0;
      this.viewStart = 0;
      this.scale = 60 / RATE;
      this.snap = true;
      this.clipboard = null;
      this.noteCopy = null;
      // Start of the copied range and of its first note, if they come from the overview.
      this.noteOrigin = null;
      // The parts last copied or pasted. Pasting again continues behind them.
      this.copied = null;
      // After copying in the overview a click on notes chooses the target. "copy" or "paste".
      this.placing = null;
      // The row that was chosen by its name. Pasting there keeps the original time.
      this.named = null;
      this.loop = false;
      this.recordRow = null;
      this.recordPreview = null;
      this.recordBefore = null;
      this.name = "Neuer Song";
      this.busy = false;
      this.settings = { inputId: "", outputId: "", channels: 1, backing: true };
      this.engine = new SW.Engine();
      this.board = new SW.Board(this, $("board"), $("hscroll"));
      this.roll = new SW.Roll(this, $("roll"));
      this.applyIcons();
      this.buildMenus();
      this.bindToolbar();
      this.bindKeys();
      this.bindDrop();
      new ResizeObserver(() => { this.board.draw(); this.roll.draw(); this.drawWelcome(); }).observe($("stage"));
      this.frame = this.frame.bind(this);
      requestAnimationFrame(this.frame);
      this.render();
      this.restore();
      // Save at once when the tab is hidden or closed, so the last change is never lost.
      const flush = () => {
        if (!this.saveTimer || this.restoring) return;
        clearTimeout(this.saveTimer);
        this.saveTimer = null;
        SW.store.pending(this.sessionState());
        this.saveNow();
      };
      document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flush(); });
      root.addEventListener("pagehide", flush);
    }

    // ---------- Basics ----------
    applyIcons() {
      for (const node of document.querySelectorAll("[data-ic]")) U.setIcon(node, node.dataset.ic, node.dataset.tone || "light");
    }

    info(text) { $("status").textContent = text; }

    duration() { return M.duration(this.tracks); }

    playhead() {
      if (this.engine.mode) {
        const pos = this.engine.position();
        if (pos != null) return pos;
      }
      return this.cursor;
    }

    /** Where the next playback starts. */
    startPoint() { return this.region && this.region[1] > this.region[0] ? this.region[0] : this.cursor; }

    editable() { return !this.busy && !this.recordStarting && this.engine.mode !== "record"; }

    selectedRows() {
      return this.rows.length ? this.rows.filter(i => i < this.tracks.length) : this.selected >= 0 && this.selected < this.tracks.length ? [this.selected] : [];
    }

    /** The marked parts: [row, start, end]. */
    selection() {
      const r = this.region, rows = this.selectedRows();
      if (!r || r[1] <= r[0]) return [];
      return this.picked && this.picked.key === rows + "|" + r ? this.picked.parts : rows.map(row => [row, r[0], r[1]]);
    }

    /** Rows, region, start point and parts of a selection, as change() takes them. */
    location(parts) {
      const rows = M.rowsOf(parts), region = M.hull(parts);
      return { rows, region, cursor: region[0], picked: { key: rows + "|" + region, parts } };
    }

    choose(parts) {
      if (parts.length) Object.assign(this, this.location(parts));
      else { this.rows = this.selected >= 0 ? [this.selected] : []; this.region = this.picked = null; }
      this.updateRangeLabel();
    }

    contains(row, frame) { return this.selection().some(p => p[0] === row && p[1] <= frame && frame < p[2]); }

    select(row) {
      this.selected = row;
      this.rows = row >= 0 ? [row] : [];
      this.inspector();
    }

    setCursor(frame) {
      this.cursor = Math.max(0, Math.round(frame));
      this.region = this.spot = null;
      this.updateRangeLabel();
      this.board.draw();
      this.roll.draw();
      this.updateTimer();
    }

    freeName(base) {
      const names = new Set(this.tracks.map(t => t.name));
      for (let n = 1; ; n++) if (!names.has(base + " " + n)) return base + " " + n;
    }

    snapshot() {
      return { tracks: this.tracks, selected: this.selected, rows: this.rows, region: this.region, picked: this.picked, cursor: this.cursor, name: this.name };
    }

    /** Every edit goes through here: one undo step, redraw, save the session. */
    change(tracks, selected = this.selected, options = {}) {
      this.undoStack.push(this.snapshot());
      if (this.undoStack.length > 200) this.undoStack.shift();
      this.redoStack = [];
      this.apply(tracks, selected, options);
    }

    apply(tracks, selected, options = {}) {
      this.sliding = null;
      this.tracks = tracks;
      this.selected = selected < tracks.length ? selected : tracks.length - 1;
      if (options.rows) this.rows = options.rows.filter(i => i < tracks.length);
      else this.rows = this.rows.filter(i => i < tracks.length);
      if ("region" in options) { this.region = options.region; this.picked = options.picked || null; }
      if ("cursor" in options) this.cursor = options.cursor;
      if (options.name) this.name = options.name;
      if (options.status) this.info(options.status);
      this.render();
      this.persist();
      if (options.live) this.engine.updateGains(this.tracks);
      else if (this.engine.mode === "play") this.restartPlayback();
    }

    changeNotes(row, notes, status) {
      const tracks = this.tracks.slice();
      // Edited notes stay in their note clips. Notes outside every clip get a new one.
      tracks[row] = M.withContent(tracks[row], tracks[row].clips, notes);
      this.change(tracks, row, { status });
    }

    undo() {
      if (!this.editable() || !this.undoStack.length) return;
      this.redoStack.push(this.snapshot());
      const s = this.undoStack.pop();
      this.apply(s.tracks, s.selected, { rows: s.rows, region: s.region, picked: s.picked, cursor: s.cursor, name: s.name, status: "Rückgängig gemacht." });
    }

    redo() {
      if (!this.editable() || !this.redoStack.length) return;
      this.undoStack.push(this.snapshot());
      const s = this.redoStack.pop();
      this.apply(s.tracks, s.selected, { rows: s.rows, region: s.region, picked: s.picked, cursor: s.cursor, name: s.name, status: "Wiederhergestellt." });
    }

    // ---------- Rendering ----------
    render() {
      const start = !this.tracks.length && this.recordRow == null;
      document.body.classList.toggle("start", start);
      $("welcome").hidden = !start;
      if (start && this.roll.row >= 0) this.closeRoll();
      document.title = (this.tracks.length ? this.name + " – " : "") + "Songstudio Web";
      $("undo-btn").disabled = !this.undoStack.length;
      $("redo-btn").disabled = !this.redoStack.length;
      $("total").textContent = "/  " + B.clock(this.duration());
      this.updateTransport();
      this.updateRangeLabel();
      this.updateTimer();
      this.inspector();
      this.board.draw();
      this.roll.refresh();
      if (start) this.drawWelcome();
    }

    updateTransport() {
      const recording = this.engine.mode === "record";
      const playing = this.engine.mode === "play";
      const rec = $("record-btn");
      rec.classList.toggle("active", recording);
      rec.lastElementChild.textContent = recording ? "Stopp" : "Aufnehmen";
      U.setIcon(rec.firstElementChild, recording ? "stop" : "record", "accent");
      U.setIcon($("play-btn").firstElementChild, playing || recording ? "stop" : "play", "dark");
      $("play-btn").setAttribute("aria-label", playing ? "Stoppen" : "Abspielen");
      const paused = this.paused();
      $("pause-btn").classList.toggle("on", paused);
      $("pause-btn").setAttribute("aria-label", paused ? "Fortsetzen" : "Pause");
      U.setIcon($("pause-btn").firstElementChild, paused ? "play" : "pause", paused ? "dark" : "light");
      $("loop-btn").classList.toggle("on", this.loop);
      $("loop-btn").textContent = this.loop ? "Loop an" : "Loop";
      $("meter-label").textContent = recording ? "EINGANG" : "AUSGANG";
    }

    updateTimer() {
      $("timer").textContent = B.stamp(this.playhead()).padStart(9, "0");
    }

    updateRangeLabel() {
      const r = this.region;
      $("range-label").textContent = r && r[1] > r[0] ? `${B.stamp(r[0])} – ${B.stamp(r[1])}  (${((r[1] - r[0]) / RATE).toFixed(3)} s)` : "";
    }

    drawWelcome() {
      const canvas = $("welcome-wave");
      if (!canvas || $("welcome").hidden) return;
      const ratio = root.devicePixelRatio || 1;
      const w = 600, h = 130;
      canvas.width = w * ratio; canvas.height = h * ratio;
      const c = canvas.getContext("2d");
      c.setTransform(ratio, 0, 0, ratio, 0, 0);
      c.clearRect(0, 0, w, h);
      const lines = 16;
      for (let k = 0; k < lines; k++) {
        const grad = c.createLinearGradient(0, 0, w, 0);
        grad.addColorStop(0, "rgba(98, 226, 194, 0)");
        grad.addColorStop(.25, "rgba(98, 226, 194, .85)");
        grad.addColorStop(.55, "rgba(164, 140, 255, .9)");
        grad.addColorStop(.8, "rgba(98, 226, 194, .85)");
        grad.addColorStop(1, "rgba(164, 140, 255, 0)");
        c.strokeStyle = grad;
        c.lineWidth = .9;
        c.beginPath();
        for (let x = 0; x <= w; x += 2) {
          const u = x / w;
          const env = Math.pow(Math.sin(Math.PI * u), 2.2);
          const phase = k / lines * Math.PI;
          const y = h / 2 + env * 48 * Math.sin(u * 19 + phase) * Math.cos(u * 6.5 - phase * .6);
          if (x) c.lineTo(x, y); else c.moveTo(x, y);
        }
        c.stroke();
      }
    }

    frame() {
      requestAnimationFrame(this.frame);
      const mode = this.engine.mode;
      if (mode) {
        if (this.engine.finished()) {
          this.stopPlayback();
          this.info("Wiedergabe beendet.");
        } else {
          const pos = this.playhead();
          if (!this.paused() && this.roll.row < 0 && !this.board.drag && pos > this.viewStart + this.board.span() * .98 && pos < this.viewStart + this.board.span() * 1.5) {
            this.viewStart = pos - this.board.span() * .05;
          }
          this.updateTimer();
          if (this.roll.row >= 0) this.roll.draw(); else this.board.draw();
        }
      }
      this.drawMeter();
    }

    drawMeter() {
      const canvas = $("meter-bar");
      if (!canvas.offsetParent) return;
      const level = this.engine.level();
      this.meterLevel = Math.max(level, (this.meterLevel || 0) * .9);
      const c = canvas.getContext("2d");
      const segments = 16, w = canvas.width / segments;
      c.clearRect(0, 0, canvas.width, canvas.height);
      const lit = Math.round(Math.min(1, Math.pow(this.meterLevel, .5)) * segments);
      for (let i = 0; i < segments; i++) {
        c.fillStyle = i < lit ? (i >= 14 ? "#f37873" : i >= 11 ? "#ffd27a" : "#62e2c2") : "#2b3448";
        c.fillRect(i * w, 1, w - 2, canvas.height - 2);
      }
    }

    // ---------- Inspector ----------
    /** What the curve in the side panel is for: marked notes in the piano roll, else places in blocks. */
    curveTarget() {
      const t = this.tracks[this.selected];
      if (!t) return null;
      if (this.roll.row >= 0) {
        const chosen = this.roll.selection, n = chosen.size;
        return { notes: Array.from(chosen), text: n === 1 ? "1 markierte Note" : n ? `${n} markierte Noten` : "Nächste neue Noten", next: !n };
      }
      const parts = this.selection().filter(p => p[0] === this.selected).map(p => [p[1], p[2]]);
      const spots = M.places(t, this.region ? parts : [[0, M.trackEnd(t)]]), n = spots.length;
      const whole = spots.every(([lo, hi]) => t.clips.some(c => c.offset === lo && M.clipEnd(c) === hi));
      return { spots, text: !n ? "Kein Block markiert" : !whole ? "Nur der markierte Abschnitt" :
        n === 1 ? (t.clips.length > 1 ? "Nur der markierte Block" : "Der ganze Block") :
        n === t.clips.length ? "Alle Blöcke dieser Spur" : `${n} markierte Blöcke` };
    }

    /** The notes at these places that have a volume curve of their own, from the piano roll. */
    notedCurves(spots) {
      return spots ? this.tracks[this.selected].notes.filter(n => n[4] && spots.some(([lo, hi]) => lo <= n[0] && n[0] < hi)) : [];
    }

    clearNotedCurves() {
      const target = this.editable() && this.curveTarget(), noted = new Set(target ? this.notedCurves(target.spots) : []);
      if (!noted.size) return;
      this.setTrack(this.selected, { notes: this.tracks[this.selected].notes.map(n => (noted.has(n) ? M.withCurve(n, []) : n)) },
        "Kurven der einzelnen Noten entfernt · Strg+Z macht den Schritt rückgängig.");
    }

    refreshCurve() {
      if (!this.curveEditor || !this.curveEditor.node.isConnected && this.curveSeen) return;
      // Called while drawing: work only when the marking or the track changed.
      const r = this.region || [], chosen = this.roll.selection;
      const seen = [this.tracks[this.selected], r[0], r[1], this.picked, this.roll.row, chosen.size, chosen.values().next().value, this.roll.curve];
      if (this.curveSeen && seen.every((v, i) => v === this.curveSeen[i])) return;
      this.curveSeen = seen;
      const target = this.curveTarget();
      if (!target) return;
      const curves = new Map((target.spots ? target.spots.map(p => p[2]) : target.notes.map(n => n[4] || [])).map(v => [JSON.stringify(v), v]));
      if (target.next) curves.set("", this.roll.curve);
      this.curveLabel.textContent = target.text;
      this.curveEditor.show(curves.size === 1 ? curves.values().next().value : [], curves.size > 1, curves.size > 0);
      const noted = this.notedCurves(target.spots).length;
      this.notedBox.hidden = !noted;
      this.notedBox.firstChild.textContent = noted === 1 ? "1 Note hat zusätzlich eine eigene Kurve." : `${noted} Noten haben zusätzlich eigene Kurven.`;
    }

    setCurve(curve) {
      this.curveSeen = null;
      const target = this.editable() && this.curveTarget();
      if (!target) { this.refreshCurve(); return; }
      if (target.notes) { this.roll.setCurve(curve); this.refreshCurve(); return; }
      const { spots } = target;
      if (spots.every(p => JSON.stringify(p[2]) === JSON.stringify(curve))) { this.refreshCurve(); return; }
      const t = M.shade(this.tracks[this.selected], spots, curve);
      this.setTrack(this.selected, { clips: t.clips, notes: t.notes },
        spots.length === 1 ? "Lautstärkekurve geändert · Sie läuft einmal über den Block." : "Lautstärkekurve geändert · Sie läuft einmal über jeden Block.");
    }

    /** The volume curve in the side panel. Every track with notes or recordings has it. */
    curveSection(box) {
      const roll = this.roll.row >= 0, how = "Punkt ziehen, Klick setzt einen neuen, Rechtsklick löscht ihn.";
      const hint = roll ? `Läuft über jede markierte Note. ${how} Ohne Markierung gilt sie für die nächsten neuen Noten.` :
        `Läuft einmal über jeden Block. ${how} Klicke einen Block an, um nur ihn zu ändern.` +
        (this.tracks[this.selected].instrument ? " Einzelne Noten änderst du in der Piano-Roll." : "");
      box.appendChild(U.el("div", "section", "LAUTSTÄRKEKURVE"));
      this.curveLabel = U.el("p", "curve-for");
      this.curveEditor = new SW.curve.Editor(curve => this.setCurve(curve), roll ? "Keine Noten" : "Kein Block");
      this.notedBox = U.el("div");
      this.notedBox.append(U.el("p", "facts"), U.button("Notenkurven entfernen", () => this.clearNotedCurves(), "field small"));
      box.append(this.curveLabel, this.curveEditor.node, this.notedBox, U.el("p", "facts", hint));
      this.curveSeen = null;
      this.refreshCurve();
    }

    inspector() {
      const box = $("inspector");
      box.textContent = "";
      const t = this.tracks[this.selected];
      if (!t) {
        box.appendChild(U.el("p", "empty-insp", "Keine Spur ausgewählt"));
        const hint = U.el("div", "note-box");
        hint.textContent = "Klicke links auf einen Spurnamen, um Lautstärke, Rolle und Klang einzustellen.";
        box.appendChild(hint);
        return;
      }
      const row = this.selected;
      const top = U.el("div", "insp-top");
      const color = t.instrument ? (M.BASSES.includes(t.instrument) ? "#b9a2ff" : B.COLORS.Keyboard) : B.COLORS[t.role];
      if (t.instrument) {
        const label = U.el("span", "role-btn", "Notenspur");
        label.style.color = color;
        top.appendChild(label);
      } else {
        const roleBtn = U.el("button", "role-btn");
        roleBtn.type = "button";
        roleBtn.style.color = color;
        roleBtn.append(t.role, U.el("span", "caret", "▾"));
        const menu = new U.Dropdown();
        for (const role of M.ROLES) {
          menu.add({ label: role, checked: () => this.tracks[row] && this.tracks[row].role === role, command: () => this.setRole(row, role) });
        }
        roleBtn.addEventListener("click", () => menu.open(roleBtn));
        roleBtn.title = "Rolle der Spur";
        top.appendChild(roleBtn);
      }
      const more = U.el("button", "icon-btn");
      more.type = "button";
      more.title = "Spur umbenennen, kürzen oder entfernen";
      more.appendChild(U.icon("more", "muted"));
      more.addEventListener("click", () => this.menus.lane.open(more));
      top.appendChild(more);
      box.appendChild(top);
      const name = U.el("button", "insp-name", t.name);
      name.type = "button";
      name.title = "Umbenennen";
      name.addEventListener("click", () => this.rename(row));
      box.appendChild(name);
      box.appendChild(this.slider("Lautstärke", t.gain, -30, 12, .5, v => `${v > 0 ? "+" : ""}${v.toFixed(1)} dB`,
        v => this.slideGain(row, v), v => this.dropGain(row, v)));
      if (t.instrument) {
        box.appendChild(U.el("div", "section", M.BASSES.includes(t.instrument) ? "BASS" : M.EFFECTS.includes(t.instrument) ? "DRUMS & EFFEKTE" : t.instrument === M.CUSTOM ? "EIGENER KLANG" : "MELODIE"));
        const sounds = U.el("div", "sounds");
        const offer = M.BASSES.includes(t.instrument) ? M.LOW_SOUNDS : M.EFFECTS.includes(t.instrument) ? M.DRUMS : M.MELODIES.concat(t.sample ? [M.CUSTOM] : []);
        // An older project may still play a sound that is no longer on offer.
        for (const s of M.OLD_SOUNDS.includes(t.instrument) ? [t.instrument].concat(offer) : offer) {
          const b = U.el("button", s === t.instrument ? "on" : "", s);
          b.type = "button";
          b.addEventListener("click", () => this.setSound(row, s));
          sounds.appendChild(b);
        }
        box.appendChild(sounds);
        const edit = U.button("Noten bearbeiten", () => this.openRoll(row), "field wide", "keys", "accent");
        edit.style.marginTop = "12px";
        box.appendChild(edit);
        box.appendChild(U.el("p", "facts", `${t.notes.length} ${t.notes.length === 1 ? "Note" : "Noten"}  ·  ${t.bpm} BPM`));
        if (t.instrument === M.CUSTOM) {
          const asset = this.assets.get(t.sample.asset);
          box.appendChild(U.el("p", "facts sample-name", `„${t.sample.name}“${asset ? `  ·  ${(asset.length / RATE).toFixed(2)} s` : ""}`));
          const rootRow = U.el("label", "root-row");
          rootRow.appendChild(U.el("span", null, "Grundton"));
          const pick = U.el("select");
          for (let p = M.LOW; p <= M.HIGH; p++) pick.appendChild(new Option(M.noteName(p), String(p)));
          pick.value = String(t.sample.root);
          pick.addEventListener("change", () => this.setRoot(row, Number(pick.value)));
          rootRow.appendChild(pick);
          box.appendChild(rootRow);
          box.appendChild(U.el("div", "note-box", "Auf dem Grundton spielt der Klang in Originalhöhe. Erkennt Songstudio ihn falsch, stelle ihn hier ein."));
        }
        const own = U.button(t.instrument === M.CUSTOM ? "Anderen Klang laden …" : "Eigenen Klang laden …", () => this.loadSample(row), "field wide", "open", "muted");
        own.style.marginTop = "8px";
        box.appendChild(own);
        this.curveSection(box);
        box.appendChild(U.el("div", "section", "FORMEN"));
        const labels = ["Brillanz", "Ausklang", "Raum"];
        labels.forEach((label, k) => {
          box.appendChild(this.slider(label, t.timbre[k], 0, 100, 1, v => `${Math.round(v)} %`, null, v => {
            const timbre = this.tracks[row].timbre.slice();
            timbre[k] = Math.round(v);
            this.setTrack(row, { timbre }, `${label} geändert.`);
          }));
        });
        const reset = U.button("Standard", () => this.setTrack(row, { timbre: M.DEFAULT_TIMBRE.slice() }, "Formen zurückgesetzt."), "field small");
        reset.style.marginTop = "8px";
        box.appendChild(reset);
      } else {
        const clips = t.clips.length;
        const length = M.trackEnd(t) - M.trackStart(t);
        box.appendChild(U.el("p", "facts", `${t.channels === 2 ? "Stereo" : "Mono"}  ·  ${clips} ${clips === 1 ? "Clip" : "Clips"}${clips ? "  ·  " + B.clock(length) : ""}`));
        if (clips) this.curveSection(box);
        const note = U.el("div", "note-box");
        note.innerHTML = t.role === "Gesang" ?
          "Auto-Tune, Hall, Chor und der Automix gibt es in der <a href=\"https://github.com/Hawk3388/songstudio/releases/latest\" target=\"_blank\" rel=\"noopener\">Desktop-App</a>. Speichere dein Projekt als .songstudio und öffne es dort." :
          t.role === "Melodievorlage" ? "Die Melodievorlage hörst du beim Abspielen mit. Sie kommt nie in den Export." :
          "Ziehe oben am Clipnamen, um einen Clip zu verschieben. Mit Strg+I teilst du ihn am Abspielkopf.";
        box.appendChild(note);
      }
    }

    /** Hear the fader while it moves. The undo step still needs the tracks as they were before. */
    slideGain(row, gain) {
      this.sliding = this.sliding || this.tracks;
      this.tracks = this.tracks.map((t, i) => (i === row ? Object.assign({}, t, { gain }) : t));
      this.engine.updateGains(this.tracks);
      this.board.draw();
    }

    dropGain(row, gain) {
      if (this.sliding) this.tracks = this.sliding;
      this.sliding = null;
      this.setTrack(row, { gain }, "Lautstärke geändert.", true);
    }

    slider(label, value, min, max, step, format, live, commit) {
      const wrap = U.el("div", "slider");
      const head = U.el("div", "slider-head");
      const text = U.el("b", null, format(value));
      head.append(U.el("span", null, label), text);
      const input = U.el("input");
      input.type = "range"; input.min = min; input.max = max; input.step = step; input.value = value;
      input.setAttribute("aria-label", label);
      const fill = () => input.style.setProperty("--fill", ((input.value - min) / (max - min) * 100) + "%");
      fill();
      input.addEventListener("input", () => { text.textContent = format(Number(input.value)); fill(); if (live) live(Number(input.value)); });
      input.addEventListener("change", () => commit(Number(input.value)));
      input.addEventListener("dblclick", () => {
        const neutral = label === "Lautstärke" ? 0 : M.DEFAULT_TIMBRE[["Brillanz", "Ausklang", "Raum"].indexOf(label)];
        if (neutral != null) { input.value = neutral; fill(); text.textContent = format(neutral); commit(neutral); }
      });
      wrap.append(head, input);
      return wrap;
    }

    setTrack(row, fields, status, live = false) {
      const tracks = this.tracks.slice();
      tracks[row] = Object.assign({}, tracks[row], fields);
      this.change(tracks, row, { status, live });
    }

    setRole(row, role) {
      this.setTrack(row, { role }, `Rolle: ${role}.` + (role === "Melodievorlage" ? " Die Vorlage kommt nicht in den Export." : ""));
    }

    setSound(row, sound) {
      const t = this.tracks[row];
      if (!t) return;
      if (sound === SW.Roll.LOAD_SOUND || (sound === M.CUSTOM && !t.sample)) {
        this.roll.refresh();
        this.loadSample(row);
        return;
      }
      if (t.instrument === sound) return;
      this.setTrack(row, { instrument: sound }, `Klang: ${sound}.`);
      this.roll.hear(sound === M.CUSTOM ? t.sample.root : 60 - (M.BASSES.includes(sound) ? 24 : 0));
    }

    /** Import a short sound for the piano roll. Without a row it gets a new note track. */
    async loadSample(row) {
      if (!this.editable()) return;
      const [file] = await U.choose(AUDIO_TYPES);
      if (!file) return;
      this.stopPlayback();
      this.busy = true;
      this.info(`„${file.name}“ wird geladen …`);
      let sample;
      try {
        if (file.size > 64 * 1024 * 1024) throw new Error(`Bitte einen kurzen Klang bis ${M.SAMPLE_SECONDS} Sekunden wählen.`);
        const prepared = M.prepareSample(await this.engine.decode(await file.arrayBuffer()));
        const asset = F.makeAsset(prepared.channels);
        this.assets.set(asset.id, asset);
        sample = { asset: asset.id, root: prepared.root, cents: prepared.cents, name: file.name.replace(/\.[^.]+$/, "").slice(0, 80) };
      } catch (error) {
        this.busy = false;
        this.info("");
        U.message("Klang nicht geladen", error.message);
        return;
      }
      this.busy = false;
      const found = `Grundton ${M.noteName(sample.root)}${sample.cents ? ` ${sample.cents > 0 ? "+" : ""}${sample.cents} Cent` : ""}`;
      const status = `Eigener Klang „${sample.name}“ geladen · ${found} · Spiele ihn auf den Tasten.`;
      if (row == null) {
        const bpm = (this.tracks.find(t => t.instrument) || { bpm: 120 }).bpm;
        let name = sample.name || "Klang";
        if (this.tracks.some(t => t.name === name)) name = this.freeName(name);
        const track = M.makeTrack({ name, role: "Keyboard", channels: 2, instrument: M.CUSTOM, bpm, sample });
        row = this.tracks.length;
        this.change(this.tracks.concat([track]), row, { rows: [row], status });
        this.openRoll(row);
      } else {
        this.setTrack(row, { instrument: M.CUSTOM, sample }, status);
        if (this.roll.row === row) this.roll.hear(sample.root);
      }
    }

    setRoot(row, rootNote) {
      const t = this.tracks[row];
      if (!t || !t.sample || t.sample.root === rootNote) return;
      this.setTrack(row, { sample: Object.assign({}, t.sample, { root: rootNote }) }, `Grundton ${M.noteName(rootNote)}.`);
    }

    setTempo(bpm) {
      const old = this.tracks[this.roll.row] ? this.tracks[this.roll.row].bpm : 120;
      if (bpm === old) return;
      const tracks = this.tracks.map(t => (t.instrument ? M.retimeTrack(t, bpm) : t));
      // The marking and the start point stay at their beat.
      const scale = v => Math.round(v * old / bpm), parts = this.selection().map(([row, lo, hi]) => [row, scale(lo), scale(hi)]);
      const place = parts.length ? this.location(parts) : { region: null };
      this.change(tracks, this.selected, Object.assign(place, { cursor: scale(this.cursor),
        status: `Tempo ${bpm} BPM · Gilt für alle Notenspuren. Aufnahmen bleiben unverändert.` }));
    }

    /** Notes copied before a change of the tempo fit the new one. */
    fitCopy() {
      const track = this.tracks.find(t => t.instrument), first = this.clipboard && this.clipboard.lanes.find(t => t.instrument);
      if (!track || !first || first.bpm === track.bpm) return;
      const scale = v => Math.round(v * first.bpm / track.bpm);
      if (this.noteCopy) this.noteCopy = M.retime(this.noteCopy, first.bpm, track.bpm);
      if (this.noteOrigin) this.noteOrigin = this.noteOrigin.map(scale);
      this.clipboard = M.atTempo(this.clipboard, track.bpm);
    }

    toggleFlag(row, flag) {
      const t = this.tracks[row];
      const tracks = this.tracks.slice();
      // Only one track is on solo at a time.
      if (flag === "solo" && !t.solo) tracks.forEach((o, i) => { if (o.solo) tracks[i] = Object.assign({}, o, { solo: false }); });
      tracks[row] = Object.assign({}, t, { [flag]: !t[flag] });
      // Muted and on solo contradict each other. The button pressed last counts.
      if (!t[flag]) tracks[row][flag === "solo" ? "mute" : "solo"] = false;
      const status = flag === "mute" ? (t.mute ? `„${t.name}“ ist wieder hörbar.` : `„${t.name}“ ist stumm.`) :
        (t.solo ? "Solo aus." : `Nur „${t.name}“ ist zu hören.`);
      this.change(tracks, row, { status, live: true });
    }

    // ---------- Menus ----------
    buildMenus() {
      const file = new U.Dropdown();
      file.add({ label: "Neuer Song", icon: "new", command: () => this.newSong() })
        .add({ label: "Projekt öffnen …", accel: "Strg+O", icon: "open", command: () => this.openProject() })
        .add({ label: "Projekt speichern", accel: "Strg+S", icon: "save", disabled: () => !this.tracks.length, command: () => this.saveProject() })
        .separator()
        .add({ label: "Als WAV exportieren …", icon: "export", disabled: () => !this.tracks.length, command: () => this.exportMix() })
        .add({ label: "Einstellungen …", accel: "Strg+,", icon: "sliders", command: () => this.settingsDialog() })
        .add({ label: "Über Songstudio Web", icon: "wave", command: () => this.about() });
      const edit = new U.Dropdown();
      const none = () => !this.region || !this.selectedRows().length;
      const groups = [
        [["Ausschneiden", "Strg+X", () => this.rangeEdit("cut"), none],
          ["Kopieren", "Strg+C", () => this.rangeEdit("copy"), none],
          ["Einfügen", "Strg+V", () => this.rangeEdit("paste"), () => !this.clipboard],
          ["Auf neue Spur duplizieren", "Strg+D", () => this.rangeEdit("duplicate"), none],
          ["Alles auswählen", "Strg+A", () => this.selectAll(), () => !this.tracks.length]],
        [["An Auswahlgrenzen teilen", "Strg+I", () => this.rangeEdit("split"), () => !this.selectedRows().length],
          ["Auf Auswahl zuschneiden", "", () => this.rangeEdit("trim"), none],
          ["Löschen", "Entf", () => this.rangeEdit("delete"), none],
          ["Löschen und Lücke schließen", "Strg+Alt+K", () => this.rangeEdit("close"), none]],
        [["Auswahl vergrößern", "Strg+E", () => this.zoomSelection(), () => !this.region]],
      ];
      groups.forEach((group, i) => {
        if (i) edit.separator();
        for (const [label, accel, command, disabled] of group) edit.add({ label, accel, command, disabled });
      });
      edit.add({ label: "An Clipgrenzen und Takt einrasten", checked: () => this.snap, command: () => { this.snap = !this.snap; this.info(this.snap ? "Einrasten an." : "Einrasten aus."); } });
      const track = new U.Dropdown();
      track.heading("Audiodatei laden");
      for (const role of M.ROLES) track.add({ label: ROLE_FILES[role] + " …", icon: B.ROLE_ICON[role], command: () => this.loadAudio(role) });
      track.heading("Selbst aufnehmen");
      track.add({ label: "Mikrofon oder Keyboard …", icon: "record", command: () => this.recordDialog() });
      track.add({ label: "Leere Mono-Spur", icon: "plus", command: () => this.addEmptyTrack(1) });
      track.add({ label: "Leere Stereo-Spur", icon: "plus", command: () => this.addEmptyTrack(2) });
      track.heading("Noten schreiben");
      track.add({ label: "Bass", icon: "keys", command: () => this.addNoteTrack("Bass") });
      track.add({ label: "Melodie", icon: "keys", command: () => this.addNoteTrack("Melodie") });
      track.add({ label: "Drums", icon: "keys", command: () => this.addNoteTrack("Drums") });
      track.add({ label: "Eigener Klang …", icon: "keys", command: () => this.loadSample(null) });
      const lane = new U.Dropdown();
      lane.add({ label: "Umbenennen …", command: () => this.rename(this.selected) })
        .add({ label: "Anfang am Abspielkopf kürzen", command: () => this.trimTrack(true) })
        .add({ label: "Ende am Abspielkopf kürzen", command: () => this.trimTrack(false) })
        .separator()
        .add({ label: "Spur entfernen", command: () => this.removeTrack(this.selected) });
      const notes = new U.Dropdown();
      notes.add({ label: "Bass", icon: "keys", command: () => this.addNoteTrack("Bass") });
      notes.add({ label: "Melodie", icon: "keys", command: () => this.addNoteTrack("Melodie") });
      notes.add({ label: "Drums", icon: "keys", command: () => this.addNoteTrack("Drums") });
      notes.add({ label: "Eigener Klang …", icon: "keys", command: () => this.loadSample(null) });
      // The right click in a track: first what concerns this place, then the clip or the selection.
      const spot = new U.Dropdown(), block = () => !this.region && !this.clipUnder(this.spot[0], this.spot[2]);
      const inside = t => t.clips.some(c => c.offset < this.spot[1] && this.spot[1] < M.clipEnd(c));
      const edge = () => this.tracks[this.spot[0]].clips.some(c => c.offset === this.spot[1] || M.clipEnd(c) === this.spot[1]);
      spot.heading(() => "Stelle " + B.stamp(this.spot[1]) + (edge() ? " · Blockgrenze" : ""))
        .add({ label: "Hier teilen", disabled: () => !inside(this.tracks[this.spot[0]]), command: () => this.splitHere() })
        .add({ label: "Alle Spuren hier teilen", disabled: () => !this.tracks.some(inside), command: () => this.splitHere(true) })
        .add({ label: "Alles ab hier markieren", disabled: () => this.spot[1] >= this.duration(), command: () => this.markFromHere() })
        .add({ label: "Hier einfügen", accel: "Strg+V", disabled: () => !this.clipboard, command: () => this.editHere("paste") })
        .heading(() => (this.region ? "Auswahl" : "Block"));
      for (const [label, accel, action] of [["Ausschneiden", "Strg+X", "cut"], ["Kopieren", "Strg+C", "copy"], ["Auf neue Spur duplizieren", "Strg+D", "duplicate"],
        ["Löschen", "Entf", "delete"], ["Löschen und Lücke schließen", "Strg+Alt+K", "close"]]) {
        spot.add({ label, accel, disabled: block, command: () => this.editHere(action) });
      }
      this.menus = { file, edit, track, lane, notes, spot };
    }

    bindToolbar() {
      $("file-btn").addEventListener("click", e => this.menus.file.open(e.currentTarget));
      $("edit-btn").addEventListener("click", e => this.menus.edit.open(e.currentTarget));
      $("add-btn").addEventListener("click", e => { if (this.editable()) this.menus.track.open(e.currentTarget); });
      $("back-btn").addEventListener("click", () => this.home());
      $("play-btn").addEventListener("click", () => { if (this.paused()) { this.stopPlayback(); this.info("Gestoppt."); } else this.play(); });
      $("pause-btn").addEventListener("click", () => this.pause());
      $("record-btn").addEventListener("click", () => this.record());
      $("loop-btn").addEventListener("click", () => this.toggleLoop());
      $("undo-btn").addEventListener("click", () => this.undo());
      $("redo-btn").addEventListener("click", () => this.redo());
      $("export-btn").addEventListener("click", () => this.exportMix());
      $("zoom-in").addEventListener("click", () => this.zoom(1.5));
      $("zoom-out").addEventListener("click", () => this.zoom(1 / 1.5));
      $("zoom-fit").addEventListener("click", () => this.zoomFit());
      $("start-open").addEventListener("click", () => this.openProject());
      $("start-beat").addEventListener("click", () => this.loadAudio("Beat"));
      $("start-record").addEventListener("click", () => this.record());
      $("start-notes").addEventListener("click", e => this.menus.notes.open(e.currentTarget));
    }

    // ---------- Keys ----------
    bindKeys() {
      document.addEventListener("keydown", e => {
        if (U.anyWindow() || e.defaultPrevented) return;
        const ctrl = e.ctrlKey || e.metaKey;
        const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
        const target = e.target;
        const typing = target && (target.tagName === "INPUT" && target.type !== "range" && target.type !== "checkbox" || target.tagName === "TEXTAREA" || target.isContentEditable);
        if (typing) return;
        const handled = this.shortcut(e, ctrl, k, target);
        if (handled) { e.preventDefault(); e.stopPropagation(); }
      });
      // A focused button would fire again when space is released; space is play/stop only.
      document.addEventListener("keyup", e => {
        if (e.key === " " && !U.anyWindow() && e.target && e.target.tagName === "BUTTON") e.preventDefault();
      });
    }

    shortcut(e, ctrl, k, target) {
      if (ctrl && !e.altKey) {
        if (k === "z" && !e.shiftKey) { this.undo(); return true; }
        if (k === "y" || (k === "z" && e.shiftKey)) { this.redo(); return true; }
        if (k === "s") { this.saveProject(); return true; }
        if (k === "o") { this.openProject(); return true; }
        if (k === ",") { this.settingsDialog(); return true; }
      }
      if (target && target.tagName === "SELECT" && !ctrl) return false;
      if (k === "Escape" && this.paused()) { this.stopPlayback(); this.info("Gestoppt."); return true; }
      if (this.roll.row >= 0 && this.editable() && this.roll.key(e)) return true;
      if (k === " ") { this.play(); return true; }
      if (ctrl && e.altKey && k === "k") { this.rangeEdit("close"); return true; }
      if (ctrl && !e.altKey) {
        const map = { x: "cut", c: "copy", v: "paste", d: "duplicate", i: "split" };
        if (map[k] && this.roll.row < 0) { this.rangeEdit(map[k]); return true; }
        if (k === "a" && this.roll.row < 0) { this.selectAll(); return true; }
        if (k === "e") { this.zoomSelection(); return true; }
        if (k === "f") { this.zoomFit(); return true; }
        return false;
      }
      if (e.altKey) return false;
      if (k === "r") { this.record(); return true; }
      if (k === "l") { this.toggleLoop(); return true; }
      if (k === "p") { this.pause(); return true; }
      if (k === "Home") { this.home(); return true; }
      if (k === "+" || k === "=") { this.zoom(1.5); return true; }
      if (k === "-") { this.zoom(1 / 1.5); return true; }
      if (this.roll.row >= 0) return false;
      if (k === "Delete" || k === "Backspace") { this.rangeEdit("delete"); return true; }
      if (k === "Escape") {
        this.board.letGo();
        this.region = this.picked = this.spot = null; this.rows = []; this.placing = this.named = null;
        this.updateRangeLabel(); this.board.draw();
        return true;
      }
      if (k === "ArrowLeft" || k === "ArrowRight") { this.nudge(k === "ArrowLeft" ? -1 : 1, e.shiftKey); return true; }
      if ((k === "ArrowUp" || k === "ArrowDown") && this.tracks.length) {
        const row = Math.max(0, Math.min(this.tracks.length - 1, this.selected + (k === "ArrowUp" ? -1 : 1)));
        this.select(row);
        this.board.reveal(row);
        this.board.draw();
        return true;
      }
      return false;
    }

    nudge(direction, extend) {
      if (!this.editable() || !this.tracks.length) return;
      this.stopPlayback();
      this.named = this.spot = null;
      const step = Math.max(1, Math.round(10 / this.scale));
      if (extend) {
        const [lo, hi] = this.region || [this.cursor, this.cursor];
        this.region = direction > 0 ? [lo, hi + step] : [Math.max(0, lo - step), hi];
        if (!this.selectedRows().length && this.tracks.length) this.select(0);
        this.updateRangeLabel();
        this.board.draw();
      } else {
        this.setCursor(this.cursor + direction * step);
      }
    }

    bindDrop() {
      let depth = 0;
      const show = on => { $("drop").hidden = !on; };
      root.addEventListener("dragenter", e => { if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) { depth++; show(true); e.preventDefault(); } });
      root.addEventListener("dragover", e => { if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) e.preventDefault(); });
      root.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) show(false); });
      root.addEventListener("drop", e => {
        e.preventDefault();
        depth = 0;
        show(false);
        const files = Array.from(e.dataTransfer.files || []);
        if (!files.length || !this.editable()) return;
        const project = files.find(f => f.name.toLowerCase().endsWith(".songstudio"));
        if (project) { this.loadProjectFile(project); return; }
        const guess = name => {
          const n = name.toLowerCase();
          if (/instrumental|beat|inst\b/.test(n)) return "Beat";
          if (/vocal|gesang|voice|stimme/.test(n)) return "Gesang";
          if (/keys|keyboard|piano/.test(n)) return "Keyboard";
          return this.tracks.some(t => t.role === "Beat") ? "Gesang" : "Beat";
        };
        this.addFiles(files.map(f => [f, guess(f.name)]));
      });
    }

    // ---------- Tracks ----------
    async loadAudio(role) {
      if (!this.editable()) return;
      const files = await U.choose(AUDIO_TYPES, true);
      if (files.length) this.addFiles(files.map(f => [f, role]));
    }

    async addFiles(list) {
      this.stopPlayback();
      this.busy = true;
      this.info(list.length === 1 ? `„${list[0][0].name}“ wird eingelesen …` : `${list.length} Dateien werden eingelesen …`);
      const added = [];
      const failed = [];
      for (const [file, role] of list) {
        try {
          const channels = await this.engine.decode(await file.arrayBuffer());
          if (!channels[0] || !channels[0].length) throw new Error("Die Datei enthält kein Audio.");
          const asset = F.makeAsset(channels);
          this.assets.set(asset.id, asset);
          const name = file.name.replace(/\.[^.]+$/, "") || this.freeName(role);
          added.push(M.makeTrack({
            name, role, channels: Math.min(2, channels.length),
            clips: [{ asset: asset.id, start: 0, stop: asset.length, offset: 0, name: "" }],
          }));
        } catch (error) {
          failed.push(`${file.name}: ${error.message}`);
        }
      }
      this.busy = false;
      if (added.length) {
        const first = this.tracks.length;
        if (!this.tracks.length) this.name = added[0].name;
        this.change(this.tracks.concat(added), first, { rows: [first], status: `${added.length} Spur${added.length === 1 ? "" : "en"} hinzugefügt.` });
        if (first === 0) this.zoomFit();
        this.board.reveal(first);
        this.board.draw();
      }
      if (failed.length) U.message("Datei nicht geladen", failed.join("\n"));
      else if (!added.length) this.info("");
    }

    addEmptyTrack(channels) {
      const name = this.freeName(channels === 2 ? "Stereo" : "Mono");
      const track = M.makeTrack({ name, role: "Gesang", channels });
      this.change(this.tracks.concat([track]), this.tracks.length, { rows: [this.tracks.length],
        status: "Neue Spur · Klicke an den Startpunkt und drücke R zum Aufnehmen." });
      this.board.reveal(this.tracks.length - 1);
      this.board.draw();
    }

    addNoteTrack(kind) {
      if (!this.editable()) return;
      const bpm = (this.tracks.find(t => t.instrument) || { bpm: 120 }).bpm;
      const track = M.makeTrack({ name: this.freeName(kind), role: "Keyboard", channels: 2,
        instrument: { Bass: "Bass", Drums: "Kick" }[kind] || "E-Piano", bpm });
      const row = this.tracks.length;
      this.change(this.tracks.concat([track]), row, { rows: [row], status: `${kind}-Spur hinzugefügt.` });
      const placing = this.placing;
      this.openRoll(row);
      // Copied before: back in the overview a click still chooses where to paste.
      this.placing = placing;
    }

    async rename(row) {
      const t = this.tracks[row];
      if (!t || !this.editable()) return;
      const name = await U.prompt("Spur umbenennen", "Name der Spur", t.name);
      if (name && name !== t.name && this.tracks[row] === t) this.setTrack(row, { name }, `Umbenannt in „${name}“.`);
    }

    trimTrack(start) {
      const t = this.tracks[this.selected];
      if (!t || !this.editable()) return;
      // Only the clip under the playhead. The others stay as they are.
      const clip = t.clips.find(c => c.offset < this.cursor && this.cursor < M.clipEnd(c));
      if (!clip) { this.info("Setze den Abspielkopf innerhalb des Clips an die Schnittstelle."); return; }
      const tracks = M.clear(this.tracks, [[this.selected, ...(start ? [clip.offset, this.cursor] : [this.cursor, M.clipEnd(clip)])]]);
      this.change(tracks, this.selected, { status: start ? "Anfang gekürzt." : "Ende gekürzt." });
    }

    removeTrack(row) {
      const t = this.tracks[row];
      if (!t || !this.editable()) return;
      if (this.roll.row === row) this.closeRoll();
      const tracks = this.tracks.filter((_, i) => i !== row);
      this.rows = [];
      this.region = null;
      this.change(tracks, Math.min(row, tracks.length - 1), { status: `„${t.name}“ entfernt · Strg+Z holt die Spur zurück.` });
    }

    /** Show the notes, from a frame on. A running song keeps playing. */
    openRoll(row, frame = null, clicked = false) {
      const t = this.tracks[row];
      if (!t || !t.instrument) return;
      this.selected = row;
      this.rows = [row];
      this.placing = this.named = null;
      $("board").style.visibility = "hidden";
      $("hscroll").style.visibility = "hidden";
      this.roll.open(row, frame, clicked);
      this.inspector();
    }

    closeRoll() {
      this.roll.close();
      $("board").style.visibility = "";
      $("hscroll").style.visibility = "";
      this.inspector();
      this.board.draw();
      setTimeout(() => $("board").focus(), 0);
    }

    // ---------- Editing ----------
    selectAll() {
      if (!this.tracks.length || !this.editable()) return;
      this.rows = this.tracks.map((_, i) => i);
      this.picked = this.spot = null;
      if (this.selected < 0) this.selected = 0;
      this.region = this.duration() ? [0, this.duration()] : null;
      this.cursor = 0;
      this.updateRangeLabel();
      this.board.draw();
    }

    /** Round a shift to the finest step that is easy to hit: sixteenth, eighth, half bar, bar. */
    onBeat(delta, start, bpm) {
      if (!this.snap) return Math.max(-start, Math.round(delta));
      const beat = RATE * 60 / bpm;
      const step = beat * ([.25, .5, 1, 2].find(part => part * beat * this.scale >= 8) || 4);
      return Math.round(Math.max(Math.ceil(-start / step), Math.round(delta / step)) * step);
    }

    /** Copied notes keep their place in the beat when put near a click. */
    inTime(frame) {
      const { start, lanes } = this.clipboard;
      if (M.edges(this.tracks).includes(frame) || !lanes.every(t => t.instrument)) return frame;
      return start + this.onBeat(frame - start, start, lanes[0].bpm);
    }

    clipUnder(row, frame) { return this.tracks[row].clips.find(c => c.offset <= frame && frame < M.clipEnd(c)); }

    /** Cut the clicked track, or all of them, at the place of the right click. */
    splitHere(everywhere = false) {
      if (!this.editable() || !this.spot) return;
      const [row, frame] = this.spot, inside = t => t.clips.some(c => c.offset < frame && frame < M.clipEnd(c));
      this.spot = null;
      const tracks = this.tracks.map((t, i) => ((everywhere || i === row) && inside(t) ? M.split(t, [frame]) : t));
      const cut = tracks.filter((t, i) => t !== this.tracks[i]).length;
      if (!cut) return;
      this.change(tracks, row, { rows: [row], region: null, cursor: frame,
        status: `Bei ${B.stamp(frame)} geteilt${everywhere ? ` · ${cut} Spur${cut === 1 ? "" : "en"}` : ""} · Strg+Z macht den Schritt rückgängig.` });
    }

    /** Everything behind the place of the right click, on all tracks. */
    markFromHere() {
      if (!this.editable() || !this.spot) return;
      const frame = this.spot[1], end = this.duration();
      this.spot = null;
      this.choose(this.tracks.map((_, row) => [row, frame, end]));
      this.board.draw();
      this.info("Alles ab hier markiert · Ziehe einen der Blöcke oben am Namen, dann wandert alles zusammen.");
    }

    /** Without a selection the clip under the right click is meant. Pasting goes to the place itself. */
    editHere(action) {
      const [row, at, frame] = this.spot;
      if (action === "paste") {
        this.setCursor(at);
        this.rows = [row]; this.picked = this.named = null;
        this.spot = [row, at, frame];
      } else if (!this.region) {
        const clip = this.clipUnder(row, frame);
        if (!clip) return;
        this.choose([[row, clip.offset, M.clipEnd(clip)]]);
        this.board.draw();
      }
      this.rangeEdit(action);
    }

    rangeEdit(action) {
      if (!this.editable()) return;
      const spot = this.spot;
      this.spot = null;
      let rows = this.selectedRows(), parts = this.selection();
      if (action === "paste" && !this.clipboard) {
        this.info("Markiere zuerst einen Bereich und kopiere ihn mit Strg+C.");
        return;
      }
      if (action !== "paste" && action !== "split" && !parts.length) {
        this.info("Klicke auf einen Clipnamen oder ziehe in der Spur, um etwas zu markieren.");
        return;
      }
      if (action === "split" && !rows.length) { this.info("Wähle zuerst eine Spur."); return; }
      let cursor = this.region ? this.region[0] : this.cursor, message = "";
      let tracks = this.tracks.slice();
      if (action === "copy" || action === "cut") {
        this.clipboard = M.grab(tracks, parts);
        const notes = this.clipboard.lanes.find(l => l.notes.length);
        this.noteCopy = notes ? notes.notes.map(n => [n[0] - notes.notes[0][0], n[1] - notes.notes[0][0], ...n.slice(2)]) : null;
        this.noteOrigin = notes ? [cursor, cursor + notes.notes[0][0]] : null;
        this.named = null;
        this.copied = action === "copy" ? String(parts) : null;
        if (action === "copy") {
          this.placing = "copy";
          this.board.draw();
          this.info("Kopiert · Klicke in die Zielspur und drücke Strg+V · Ein Klick auf den Spurnamen behält die Zeit bei.");
          return;
        }
      }
      if (action === "paste") {
        this.fitCopy();
        const behind = parts.length > 0 && this.copied === String(parts);
        let [left, right] = this.region || [cursor, cursor];
        if (behind) left = right;
        else if (spot) { rows = [spot[0]]; left = right = this.inTime(spot[1]); }
        else if (this.named != null && rows.length === 1 && rows[0] === this.named) left = right = this.clipboard.start;
        else if (left === right) left = right = this.inTime(left);
        ({ tracks, parts } = M.paste(tracks, rows, left, right, this.clipboard, behind));
        cursor = M.hull(parts)[0];
        this.named = null;
        this.copied = String(parts);
        if (rows.length && !M.rowsOf(parts).includes(rows[0])) message = "Noten und Aufnahmen brauchen eigene Spuren · Unten auf einer neuen Spur eingefügt.";
        else if (cursor !== left) message = "Eingefügt · Weil dort kein Platz war, in der nächsten Lücke.";
      } else if (action === "duplicate") {
        const first = tracks.length;
        rows = M.rowsOf(parts);
        const { lanes, start } = M.grab(tracks, parts);
        rows.forEach((row, n) => {
          const copy = M.shift(lanes[n], start);
          tracks.push(Object.assign(M.sibling(tracks, tracks[row]), { clips: copy.clips, notes: copy.notes }));
        });
        parts = parts.map(([row, lo, hi]) => [first + rows.indexOf(row), lo, hi]);
      } else if (action === "split") {
        for (const row of rows) {
          const own = parts.filter(p => p[0] === row);
          tracks[row] = M.split(tracks[row], own.length ? own.flatMap(p => [p[1], p[2]]) : [this.cursor]);
        }
      } else if (action === "trim") {
        for (const row of M.rowsOf(parts)) {
          const { lanes, start } = M.grab(tracks, parts.filter(p => p[0] === row));
          tracks[row] = M.shift(lanes[0], start);
        }
      } else {
        // Later clips stay where they are. Only "close" lets them move up.
        tracks = M.clear(tracks, parts, action === "close");
        parts = [];
      }
      if (M.sameContent(tracks, this.tracks)) {
        this.info("An dieser Stelle gibt es nichts zu bearbeiten.");
        return;
      }
      this.placing = action === "cut" || action === "paste" ? action : null;
      const messages = { cut: "Ausgeschnitten", paste: "Eingefügt", delete: "Gelöscht", close: "Gelöscht und Lücke geschlossen",
        trim: "Zugeschnitten", split: "Clip geteilt", duplicate: "Auswahl dupliziert" };
      const hint = action === "cut" ? "Klicke in die Zielspur und drücke Strg+V." : "Strg+Z macht den Schritt rückgängig.";
      const place = parts.length ? this.location(parts) : { rows, region: null, cursor };
      this.change(tracks, place.rows[0], Object.assign(place, { status: message || messages[action] + " · " + hint }));
      if (action === "paste" || action === "duplicate") { this.board.reveal(place.rows[0]); this.board.draw(); }
    }

    // ---------- View ----------
    zoom(factor, x = null) {
      if (!this.tracks.length) return;
      const anchorX = x == null ? (this.engine.mode ? this.board.x(this.playhead()) : this.board.x(this.cursor)) : x;
      const width = this.board.width();
      const ax = anchorX >= B.LEFT && anchorX <= width ? anchorX : B.LEFT + (width - B.LEFT) / 2;
      const at = this.viewStart + (ax - B.LEFT) / this.scale;
      this.scale = Math.max(4 / RATE, Math.min(4, this.scale * factor));
      this.viewStart = Math.max(0, at - (ax - B.LEFT) / this.scale);
      this.board.draw();
    }

    zoomFit() {
      const width = Math.max(200, this.board.width() - B.LEFT - 30);
      const length = Math.max(RATE * 10, this.duration());
      this.scale = width / length;
      this.viewStart = 0;
      this.board.draw();
    }

    zoomSelection() {
      if (!this.region || this.region[1] <= this.region[0]) return;
      const width = Math.max(200, this.board.width() - B.LEFT - 40);
      this.scale = Math.min(4, width / (this.region[1] - this.region[0]));
      this.viewStart = Math.max(0, this.region[0] - 20 / this.scale);
      this.board.draw();
    }

    // ---------- Transport ----------
    home() {
      if (this.engine.mode === "record") return;
      const playing = this.engine.mode === "play";
      if (this.paused()) { this.setCursor(0); this.movePause(); this.viewStart = 0; this.board.draw(); return; }
      this.stopPlayback();
      this.setCursor(0);
      this.viewStart = 0;
      this.board.draw();
      if (playing) this.play();
    }

    loopRange() {
      if (this.region && this.region[1] > this.region[0]) return this.region;
      const end = this.duration();
      return end > this.cursor ? [this.cursor, end] : null;
    }

    paused() { return this.engine.mode === "play" && this.engine.paused != null; }

    /** Hold the song where it is, or continue from there. */
    pause() {
      if (this.engine.mode === "record") { this.info("Eine Aufnahme lässt sich nicht pausieren · Stopp übernimmt sie."); return; }
      if (this.playPending || this.engine.mode !== "play") {
        this.info(this.playPending ? "Die Wiedergabe startet gleich." : "Pause hält einen laufenden Song an · Leertaste startet die Wiedergabe.");
        return;
      }
      if (this.paused()) { this.resume(); return; }
      this.engine.pause();
      this.info(`Pause bei ${B.stamp(this.engine.paused)} · Weiter mit P oder Leertaste`);
      this.updateTransport();
      this.updateTimer();
      this.board.draw();
      this.roll.draw();
    }

    async resume() {
      const from = this.engine.paused, end = this.duration(), region = this.playRegion;
      const loop = !this.loop ? null : region || (this.playFrom < end ? [this.playFrom, end] : [0, end]);
      const to = loop ? loop[1] : region ? region[1] : end;
      if (from >= to) { this.stopPlayback(); return; }
      this.playPending = true;
      try {
        if (await this.engine.play({ tracks: this.tracks, assets: this.assets, from, end: to, loop })) this.info("Wiedergabe läuft.");
      } catch (error) {
        this.fail(error);
      }
      this.playPending = false;
      this.updateTransport();
    }

    /** While paused a click into the time ruler moves the place to continue from. */
    movePause() {
      this.playRegion = this.region && this.region[1] > this.region[0] ? this.region : null;
      this.playFrom = this.engine.paused = this.startPoint();
      this.info(`Pause bei ${B.stamp(this.engine.paused)} · Weiter mit P oder Leertaste`);
      this.updateTimer();
      this.board.draw();
      this.roll.draw();
    }

    async play() {
      if (this.engine.mode === "record") { this.record(); return; }
      if (this.paused() && !this.playPending) { this.resume(); return; }
      if (this.engine.mode === "play" || this.playPending) {
        this.stopPlayback();
        this.info("Gestoppt.");
        return;
      }
      if (!this.tracks.length || this.busy || this.recordStarting) return;
      const end = this.duration();
      if (!end) { this.info("Füge zuerst eine Spur mit Audio oder Noten hinzu."); return; }
      let from = this.region && this.region[1] > this.region[0] ? this.region[0] : this.cursor;
      if (from >= end) { from = 0; this.cursor = 0; }
      const loop = this.loop ? this.loopRange() : null;
      this.playRegion = this.region && this.region[1] > this.region[0] ? this.region : null;
      this.playFrom = from;
      this.playPending = true;
      if (this.tracks.some(t => t.instrument)) this.info("Noten werden vorbereitet …");
      try {
        const started = await this.engine.play({ tracks: this.tracks, assets: this.assets, from, end: loop ? loop[1] : (this.region && this.region[1] > this.region[0] ? this.region[1] : end), loop });
        if (started) {
          this.info(this.loop ? "Loop läuft · L schaltet ihn aus." : "Wiedergabe läuft.");
        }
      } catch (error) {
        this.fail(error);
      }
      this.playPending = false;
      this.updateTransport();
    }

    restartPlayback() {
      const pos = this.engine.position();
      const end = this.duration();
      if (pos == null || pos >= end) { this.stopPlayback(); return; }
      // What plays keeps its range, wherever the start point was set in the meantime.
      const region = this.playRegion, loop = !this.loop ? null : region || (this.playFrom < end ? [this.playFrom, end] : [0, end]);
      this.engine.swap({ tracks: this.tracks, assets: this.assets, end: region ? region[1] : end, loop }).catch(error => this.fail(error));
    }

    /** Continue at the start point, for a click into the time ruler. */
    playFromStart() {
      if (this.paused()) { this.movePause(); return; }
      this.stopPlayback();
      this.play();
    }

    stopPlayback() {
      this.playPending = false;
      if (this.engine.mode !== "play") return;
      this.engine.stop();
      this.updateTransport();
      this.updateTimer();
      this.board.draw();
      this.roll.draw();
    }

    toggleLoop() {
      if (this.engine.mode === "record") return;
      this.loop = !this.loop;
      this.updateTransport();
      if (this.engine.mode === "play") {
        this.playRegion = this.loop ? (this.region && this.region[1] > this.region[0] ? this.region : this.playRegion) : null;
        this.restartPlayback();
      }
      this.info(this.loop ? "Loop an · Die Auswahl oder der Abschnitt ab dem Abspielkopf wiederholt sich." : "Loop aus.");
    }

    // ---------- Recording ----------
    async record(forceNew = false) {
      if (this.engine.mode === "record") { this.finishRecording(); return; }
      if (this.busy || this.recordStarting) return;
      this.stopPlayback();
      const before = this.tracks;
      const sel = this.tracks[this.selected];
      let row;
      let tracks = this.tracks;
      if (!forceNew && sel && !sel.instrument && (sel.role === "Gesang" || sel.role === "Keyboard") && this.selectedRows().length === 1) {
        row = this.selected;
      } else {
        // A new lane appears right away, so it is obvious where the take goes.
        const track = M.makeTrack({ name: this.freeName("Gesang"), role: "Gesang", channels: this.settings.channels });
        tracks = this.tracks.concat([track]);
        row = tracks.length - 1;
      }
      const start = this.region && this.region[1] > this.region[0] ? this.region[0] : this.cursor;
      this.recordBefore = { tracks: before, snapshot: this.snapshot() };
      this.tracks = tracks;
      this.selected = row; this.rows = [row]; this.region = null;
      this.cursor = start;
      this.recordRow = row;
      if (this.roll.row >= 0) this.closeRoll();
      const target = tracks[row];
      const ctxRate = () => (this.engine.ctx ? this.engine.ctx.sampleRate : RATE);
      this.recordPreview = { start, points: [], block: 2048 * RATE / 48000, frames: 0 };
      this.recordStarting = true;
      this.render();
      this.board.reveal(row);
      this.board.draw();
      this.info("Mikrofon wird gestartet …");
      try {
        await this.engine.startRecording({
          deviceId: this.settings.inputId, channels: target.channels, assets: this.assets,
          tracks: tracks.filter((_, i) => i !== row), from: start, end: M.duration(tracks), backing: this.settings.backing,
          onChunk: chans => {
            const p = this.recordPreview;
            if (!p) return;
            const frames = chans[0].length * RATE / ctxRate();
            p.block = frames;
            p.points.push([p.start + p.frames + frames, chans.map(d => { let m = 0; for (let i = 0; i < d.length; i++) m = Math.max(m, Math.abs(d[i])); return m; })]);
            p.frames += frames;
          },
        });
        this.recordStarting = false;
        this.updateTransport();
        this.render();
        this.info(`Aufnahme läuft in „${target.name}“ · R oder Leertaste stoppt.` + (this.settings.backing && tracks.length > 1 ? " Verwende Kopfhörer." : ""));
      } catch (error) {
        this.recordStarting = false;
        this.recordRow = null;
        this.recordPreview = null;
        this.tracks = before;
        this.recordBefore = null;
        this.engine.mode = null;
        this.render();
        this.fail(error, "Aufnahme nicht möglich");
      }
    }

    async finishRecording() {
      const row = this.recordRow;
      const base = this.recordBefore;
      const start = this.recordPreview ? this.recordPreview.start : this.cursor;
      this.info("Aufnahme wird gespeichert …");
      let result = null;
      try {
        result = await this.engine.stopRecording();
      } catch (error) {
        this.fail(error);
      }
      this.recordRow = null;
      this.recordPreview = null;
      this.recordBefore = null;
      const tracks = this.tracks;
      this.tracks = base.tracks;
      if (!result || !result.channels[0] || result.channels[0].length < RATE * .05) {
        this.apply(base.tracks, base.snapshot.selected, { rows: base.snapshot.rows, cursor: start, status: "Die Aufnahme war zu kurz und wurde verworfen." });
        return;
      }
      const asset = F.makeAsset(result.channels);
      this.assets.set(asset.id, asset);
      const length = asset.length, offset = Math.max(0, result.offset);
      const target = tracks[row];
      const next = tracks.slice();
      const previous = M.section(target.clips, offset, offset + length);
      next[row] = M.splice(target, offset, offset + length, { clips: [{ asset: asset.id, start: 0, stop: length, offset: 0, name: "" }], notes: [] }, length);
      let status = `Aufnahme in „${target.name}“ · ${(length / RATE).toFixed(1)} s · Strg+Z macht sie rückgängig.`;
      if (previous.length) {
        // Keep what was overwritten as a muted take, never lose a recording.
        next.splice(row + 1, 0, M.makeTrack({ name: target.name + " – vorheriger Take", role: target.role, channels: target.channels, mute: true, clips: previous }));
        status += " Der überschriebene Teil liegt stumm darunter.";
      }
      this.undoStack.push(base.snapshot);
      this.redoStack = [];
      this.apply(next, row, { rows: [row], region: null, cursor: start, status });
      this.updateTransport();
    }

    recordDialog() {
      if (!this.editable()) return;
      const win = new U.Window("Neue Aufnahme", { width: 460 });
      const row = (label, control) => {
        const r = U.el("div", "field-row");
        r.append(U.el("label", null, label), control);
        win.body.appendChild(r);
      };
      const input = U.el("select");
      input.appendChild(new Option("Standard-Eingang", ""));
      row("Eingang", input);
      const seg = U.el("div", "segmented");
      let channels = this.settings.channels;
      for (const [label, n] of [["Mono", 1], ["Stereo", 2]]) {
        const b = U.el("button", n === channels ? "on" : "", label);
        b.type = "button";
        b.addEventListener("click", () => { channels = n; for (const x of seg.children) x.classList.toggle("on", x === b); });
        seg.appendChild(b);
      }
      row("Kanäle", seg);
      const check = U.el("label", "check-row");
      const backing = U.el("input");
      backing.type = "checkbox";
      backing.checked = this.settings.backing;
      check.append(backing, document.createTextNode("Vorhandene Spuren beim Aufnehmen hören"));
      win.body.appendChild(check);
      const hint = U.el("p", "hint", "Mono für ein Mikrofon, Stereo für ein Keyboard am Line-Eingang. Verwende Kopfhörer, damit die Begleitung nicht mit aufgenommen wird.");
      win.body.appendChild(hint);
      this.fillInputs(input, hint);
      win.buttons([
        U.button("Abbrechen", () => win.cancel()),
        U.button("Aufnahme starten", () => {
          this.settings = Object.assign({}, this.settings, { inputId: input.value, channels, backing: backing.checked });
          SW.store.settings(this.settings).catch(() => {});
          win.dismiss();
          this.record(true);
        }, "accent", "record", "dark"),
      ]);
      win.present();
    }

    async fillInputs(select, hint) {
      try {
        let devices = await this.engine.inputs();
        if (devices.length && devices.every(d => !d.label) && hint) {
          const ask = U.button("Mikrofon freigeben", async () => {
            try {
              const stream = await this.engine.microphone("", 1);
              stream.getTracks().forEach(t => t.stop());
              ask.remove();
              this.fillInputs(select, null);
            } catch (error) {
              hint.textContent = error.message;
              hint.classList.add("warn");
            }
          }, "field small");
          ask.style.marginTop = "8px";
          hint.after(ask);
        }
        select.textContent = "";
        select.appendChild(new Option("Standard-Eingang", ""));
        devices = devices.filter(d => d.deviceId && d.deviceId !== "default" && d.deviceId !== "communications");
        devices.forEach((d, i) => select.appendChild(new Option(d.label || `Eingang ${i + 1}`, d.deviceId)));
        select.value = devices.some(d => d.deviceId === this.settings.inputId) ? this.settings.inputId : "";
      } catch (error) {
        /* device list is optional */
      }
    }

    // ---------- Projects ----------
    newSong() {
      if (!this.editable()) return;
      this.stopPlayback();
      if (!this.tracks.length) return;
      if (this.roll.row >= 0) this.closeRoll();
      this.rows = [];
      this.change([], -1, { region: null, cursor: 0, name: "Neuer Song", status: "Neuer Song · Strg+Z holt den alten zurück." });
      this.viewStart = 0;
    }

    async openProject() {
      if (!this.editable()) return;
      const files = await U.choose(".songstudio,application/zip");
      if (files.length) this.loadProjectFile(files[0]);
    }

    async loadProjectFile(file) {
      this.stopPlayback();
      this.busy = true;
      this.info(`„${file.name}“ wird geöffnet …`);
      try {
        const { tracks, assets } = await F.loadSongstudio(await file.arrayBuffer(), audio => this.engine.resample(audio.channels, audio.rate));
        for (const [id, asset] of assets) this.assets.set(id, asset);
        this.busy = false;
        if (this.roll.row >= 0) this.closeRoll();
        this.rows = [];
        this.change(tracks, tracks.length ? 0 : -1, { rows: tracks.length ? [0] : [], region: null, cursor: 0,
          name: file.name.replace(/\.songstudio$/i, ""), status: `Projekt geöffnet · ${tracks.length} Spuren.` + (this.undoStack.length > 1 ? " Strg+Z kehrt zum vorherigen Song zurück." : "") });
        this.zoomFit();
      } catch (error) {
        this.busy = false;
        this.fail(error, "Projekt nicht geöffnet");
      }
    }

    saveProject() {
      if (!this.tracks.length) { this.info("Es gibt noch nichts zu speichern."); return; }
      if (!this.editable()) return;
      try {
        U.download(F.saveSongstudio(this.tracks, this.assets), this.safeName() + ".songstudio", "application/zip");
        this.info("Projekt gespeichert · Öffne die Datei hier oder in der Desktop-App von Songstudio.");
      } catch (error) {
        this.fail(error, "Speichern nicht möglich");
      }
    }

    safeName() {
      return (this.name || "Songstudio").replace(/[\\/:*?"<>|]+/g, "_").trim() || "Songstudio";
    }

    async exportMix() {
      if (!this.editable()) return;
      if (!this.tracks.some(t => t.role !== "Melodievorlage" && (t.clips.length || t.notes.length))) {
        this.info("Für den Export eine Musik- oder Gesangsspur hinzufügen.");
        return;
      }
      this.stopPlayback();
      const win = new U.Window("Exportieren", { closable: false, width: 400 });
      win.body.appendChild(U.el("p", "text", `„${this.safeName()}.wav“ wird berechnet …`));
      const bar = U.el("div", "progress");
      bar.appendChild(U.el("div"));
      win.body.appendChild(bar);
      win.present();
      this.busy = true;
      try {
        await new Promise(r => setTimeout(r, 30));
        const { channels, peak } = await this.engine.renderMix(this.tracks, this.assets);
        const wav = F.encodeWav(channels, RATE, "pcm24");
        U.download([wav], this.safeName() + ".wav", "audio/wav");
        const seconds = (channels[0].length / RATE).toFixed(1);
        this.info(`${this.safeName()}.wav exportiert · ${seconds} s, 24 Bit` + (peak > .98 ? " · Der Mix war zu laut und wurde leiser gemacht." : ""));
      } catch (error) {
        this.fail(error, "Export nicht möglich");
      } finally {
        this.busy = false;
        win.dismiss();
      }
    }

    // ---------- Settings ----------
    async settingsDialog() {
      const win = new U.Window("Einstellungen", { width: 480 });
      win.body.appendChild(U.el("h3", null, "Audiogeräte"));
      const row = (label, control) => {
        const r = U.el("div", "field-row");
        r.append(U.el("label", null, label), control);
        win.body.appendChild(r);
      };
      const input = U.el("select");
      row("Eingang", input);
      const hint = U.el("p", "hint", "Die Gerätenamen zeigt der Browser erst, wenn du den Mikrofonzugriff einmal erlaubt hast.");
      win.body.appendChild(hint);
      this.fillInputs(input, hint);
      let output = null;
      if (this.engine.canChooseOutput()) {
        output = U.el("select");
        output.appendChild(new Option("Standard-Ausgang", ""));
        row("Ausgang", output);
        this.engine.outputs().then(list => {
          list.filter(d => d.deviceId && d.deviceId !== "default" && d.deviceId !== "communications")
            .forEach((d, i) => output.appendChild(new Option(d.label || `Ausgang ${i + 1}`, d.deviceId)));
          output.value = Array.from(output.options).some(o => o.value === this.settings.outputId) ? this.settings.outputId : "";
        }).catch(() => {});
      }
      const check = U.el("label", "check-row");
      const backing = U.el("input");
      backing.type = "checkbox";
      backing.checked = this.settings.backing;
      check.append(backing, document.createTextNode("Vorhandene Spuren beim Aufnehmen hören"));
      win.body.appendChild(check);
      win.body.appendChild(U.el("h3", null, "Sitzung"));
      const usage = U.el("p", "hint", "Dein Song bleibt nur in diesem Browser gespeichert, auch nach dem Schließen. Für ein Backup oder ein anderes Gerät speichere ihn als .songstudio.");
      win.body.appendChild(usage);
      if (navigator.storage && navigator.storage.estimate) {
        navigator.storage.estimate().then(e => {
          if (e.usage != null) usage.textContent += ` Belegt: ${(e.usage / 1048576).toFixed(0)} MB.`;
        }).catch(() => {});
      }
      const clear = U.button("Sitzung löschen", async () => {
        const ok = await U.message("Sitzung löschen?", "Alle Spuren und Aufnahmen werden aus diesem Browser entfernt. Das lässt sich nicht rückgängig machen.", [["Abbrechen", false], ["Löschen", true, true]]);
        if (!ok) return;
        win.dismiss();
        this.stopPlayback();
        if (this.roll.row >= 0) this.closeRoll();
        this.undoStack = []; this.redoStack = [];
        this.assets = new Map();
        this.engine.forget(new Set());
        this.clipboard = null; this.noteCopy = null; this.placing = this.named = null;
        this.apply([], -1, { rows: [], region: null, cursor: 0, name: "Neuer Song", status: "Sitzung gelöscht." });
        await SW.store.clear().catch(() => {});
      }, "danger small");
      clear.style.marginTop = "8px";
      win.body.appendChild(clear);
      win.body.appendChild(U.el("h3", null, "Über"));
      const about = U.el("p", "hint");
      about.innerHTML = `Songstudio Web ${VERSION}. Auto-Tune, Effekte, Automix und MP3-Export gibt es in der <a href="https://github.com/Hawk3388/songstudio/releases/latest" target="_blank" rel="noopener">Desktop-App für Windows</a>.`;
      win.body.appendChild(about);
      win.buttons([
        U.button("Abbrechen", () => win.cancel()),
        U.button("Übernehmen", async () => {
          this.settings = Object.assign({}, this.settings, { inputId: input.value, backing: backing.checked, outputId: output ? output.value : "" });
          win.dismiss();
          SW.store.settings(this.settings).catch(() => {});
          try {
            await this.engine.setOutput(this.settings.outputId);
            this.info("Einstellungen übernommen.");
          } catch (error) {
            this.info("Der Ausgang lässt sich in diesem Browser nicht wechseln.");
          }
        }, "accent"),
      ]);
      win.present();
    }

    about() {
      U.message("Über Songstudio Web",
        `Songstudio Web ${VERSION}\nMehrspur-Editor im Browser. Deine Audiodateien und Aufnahmen bleiben auf deinem Gerät, nichts wird hochgeladen.\nProjekte (.songstudio) lassen sich mit der Desktop-App austauschen. Dort gibt es zusätzlich Auto-Tune, Effekte, Automix und MP3-Export.`);
    }

    fail(error, title = "Fehler") {
      const text = error && error.message ? error.message : String(error);
      this.info(text);
      U.message(title, text);
    }

    // ---------- Session ----------
    persist() {
      clearTimeout(this.saveTimer);
      this.saveTimer = setTimeout(() => { this.saveTimer = null; this.saveNow(); }, 400);
    }

    sessionState() {
      return {
        version: 1, name: this.name, cursor: this.cursor, selected: this.selected,
        tracks: this.tracks.map(t => Object.assign({}, t)),
      };
    }

    async saveNow() {
      if (this.restoring) return;
      try {
        await SW.store.save(this.sessionState(), this.assets);
        this.saveError = false;
      } catch (error) {
        if (!this.saveError) this.info("Die Sitzung konnte nicht im Browser gespeichert werden. Speichere dein Projekt als Datei (Strg+S).");
        this.saveError = true;
      }
    }

    async restore() {
      this.restoring = true;
      try {
        this.settings = Object.assign(this.settings, await SW.store.settings());
        if (this.settings.outputId) this.engine.outputId = this.settings.outputId;
        const saved = await SW.store.load();
        if (saved && !this.tracks.length) {
          for (const record of saved.assets) this.assets.set(record.id, F.makeAsset(record.channels, record.id));
          // Sessions before note clips kept notes only. They get their clips here.
          this.tracks = saved.state.tracks.map(t => M.makeTrack(t)).map(t => (t.instrument ? M.withContent(t, t.clips, t.notes) : t));
          this.name = saved.state.name || "Neuer Song";
          this.cursor = saved.state.cursor || 0;
          this.selected = Math.min(saved.state.selected == null ? 0 : saved.state.selected, this.tracks.length - 1);
          this.rows = this.selected >= 0 ? [this.selected] : [];
          this.render();
          this.zoomFit();
          this.info("Letzte Sitzung wiederhergestellt.");
        } else if (!this.tracks.length) {
          this.info("Willkommen bei Songstudio Web.");
        }
        const keep = new Set();
        for (const t of this.tracks) for (const id of M.assetIds(t)) keep.add(id);
        await SW.store.prune(keep);
      } catch (error) {
        this.info("Die letzte Sitzung konnte nicht geladen werden.");
      }
      this.restoring = false;
      if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
    }
  }

  root.addEventListener("DOMContentLoaded", () => { root.songstudio = new App(); });
})(window);
