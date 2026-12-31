"use strict";
// Spuransicht: Spurköpfe links, Clips und Noten rechts, Zeitleiste oben. Gezeichnet wie in arrangement.py.
(function (root) {
  const M = root.SW.model;
  const RATE = M.RATE;
  const LEFT = 182, RULER = 32, HEADER = 21, SNAP = 8;
  const C = {
    BG: "#10131c", PAPER: "#191e2b", INK: "#f0f4fc", SOFT: "#a4b1ca", GRID: "#232b3e", LIGHT: "#d4dff2",
    ACCENT: "#62e2c2", SUB: "#161b28", FIELD: "#293247", EDGE: "#30394e",
  };
  const COLORS = { Beat: "#78bbff", Gesang: "#ffad88", Keyboard: "#61dfc1", Melodievorlage: "#b9a2ff" };
  const FILLS = { Beat: "#19344f", Gesang: "#432f31", Keyboard: "#153c3b", Melodievorlage: "#322a4d" };
  const ROLE_ICON = { Beat: "beat", Gesang: "mic", Keyboard: "keys", Melodievorlage: "guide" };
  const FONT = '"Segoe UI", system-ui, -apple-system, sans-serif';
  const MONO = '"Cascadia Mono", Consolas, "SF Mono", monospace';

  function clock(frame) {
    const s = Math.max(0, frame) / RATE;
    const m = Math.floor(s / 60);
    return String(m).padStart(2, "0") + ":" + (s - m * 60).toFixed(1).padStart(4, "0");
  }

  function stamp(frame) {
    const s = Math.max(0, frame) / RATE;
    const m = Math.floor(s / 60);
    return String(m).padStart(2, "0") + ":" + (s - m * 60).toFixed(3).padStart(6, "0");
  }

  class Board {
    constructor(app, canvas, scrollbar) {
      this.app = app;
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.scrollbar = scrollbar;
      this.thumb = scrollbar.firstElementChild;
      this.scrollY = 0;
      this.drag = null;
      this.hover = null;
      this.atlas = new Image();
      this.atlas.src = "symbole.png";
      this.atlas.onload = () => this.draw();
      canvas.addEventListener("pointerdown", e => this.down(e));
      canvas.addEventListener("pointermove", e => this.move(e));
      canvas.addEventListener("pointerup", e => this.up(e));
      canvas.addEventListener("pointercancel", e => this.up(e));
      canvas.addEventListener("dblclick", e => this.double(e));
      canvas.addEventListener("contextmenu", e => this.context(e));
      canvas.addEventListener("wheel", e => this.wheel(e), { passive: false });
      canvas.addEventListener("pointerleave", () => { this.hover = null; this.canvas.style.cursor = ""; });
      let thumbDrag = null;
      this.thumb.addEventListener("pointerdown", e => {
        thumbDrag = { x: e.clientX, start: app.viewStart };
        this.thumb.setPointerCapture(e.pointerId);
        e.stopPropagation();
      });
      this.thumb.addEventListener("pointermove", e => {
        if (!thumbDrag) return;
        const extent = this.extent();
        const px = this.scrollbar.clientWidth;
        app.viewStart = Math.max(0, Math.min(extent - this.span(), thumbDrag.start + (e.clientX - thumbDrag.x) / px * extent));
        this.draw();
      });
      this.thumb.addEventListener("pointerup", () => { thumbDrag = null; });
      scrollbar.addEventListener("pointerdown", e => {
        if (e.target !== scrollbar) return;
        const r = scrollbar.getBoundingClientRect();
        const extent = this.extent();
        app.viewStart = Math.max(0, Math.min(extent - this.span(), (e.clientX - r.left) / r.width * extent - this.span() / 2));
        this.draw();
      });
    }

    // ---------- Geometry ----------
    width() { return this.canvas.clientWidth; }
    height() { return this.canvas.clientHeight; }
    span() { return Math.max(1, (this.width() - LEFT) / this.app.scale); }
    extent() { return Math.max(this.app.duration() * 1.05 + RATE * 2, this.app.viewStart + this.span()); }
    x(frame) { return LEFT + (frame - this.app.viewStart) * this.app.scale; }
    frame(x) { return Math.max(0, Math.round(this.app.viewStart + (x - LEFT) / this.app.scale)); }

    rowHeight(t) { return t.channels === 2 && !t.instrument ? 148 : 96; }

    tops() {
      const tops = [RULER - this.scrollY];
      for (const t of this.app.tracks) tops.push(tops[tops.length - 1] + this.rowHeight(t));
      return tops;
    }

    rowAt(y) {
      const tops = this.tops();
      if (y < RULER) return -2;
      for (let i = 0; i + 1 < tops.length; i++) if (y >= tops[i] && y < tops[i + 1]) return i;
      return -1;
    }

    contentHeight() {
      return this.app.tracks.reduce((h, t) => h + this.rowHeight(t), 0) + 120;
    }

    clampScroll() {
      this.scrollY = Math.max(0, Math.min(this.scrollY, this.contentHeight() - (this.height() - RULER)));
    }

    reveal(row) {
      const tops = this.tops();
      if (row < 0 || row >= this.app.tracks.length) return;
      const top = tops[row] + this.scrollY, bottom = tops[row + 1] + this.scrollY;
      if (bottom > this.scrollY + this.height()) this.scrollY = bottom - this.height() + 4;
      else if (top < this.scrollY + RULER) this.scrollY = top - RULER;
      this.clampScroll();
    }

    snapFrame(frame, extra = []) {
      if (!this.app.snap) return frame;
      let best = frame, dist = SNAP / this.app.scale;
      for (const e of M.edges(this.app.tracks).concat(extra)) {
        if (Math.abs(e - frame) < dist) { dist = Math.abs(e - frame); best = e; }
      }
      this.snapLine = best !== frame ? best : null;
      return best;
    }

    /** On note tracks the beat counts, so that no marked range cuts a note at its start. */
    snapAt(frame, row) {
      const edge = this.snapFrame(frame), t = this.app.tracks[row];
      if (!t || !t.instrument || t.clips.some(c => c.offset === edge || M.clipEnd(c) === edge)) return edge;
      this.snapLine = null;
      return this.app.onBeat(frame, 0, t.bpm);
    }

    // ---------- Drawing ----------
    resize() {
      const ratio = root.devicePixelRatio || 1;
      const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
      if (this.canvas.width !== Math.round(w * ratio) || this.canvas.height !== Math.round(h * ratio)) {
        this.canvas.width = Math.round(w * ratio);
        this.canvas.height = Math.round(h * ratio);
      }
      this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    }

    request() {
      if (this.pending) return;
      this.pending = requestAnimationFrame(() => { this.pending = 0; this.draw(); });
    }

    icon(name, tone, x, y) {
      if (!this.atlas.complete || !this.atlas.naturalWidth) return;
      const i = root.SW.ui.SYMBOLS.indexOf(name), row = ["light", "muted", "dark", "accent", "disabled"].indexOf(tone);
      this.ctx.drawImage(this.atlas, i * 20, row * 20, 20, 20, x - 10, y - 10, 20, 20);
    }

    text(s, x, y, color, size = 10, weight = "normal", align = "left", font = FONT) {
      const c = this.ctx;
      c.fillStyle = color;
      c.font = `${weight} ${Math.round(size * 1.333)}px ${font}`;
      c.textAlign = align;
      c.textBaseline = "middle";
      c.fillText(s, x, y);
    }

    rect(x, y, w, h, color) {
      this.ctx.fillStyle = color;
      this.ctx.fillRect(x, y, w, h);
    }

    line(x1, y1, x2, y2, color) {
      const c = this.ctx;
      c.strokeStyle = color;
      c.lineWidth = 1;
      c.beginPath();
      c.moveTo(Math.round(x1) + .5, Math.round(y1) + .5);
      c.lineTo(Math.round(x2) + .5, Math.round(y2) + .5);
      c.stroke();
    }

    draw() {
      const app = this.app;
      app.refreshCurve();
      this.resize();
      const c = this.ctx, width = this.width(), height = this.height();
      c.clearRect(0, 0, width, height);
      if (!app.tracks.length) { this.scrollbar.hidden = true; return; }
      this.clampScroll();
      const tops = this.tops();
      this.rect(0, 0, width, height, C.BG);
      this.rect(0, RULER, LEFT, height, C.SUB);
      // Tracks first, the ruler stays on top when scrolling.
      const selectedRows = app.selectedRows();
      app.tracks.forEach((t, i) => {
        const y = tops[i], bottom = tops[i + 1];
        if (bottom < RULER || y > height) return;
        this.drawTrack(t, i, y, bottom, selectedRows.includes(i));
      });
      for (const y of tops) if (y >= RULER) this.line(0, y, width, y, "#2a3038");
      this.drawRegion(tops);
      this.drawRuler(width, height);
      this.line(LEFT, 0, LEFT, height, C.EDGE);
      this.drawCursor(height);
      this.updateScrollbar();
    }

    drawRuler(width, height) {
      const app = this.app, c = this.ctx;
      this.rect(0, 0, width, RULER, "#1c2332");
      this.text("SPUREN", 16, RULER / 2, C.SOFT, 9);
      this.text(String(app.tracks.length).padStart(2, "0"), 80, RULER / 2, C.SOFT, 9);
      const target = 90 / app.scale;
      const decade = Math.pow(10, Math.floor(Math.log10(target / RATE)));
      const spacing = [1, 2, 5, 10].map(s => s * decade * RATE).find(s => s >= target) || 10 * decade * RATE;
      c.save();
      c.beginPath();
      c.rect(LEFT, 0, width - LEFT, height);
      c.clip();
      const first = Math.ceil(app.viewStart / spacing), last = Math.floor((app.viewStart + this.span()) / spacing);
      for (let index = first; index <= last; index++) {
        const frame = Math.round(index * spacing), x = this.x(frame);
        this.line(x, RULER - 6, x, height, C.GRID);
        this.text(spacing < RATE ? stamp(frame) : clock(frame), x + 4, RULER / 2, C.SOFT, 8, "normal", "left", MONO);
        const gx = x + spacing * app.scale / 2;
        this.line(gx, RULER - 4, gx, RULER, C.SOFT);
      }
      c.restore();
    }

    drawTrack(t, i, y, bottom, selected) {
      const app = this.app, width = this.width();
      const recording = app.recordRow === i;
      let color = recording ? "#f37873" : t.instrument && M.BASSES.includes(t.instrument) ? "#b9a2ff" : COLORS[t.role];
      this.rect(0, y + 1, LEFT - 1, bottom - y - 2, recording ? "#482934" : selected ? "#27334a" : C.SUB);
      this.rect(0, y + 1, selected ? 4 : 2, bottom - y - 2, color);
      this.icon(t.instrument ? "keys" : ROLE_ICON[t.role], selected ? "light" : "muted", 22, y + 21);
      const name = t.name.length < 18 ? t.name : t.name.slice(0, 14) + "…";
      this.text(name, 40, y + 21, C.INK, 10, "bold");
      const kind = t.channels === 2 ? "Stereo" : "Mono";
      const caption = recording ? "●  Nimmt auf" : t.instrument ? `${t.instrument} · ${t.bpm} BPM` : `${t.role} · ${kind}`;
      this.text(caption, 13, y + 43, color, 9);
      if (t.channels === 2 && !t.instrument) this.text(`${t.gain >= 0 ? "+" : ""}${t.gain.toFixed(1)} dB`, 14, y + 104, C.SOFT, 9);
      const buttons = [[12, "Stumm", t.mute], [77, "Solo", t.solo]];
      for (const [x, label, on] of buttons) {
        this.rect(x, y + 58, 54, 19, on ? color : C.FIELD);
        this.ctx.strokeStyle = on ? color : "#3c4861";
        this.ctx.strokeRect(x + .5, y + 58.5, 53, 18);
        this.text(label, x + 27, y + 67.5, on ? C.BG : C.LIGHT, 8, "normal", "center");
      }
      const c = this.ctx;
      c.save();
      c.beginPath();
      c.rect(LEFT + 1, y, width - LEFT, bottom - y);
      c.clip();
      const waveTop = y + HEADER;
      this.rect(LEFT, y + 1, width, HEADER - 1, C.SUB);
      if (!t.instrument) {
        const band = (bottom - 1 - waveTop) / t.channels;
        for (let ch = 0; ch < t.channels; ch++) {
          const mid = waveTop + band * (ch + .5);
          this.line(LEFT + 1, mid, width, mid, C.GRID);
        }
      }
      if (t.instrument && !t.clips.length) this.drawNotes(t, y, bottom, color);
      else {
        let pitches = null;
        if (t.notes.length) pitches = [Math.min(...t.notes.map(n => n[2])), Math.max(...t.notes.map(n => n[2]))];
        const marked = app.selection();
        t.clips.forEach(clip => this.drawClip(clip, t, y, bottom - 1, selected,
          M.holds(marked, [i, clip.offset, M.clipEnd(clip)]), pitches));
      }
      if (recording && app.recordPreview) this.drawRecording(t, y, bottom);
      if (!t.clips.length && !t.instrument && !recording && width - LEFT > 325) {
        this.text("Zum Aufnehmen Startpunkt anklicken und R drücken", LEFT + 15, (y + bottom) / 2, C.SOFT, 10);
      }
      c.restore();
      if (t.channels === 2 && !t.instrument) {
        const band = (bottom - 1 - waveTop) / 2;
        this.text("L", LEFT - 8, waveTop + band * .5, C.SOFT, 9, "normal", "right");
        this.text("R", LEFT - 8, waveTop + band * 1.5, C.SOFT, 9, "normal", "right");
      }
    }

    /** An empty note track invites drawing. Filled ones show note clips like audio clips. */
    drawNotes(t, y, bottom, color) {
      if (t.mute) color = "#858d96";
      this.text("Noten einzeichnen  ›", LEFT + 12, y + 11, color, 9, "bold");
      this.text(this.app.placing ? "Klicke hier und drücke Strg+V" : "Klick öffnet die Piano-Roll", LEFT + 15, (y + HEADER + bottom) / 2, C.SOFT, 10);
    }

    drawClipNotes(t, clip, y, bottom, a, b, color, pitches) {
      const [low, high] = pitches;
      const centre = (y + HEADER + bottom) / 2;
      const scale = (bottom - y - HEADER - 16) / Math.max(12, high - low);
      const lo = clip.offset, hi = M.clipEnd(clip);
      this.ctx.fillStyle = color;
      for (const n of t.notes) {
        if (n[0] < lo || n[0] >= hi) continue;
        const na = Math.max(a, this.x(n[0])), nb = Math.min(b, this.x(n[1]));
        if (nb <= na) continue;
        const mid = centre + ((low + high) / 2 - n[2]) * scale;
        this.ctx.fillRect(na, mid - 2, Math.max(2, nb - na - 1), 4);
      }
    }

    drawClip(clip, t, y, bottom, selected, focused, pitches) {
      const app = this.app;
      const start = Math.max(clip.offset, app.viewStart);
      const end = Math.min(M.clipEnd(clip), app.viewStart + this.span() + 1);
      if (end <= start) return;
      const a = this.x(start), b = this.x(end);
      const bass = M.BASSES.includes(t.instrument);
      const color = t.mute ? "#858d96" : bass ? "#b9a2ff" : COLORS[t.role];
      const fill = t.mute ? "#30353b" : bass ? "#2a2546" : FILLS[t.role];
      this.rect(a, y + 1, Math.max(1, b - a - 1), bottom - y - 1, fill);
      this.rect(a, y + 1, Math.max(1, b - a - 1), HEADER - 1, focused ? (t.role === "Gesang" ? "#664139" : C.FIELD) : fill);
      this.line(a, y + 1, b - 1, y + 1, color);
      if (b - a > 24) this.line(a, y + 1, a, bottom, focused ? color : C.EDGE);
      if (b - a > 35) {
        const label = clip.name || t.name;
        this.text(label.slice(0, Math.max(1, Math.floor((b - a - 12) / 7))), a + 6, y + 11, C.LIGHT, 8, "bold");
      }
      if (t.instrument) {
        if (pitches) this.drawClipNotes(t, clip, y, bottom, a, b, color, pitches);
        if (clip.curve && b - a > 6) {
          // The volume curve as a line from silent at the bottom to full at the top.
          const height = root.SW.curve.shape(clip.curve), ctx = this.ctx, low = bottom - 3, high = y + HEADER + 3;
          const from = 100 * (start - clip.offset) / (clip.stop - clip.start), to = 100 * (end - clip.offset) / (clip.stop - clip.start);
          const steps = Math.max(2, Math.min(120, Math.floor((b - a) / 4)));
          ctx.strokeStyle = C.LIGHT; ctx.lineWidth = 2;
          ctx.beginPath();
          for (let k = 0; k <= steps; k++) ctx.lineTo(a + (b - 1 - a) * k / steps, low - (low - high) * height(from + (to - from) * k / steps) / 100);
          ctx.stroke();
          ctx.lineWidth = 1;
        }
        return;
      }
      const asset = app.assets.get(clip.asset);
      if (!asset) return;
      const waveTop = y + HEADER, band = (bottom - waveTop) / t.channels;
      const source = clip.start + start - clip.offset, length = end - start;
      const n = Math.max(1, Math.min(length, Math.ceil(b - a)));
      const per = length / n;
      const c = this.ctx;
      if (t.channels === 2) this.line(a, waveTop + band, b, waveTop + band, C.EDGE);
      // The waveform shows the volume curve, as you will hear it.
      const gain = clip.curve ? root.SW.curve.level(clip.curve) : null;
      const louder = at => (gain ? gain((at - clip.start) / (clip.stop - clip.start)) : 1);
      c.fillStyle = color;
      c.strokeStyle = color;
      for (let ch = 0; ch < t.channels; ch++) {
        const data = asset.channels[Math.min(ch, asset.channels.length - 1)];
        const peaks = asset.peaks[Math.min(ch, asset.peaks.length - 1)];
        const mid = waveTop + (ch + .5) * band, half = band / 2 - 1;
        if (per < 1.5) {
          // At sample zoom show the signed waveform.
          c.beginPath();
          for (let i = 0; i < length; i++) {
            const px = a + i * app.scale, v = Math.max(-1, Math.min(1, (data[source + i] || 0) * louder(source + i)));
            if (i) c.lineTo(px, mid - v * half); else c.moveTo(px, mid - v * half);
          }
          c.stroke();
          continue;
        }
        const heights = new Float32Array(n);
        for (let k = 0; k < n; k++) {
          const lo = Math.floor(source + k * per), hi = Math.max(lo + 1, Math.floor(source + (k + 1) * per));
          let max = 0;
          if (per >= 1024) {
            for (let p = Math.floor(lo / 512); p <= Math.floor((hi - 1) / 512); p++) if (peaks[p] > max) max = peaks[p];
          } else {
            for (let s = lo; s < hi; s++) { const v = data[s] < 0 ? -data[s] : data[s]; if (v > max) max = v; }
          }
          heights[k] = Math.min(1, Math.pow(max * louder((lo + hi) / 2), .54)) * half;
        }
        c.beginPath();
        const step = (b - a) / n;
        c.moveTo(a, mid - heights[0]);
        for (let k = 1; k < n; k++) c.lineTo(a + k * step, mid - heights[k]);
        for (let k = n - 1; k >= 0; k--) c.lineTo(a + k * step, mid + heights[k]);
        c.closePath();
        c.fill();
        this.line(a, mid, b, mid, color);
      }
    }

    drawRecording(t, y, bottom) {
      const preview = this.app.recordPreview;
      if (!preview.points.length) return;
      const a = Math.max(LEFT, this.x(preview.start));
      const endFrame = preview.points[preview.points.length - 1][0];
      const b = Math.min(this.width(), this.x(endFrame));
      if (b <= a) return;
      const top = y + HEADER, band = (bottom - 1 - top) / t.channels;
      this.rect(a, top, b - a, bottom - 1 - top, "#482e33");
      const c = this.ctx;
      c.fillStyle = "#ff9b91";
      const stride = Math.max(1, Math.ceil(preview.points.length / Math.max(1, b - a)));
      for (let ch = 0; ch < t.channels; ch++) {
        const mid = top + (ch + .5) * band, half = band / 2 - 1;
        for (let i = 0; i < preview.points.length; i += stride) {
          const [frame, levels] = preview.points[i];
          const x = this.x(frame);
          if (x < a - 2 || x > b) continue;
          const h = Math.min(1, Math.pow(levels[Math.min(ch, levels.length - 1)], .54)) * half;
          c.fillRect(x, mid - h, Math.max(1, stride * preview.block * this.app.scale), h * 2 || 1);
        }
      }
    }

    drawRegion(tops) {
      const app = this.app;
      if (app.region) {
        const [lo, hi] = app.region;
        const a = Math.max(LEFT, this.x(lo)), b = Math.min(this.width(), this.x(hi));
        if (b > a) {
          for (const [i, start, end] of app.selection()) {
            const y = Math.max(RULER, tops[i] + 1), bottom = tops[i + 1] - 1;
            const from = Math.max(LEFT, this.x(start)), to = Math.min(this.width(), this.x(end));
            if (bottom > y && to > from) this.rect(from, y, to - from, bottom - y, "rgba(120, 187, 255, 0.22)");
          }
          this.rect(a, 0, b - a, RULER, "rgba(98, 226, 194, 0.18)");
          this.line(a, RULER, a, this.height(), "rgba(120, 187, 255, 0.6)");
          this.line(b, RULER, b, this.height(), "rgba(120, 187, 255, 0.6)");
        }
      }
      if (this.target) {
        const tops = this.tops(), c = this.ctx, count = app.tracks.length;
        c.save();
        c.strokeStyle = C.ACCENT; c.lineWidth = 2; c.setLineDash([4, 3]);
        for (const [row, lo, hi] of this.target.parts) {
          // Rows behind the last track become new ones.
          const top = row <= count ? tops[row] : tops[count] + (row - count) * 96, bottom = row < count ? tops[row + 1] : top + 96;
          const a = Math.max(LEFT, this.x(lo)), b = Math.min(this.width(), this.x(hi));
          if (b > a) c.strokeRect(a, top + 1, b - a, bottom - top - 3);
        }
        c.restore();
      }
      if (this.snapLine != null && this.drag) {
        const x = this.x(this.snapLine);
        this.line(x, RULER, x, this.height(), C.ACCENT);
      }
    }

    drawCursor(height) {
      const app = this.app;
      if (app.engine.mode) {
        // The start point stays visible: Stop returns to it and Play starts there again.
        const start = this.x(app.startPoint()), c = this.ctx;
        if (start >= LEFT && start <= this.width()) {
          c.save();
          c.setLineDash([3, 4]);
          this.line(start, RULER, start, height, C.ACCENT);
          c.restore();
          c.fillStyle = C.ACCENT;
          c.beginPath(); c.moveTo(start - 6, RULER - 12); c.lineTo(start + 7, RULER - 12); c.lineTo(start + .5, RULER - 2); c.closePath(); c.fill();
        }
      }
      if (app.spot && app.menus.spot.node) {
        // With a selection or while playing the playhead is elsewhere. This line always shows the place.
        const at = this.x(app.spot[1]);
        if (at >= LEFT) for (const dx of [0, 1]) this.line(at + dx, RULER - 5, at + dx, height, C.ACCENT);
      }
      const frame = app.playhead();
      const x = this.x(frame);
      if (x < LEFT || x > this.width()) return;
      this.line(x, RULER, x, height, app.engine.mode ? "#f6f8fc" : C.ACCENT);
      const c = this.ctx;
      c.fillStyle = app.engine.mode ? "#f6f8fc" : C.ACCENT;
      c.beginPath();
      c.moveTo(x - 5, RULER - 9);
      c.lineTo(x + 6, RULER - 9);
      c.lineTo(x + .5, RULER - 2);
      c.closePath();
      c.fill();
    }

    updateScrollbar() {
      const extent = this.extent(), span = this.span();
      const show = extent > span * 1.01;
      this.scrollbar.hidden = !show;
      if (!show) return;
      const w = this.scrollbar.clientWidth;
      this.thumb.style.width = Math.max(30, span / extent * w) + "px";
      this.thumb.style.left = (this.app.viewStart / extent * w) + "px";
    }

    // ---------- Mouse ----------
    point(e) {
      const r = this.canvas.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }

    hit(x, y) {
      const app = this.app, row = this.rowAt(y);
      if (row === -2) return { kind: "ruler" };
      if (row === -1) return { kind: "empty" };
      const top = this.tops()[row];
      const t = app.tracks[row];
      if (x < LEFT) {
        for (const [bx, what] of [[12, "mute"], [77, "solo"]]) {
          if (x >= bx && x <= bx + 54 && y >= top + 58 && y <= top + 77) return { kind: what, row };
        }
        if (y < top + 32 && x > 32) return { kind: "name", row };
        return { kind: "header", row };
      }
      if (y < top + HEADER) {
        if (t.instrument && !t.clips.length && x < LEFT + 150) return { kind: "noteStrip", row };
        const frame = this.frame(x);
        const k = t.clips.findIndex(c => c.offset <= frame && frame < M.clipEnd(c));
        if (k >= 0) return { kind: "clipTitle", row, clip: k };
      }
      // Notes open with one click. Empty places next to them set the start point.
      // After copying, a click chooses the place to paste instead. Just pasted notes open.
      const frame = this.frame(x);
      const fresh = app.placing === "paste" && app.contains(row, frame);
      if ((!app.placing || fresh) && t.instrument && (!t.clips.length || t.clips.some(c => c.offset <= frame && frame < M.clipEnd(c)))) return { kind: "notes", row };
      return { kind: "lane", row };
    }

    down(e) {
      const app = this.app;
      if (!app.editable() || (e.button !== 0)) return;
      this.canvas.focus();
      const { x, y } = this.point(e);
      const hit = this.hit(x, y);
      this.canvas.setPointerCapture(e.pointerId);
      const frame = this.frame(x);
      app.named = app.spot = null;
      const before = app.selection(), ctrl = (e.ctrlKey || e.metaKey) && !e.shiftKey;
      // The selection under the pressed mouse. Pulled up or down, it moves to another track.
      const marked = !e.shiftKey && app.contains(hit.row, frame) ? before : null;
      const moving = part => ({ kind: "move", row: hit.row, part, x, y, view: app.viewStart });
      if (hit.kind === "mute" || hit.kind === "solo") {
        app.toggleFlag(hit.row, hit.kind);
        return;
      }
      if (hit.kind === "noteStrip") {
        app.select(hit.row);
        app.openRoll(hit.row, null, true);
        return;
      }
      if (hit.kind === "ruler") {
        const at = this.snapFrame(frame);
        app.setCursor(at);
        this.drag = { kind: "range", anchor: at, rows: app.selectedRows().length ? app.selectedRows() : app.tracks.map((_, i) => i), ruler: true, resume: app.engine.mode === "play" };
        return;
      }
      if (hit.kind === "empty") {
        app.selected = -1; app.rows = []; app.region = null;
        app.setCursor(this.snapFrame(frame));
        app.inspector();
        return;
      }
      if (ctrl) {
        // Ctrl adds a clip to the selection or takes it out, on release. A track name stands for
        // all its clips. Dragging a name copies, dragging anywhere else adds a range.
        const t = app.tracks[hit.row], head = x < LEFT;
        const clips = head ? t.clips : t.clips.filter(c => c.offset <= frame && frame < M.clipEnd(c));
        this.drag = head || hit.kind === "clipTitle" ? moving(null) :
          { kind: "range", anchor: this.snapAt(frame, hit.row), startRow: hit.row, x, y };
        this.drag.pick = { before, parts: clips.map(c => [hit.row, c.offset, M.clipEnd(c)]) };
        const rows = app.selectedRows();
        app.selected = hit.row; app.rows = rows;
        app.inspector();
        return;
      }
      if (hit.kind === "header" || hit.kind === "name") {
        const t = app.tracks[hit.row], end = M.trackEnd(t);
        app.selected = hit.row;
        app.choose(end ? [[hit.row, M.trackStart(t), end]] : []);
        app.named = hit.row;
        if (app.region) this.drag = moving(null);
        if (app.placing) app.info(`„${t.name}“ gewählt · Strg+V fügt an der ursprünglichen Zeit ein.`);
        app.inspector();
        this.draw();
        return;
      }
      if (hit.kind === "clipTitle") {
        const clip = app.tracks[hit.row].clips[hit.clip], part = [hit.row, clip.offset, M.clipEnd(clip)];
        // What is marked can be dragged together. A plain click marks only this clip.
        const several = marked && String(marked) !== String(part);
        app.selected = hit.row;
        if (!several) app.choose([part]);
        this.drag = moving(several ? part : null);
        app.inspector();
        this.draw();
        app.info(app.placing ? "Clip markiert · Strg+V ersetzt ihn · Klicke daneben, um dort einzufügen." :
          "Clip markiert · Ziehen verschiebt ihn, auch auf eine andere Spur · Strg+Klick markiert weitere.");
        return;
      }
      if (hit.kind === "notes" && !e.shiftKey) {
        // A plain click opens the notes on release. Dragging marks a range as on any track.
        this.drag = { kind: "range", anchor: this.snapAt(frame, hit.row), startRow: hit.row, x, y, marked, tap: { x, y, row: hit.row, frame } };
        return;
      }
      // Lane: set the playhead, shift extends, dragging marks a range.
      if (e.shiftKey && app.region && app.selectedRows().includes(hit.row)) {
        const [lo, hi] = app.region;
        const near = Math.abs(frame - lo) < Math.abs(frame - hi) ? "lo" : "hi";
        const at = this.snapAt(frame, hit.row);
        app.region = near === "lo" ? [Math.min(at, hi), hi] : [lo, Math.max(lo, at)];
        this.draw();
        return;
      }
      const at = this.snapAt(frame, hit.row);
      app.selected = hit.row; app.rows = [hit.row]; app.region = null;
      app.setCursor(at);
      this.drag = { kind: "range", anchor: at, startRow: hit.row, x, y, marked };
      if (app.placing && app.tracks[hit.row].instrument) app.info("Zielstelle gewählt · Strg+V fügt hier ein · Doppelklick öffnet die Noten.");
      app.inspector();
    }

    move(e) {
      const app = this.app;
      const { x, y } = this.point(e);
      if (!this.drag) {
        const hit = this.hit(x, y);
        this.canvas.style.cursor = hit.kind === "clipTitle" || hit.kind === "header" || hit.kind === "name" ? "grab" :
          ["noteStrip", "notes", "mute", "solo", "ruler"].includes(hit.kind) ? "pointer" : hit.kind === "lane" ? "text" : "";
        return;
      }
      let d = this.drag;
      const far = Math.max(Math.abs(x - d.x), Math.abs(y - d.y)) >= 4;
      if ((d.pick || d.marked) && !far) return;
      if (d.pick && d.kind === "move") {
        if (!d.pick.parts.every(part => M.holds(d.pick.before, part))) app.choose(d.pick.parts);
        d.pick = null;
      } else if (d.marked) {
        if (Math.abs(y - d.y) > Math.abs(x - d.x)) {
          this.drag = { kind: "move", row: d.startRow, x: d.x, y: d.y, view: app.viewStart };
          app.selected = d.startRow;
          app.choose(d.marked);
        }
        d.marked = null;
        d = this.drag;
      }
      if (d.tap) {
        if (Math.max(Math.abs(x - d.tap.x), Math.abs(y - d.tap.y)) < 4) return;
        d.tap = null;
        app.selected = d.startRow;
        app.inspector();
      }
      if (d.kind === "move") { this.dragClips(d, e, x, y); return; }
      if (d.kind === "range") {
        const at = this.snapAt(this.frame(Math.max(LEFT, x)), d.ruler ? -1 : d.startRow);
        if (Math.abs(at - d.anchor) * app.scale < 3 && !d.started) return;
        d.started = true;
        if (!d.ruler) {
          const row = this.rowAt(y);
          const last = row === -1 ? app.tracks.length - 1 : row === -2 ? 0 : row;
          const lo = Math.min(d.startRow, last), hi = Math.max(d.startRow, last);
          app.rows = [];
          for (let i = lo; i <= hi; i++) app.rows.push(i);
        } else {
          app.rows = d.rows;
          if (app.selected < 0 && d.rows.length) app.selected = d.rows[0];
        }
        app.region = [Math.min(d.anchor, at), Math.max(d.anchor, at)];
        app.cursor = Math.min(d.anchor, at);
        app.picked = null;
        if (d.pick) app.choose(M.add(d.pick.before, app.selection()));
        app.updateRangeLabel();
        this.edgeScroll(e, x);
        this.draw();
      }
    }

    /** Drag what is marked anywhere, or copy it with Ctrl. A frame shows where it lands. */
    dragClips(d, e, x, y) {
      const app = this.app, count = app.tracks.length;
      if (!d.moved && Math.abs(x - d.x) < 3 && Math.abs(y - d.y) < 6) return;
      d.moved = true;
      const parts = app.selection(), rows = app.selectedRows(), [lo, hi] = app.region;
      if (!d.edges) d.edges = M.edges(M.clear(app.tracks, parts));
      const over = this.rowAt(y), row = over === -1 ? count : over === -2 ? 0 : over;
      const down = Math.max(-rows[0], row - d.row), copy = e.ctrlKey || e.metaKey;
      const delta = (x - d.x) / app.scale + app.viewStart - d.view, notes = rows.map(i => app.tracks[i]).find(t => t.instrument);
      let at = Math.max(0, Math.round(lo + delta));
      if (app.snap) {
        if (down && Math.abs(delta) * app.scale <= SNAP) at = lo;  // straight up or down keeps the time
        else if (notes) at = lo + app.onBeat(delta, lo, notes.bpm);
        else {
          let best = SNAP / app.scale, near = at;
          for (const edge of d.edges) for (const start of [edge, edge - hi + lo]) {
            if (start >= 0 && Math.abs(start - at) <= best) { best = Math.abs(start - at); near = start; }
          }
          at = near;
        }
      }
      this.canvas.style.cursor = copy ? "copy" : "grabbing";
      try {
        this.target = M.move(app.tracks, parts, at, down, copy);
        if (at === lo && !down) this.target.tracks = null;
        const to = d.row + down, name = !down ? "" : to >= count ? "Neue Spur · " : `„${app.tracks[to].name}“ · `;
        app.info(`${copy ? "Kopie" : "Verschieben"} · ${name}Beginn ${stamp(M.hull(this.target.parts)[0])}${copy ? "" : " · Strg halten kopiert"}`);
        this.target.copy = copy;
      } catch (error) {
        this.target = null;
        app.info(error.message);
      }
      this.edgeScroll(e, x);
      this.draw();
    }

    /** At the edge the view moves along steadily, also while the mouse rests there. */
    edgeScroll(e, x) {
      const app = this.app, d = this.drag;
      const right = x > this.width() - 20 && !(x <= d.x), left = x < LEFT + 10 && !(d.x < LEFT) && !(x >= d.x) && app.viewStart > 0;
      if (!right && !left) { clearTimeout(this.edgeTimer); this.edgeTimer = 0; return; }
      this.edge = e;
      if (this.edgeTimer) return;
      this.edgeTimer = setTimeout(() => {
        this.edgeTimer = 0;
        if (this.drag !== d) return;
        app.viewStart = Math.max(0, app.viewStart + (right ? 16 : -16) / app.scale);
        this.move(this.edge);
      }, 40);
    }

    /** The mouse is done, whether something has moved or not. */
    letGo() {
      this.drag = this.target = this.snapLine = null;
      clearTimeout(this.edgeTimer);
      this.edgeTimer = 0;
      this.canvas.style.cursor = "";
    }

    up(e) {
      const cancelled = e && e.type === "pointercancel";
      const d = this.drag, target = this.target;
      this.letGo();
      if (!d) return;
      const app = this.app;
      if (d.pick && !d.started) {
        const { x, y } = this.point(e);
        if (!cancelled && d.pick.parts.length && Math.max(Math.abs(x - d.x), Math.abs(y - d.y)) < 4) {
          const { before, parts } = d.pick;
          app.choose(parts.every(part => M.holds(before, part)) ? parts.reduce(M.remove, before) : M.add(before, parts));
          const count = app.selection().length;
          app.info(count ? `${count} ${count === 1 ? "Teil" : "Teile"} markiert · Am Namen ziehen verschiebt alles zusammen · Strg+C kopiert, Entf löscht.` :
            "Nichts mehr markiert.");
        }
        this.draw();
        return;
      }
      if (d.kind === "move") {
        if (target && target.tracks && !cancelled && String(target.parts) !== String(app.selection())) {
          app.placing = app.named = null;
          const place = app.location(target.parts);
          app.change(target.tracks, place.rows[0], Object.assign(place,
            { status: `${target.copy ? "Kopiert" : "Verschoben"} · Strg+Z macht den Schritt rückgängig.` }));
        } else if (d.part && !d.moved) {
          app.choose([d.part]);
          app.inspector();
        }
        this.draw();
        return;
      }
      if (d.tap) {
        // The start point moves along only while nothing plays.
        if (!cancelled) {
          if (app.engine.mode !== "play") app.setCursor(d.tap.frame);
          app.region = app.engine.mode === "play" ? app.playRegion || null : null;
          app.openRoll(d.tap.row, d.tap.frame, true);
        }
        return;
      }
      if (d.resume && app.engine.mode === "play") app.playFromStart();
      else if (!d.started && app.engine.mode === "play") {
        app.info("Startpunkt gesetzt · Die Wiedergabe läuft weiter · Ein Klick oben in die Zeitleiste springt direkt dorthin.");
      }
      if (app.region && app.region[1] > app.region[0]) app.info("Bereich markiert · Strg+C kopiert, Entf löscht, L wiederholt ihn.");
      app.updateRangeLabel();
      this.draw();
    }

    double(e) {
      const app = this.app;
      // Two quick clicks with Ctrl are two clicks.
      if (!app.editable() || e.ctrlKey || e.metaKey) return;
      const { x, y } = this.point(e);
      const hit = this.hit(x, y);
      if (hit.kind === "name") { app.rename(hit.row); return; }
      const frame = this.frame(x);
      if (hit.kind === "clipTitle" && app.tracks[hit.row].instrument) { app.openRoll(hit.row, frame); return; }
      if (hit.kind !== "lane" && hit.kind !== "notes") return;
      const t = app.tracks[hit.row];
      if (t.instrument) { app.openRoll(hit.row, frame); return; }
      const k = t.clips.findIndex(c => c.offset <= frame && frame < M.clipEnd(c));
      if (k >= 0) {
        const clip = t.clips[k];
        app.selected = hit.row;
        app.choose([[hit.row, clip.offset, M.clipEnd(clip)]]);
        this.draw();
      }
    }

    context(e) {
      e.preventDefault();
      const app = this.app;
      if (!app.editable()) return;
      const { x, y } = this.point(e);
      const hit = this.hit(x, y);
      const frame = this.frame(x);
      if (hit.kind === "empty" || hit.kind === "ruler") {
        app.menus.track.popup(e.clientX, e.clientY);
        return;
      }
      if (x < LEFT) {
        app.selected = hit.row; app.rows = [hit.row]; app.region = null;
        app.inspector();
        this.draw();
        app.menus.lane.popup(e.clientX, e.clientY);
        return;
      }
      const at = this.snapAt(frame, hit.row), clip = app.clipUnder(hit.row, frame);
      const only = clip && String(app.selection()) === String([[hit.row, clip.offset, M.clipEnd(clip)]]);
      if (!app.contains(hit.row, frame) || only) {
        // The playhead goes to the place, so that one sees where a cut will be.
        app.selected = hit.row; app.rows = [hit.row]; app.picked = app.named = null;
        app.setCursor(at);
        app.inspector();
        this.draw();
      }
      app.spot = [hit.row, at, frame];
      app.menus.spot.popup(e.clientX, e.clientY);
      this.draw();
    }

    wheel(e) {
      const app = this.app;
      if (!app.tracks.length) return;
      e.preventDefault();
      const { x } = this.point(e);
      if (e.ctrlKey || e.metaKey) {
        app.zoom(e.deltaY < 0 ? 1.25 : 1 / 1.25, x > LEFT ? x : null);
      } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        const delta = (e.shiftKey ? e.deltaY : e.deltaX) || e.deltaY;
        app.viewStart = Math.max(0, Math.min(this.extent() - this.span(), app.viewStart + delta / app.scale));
        this.draw();
      } else {
        this.scrollY += e.deltaY;
        this.clampScroll();
        this.draw();
      }
    }
  }

  root.SW.Board = Board;
  root.SW.boardConst = { LEFT, RULER, HEADER, COLORS, ROLE_ICON, C, clock, stamp };
})(window);
