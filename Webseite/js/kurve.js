"use strict";
// Lautstärkekurven. Eine Kurve läuft einmal über einen Block oder eine einzelne Note, vom Anfang bis zum Ende.
// Punkte [Zeit, Lautstärke] von 0 bis 100, gerechnet wie in Studioquelle/kurve.py.
// Eine leere Liste ist die gerade Linie bei voller Lautstärke.
(function (root) {
  const MAX_POINTS = 12;
  const STRAIGHT = [[0, 100], [100, 100]];
  const PRESETS = {
    "Gerade": [],
    "Lauter": [[0, 0], [100, 100]],
    "Leiser": [[0, 100], [100, 0]],
    "Bogen": [[0, 0], [50, 100], [100, 0]],
    "Welle": [[0, 100], [25, 30], [50, 100], [75, 30], [100, 100]],
    "Pumpen": [[0, 10], [40, 100], [100, 100]],
  };

  /** The curve as a fresh list. Throws for anything that is not a curve. */
  function checked(points) {
    const whole = v => Number.isInteger(v) && v >= 0 && v <= 100;
    if (!Array.isArray(points)) throw new Error("Ungültige Lautstärkekurve.");
    if (!points.length) return [];
    if (points.length < 2 || points.length > MAX_POINTS || points.some(p => !Array.isArray(p) || p.length !== 2 || !p.every(whole)) ||
        points[0][0] !== 0 || points[points.length - 1][0] !== 100 || points.some((p, i) => i && points[i - 1][0] >= p[0])) {
      throw new Error("Ungültige Lautstärkekurve.");
    }
    return points.every(p => p[1] === 100) ? [] : points.map(p => p.slice());
  }

  /** Smooth height from 0 to 100 through all points, without overshooting them. */
  function shape(curve) {
    const p = curve && curve.length ? curve : STRAIGHT, n = p.length;
    const width = [], slope = [];
    for (let k = 0; k + 1 < n; k++) { width.push(p[k + 1][0] - p[k][0]); slope.push((p[k + 1][1] - p[k][1]) / width[k]); }
    const tangent = new Array(n).fill(0);
    tangent[0] = slope[0]; tangent[n - 1] = slope[n - 2];
    for (let k = 1; k + 1 < n; k++) {
      if (slope[k - 1] * slope[k] > 0) {
        const a = 2 * width[k] + width[k - 1], b = width[k] + 2 * width[k - 1];
        tangent[k] = (a + b) / (a / slope[k - 1] + b / slope[k]);
      }
    }
    return at => {
      at = Math.min(100, Math.max(0, at));
      let k = 0;
      while (k < n - 2 && at >= p[k + 1][0]) k++;
      const h = width[k], t = (at - p[k][0]) / h, u = 1 - t;
      return (1 + 2 * t) * u * u * p[k][1] + t * u * u * h * tangent[k] + t * t * (3 - 2 * t) * p[k + 1][1] + t * t * (t - 1) * h * tangent[k + 1];
    };
  }

  /** Gain at a position from 0 to 1. Squared, so an even line sounds evenly louder. */
  function level(curve) {
    const height = shape(curve);
    return at => Math.pow(Math.min(1, Math.max(0, height(100 * at) / 100)), 2);
  }

  /** 257 gain steps over the note or clip, or over a part of it. */
  function gains(curve, first = 0, last = 1) {
    const gain = level(curve), out = new Float32Array(257);
    for (let i = 0; i < 257; i++) out[i] = gain(first + (last - first) * i / 256);
    return out;
  }

  /** The part of a curve between two positions from 0 to 1, for a cut note or clip. */
  function section(curve, first, last) {
    if (!curve || !curve.length || (first <= 0 && last >= 1)) return curve || [];
    const height = shape(curve), inside = new Map();
    for (const [x, y] of curve) {
      const place = Math.round((x / 100 - first) / (last - first) * 100);
      if (place > 0 && place < 100) inside.set(place, y);
    }
    return checked([[0, Math.round(height(100 * first))], ...Array.from(inside).sort((a, b) => a[0] - b[0]), [100, Math.round(height(100 * last))]]);
  }

  const PAD = 9;

  /** The drawing field with its presets. Hands every finished change to action(curve). */
  class Editor {
    constructor(action, empty = "Keine Noten") {
      const U = root.SW.ui;
      this.action = action; this.empty = empty;
      this.points = STRAIGHT; this.mixed = false; this.active = true; this.held = -1;
      this.node = U.el("div", "curve");
      this.canvas = U.el("canvas");
      this.canvas.setAttribute("aria-label", "Lautstärkekurve");
      const presets = U.el("div", "curve-presets");
      this.buttons = Object.entries(PRESETS).map(([name, curve]) => {
        const b = U.button(name, () => this.action(curve.map(p => p.slice())), "field small");
        presets.appendChild(b);
        return b;
      });
      this.node.append(this.canvas, presets);
      const c = this.canvas;
      c.addEventListener("pointerdown", e => { if (e.button === 0) this.press(e); });
      c.addEventListener("pointermove", e => this.move(e));
      c.addEventListener("pointerup", () => this.release());
      c.addEventListener("pointercancel", () => this.release());
      c.addEventListener("contextmenu", e => { e.preventDefault(); this.remove(e); });
      new ResizeObserver(() => this.draw()).observe(c);
    }

    /** mixed: the notes or clips have different curves. The first change gives all the same one. */
    show(curve, mixed = false, active = true) {
      if (this.held >= 0) return;
      this.points = curve && curve.length ? curve : STRAIGHT;
      this.mixed = mixed; this.active = active;
      for (const b of this.buttons) b.disabled = !active;
      this.draw();
    }

    place(p) {
      const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
      return [PAD + (w - 2 * PAD) * p[0] / 100, h - PAD - (h - 2 * PAD) * p[1] / 100];
    }

    value(e) {
      const r = this.canvas.getBoundingClientRect(), fit = v => Math.min(100, Math.max(0, Math.round(100 * v)));
      return [fit((e.clientX - r.left - PAD) / (r.width - 2 * PAD)), fit((r.height - PAD - (e.clientY - r.top)) / (r.height - 2 * PAD))];
    }

    near(e) {
      const r = this.canvas.getBoundingClientRect();
      let best = -1, distance = 12;
      this.points.forEach((p, i) => {
        const [x, y] = this.place(p), d = Math.hypot(x - e.clientX + r.left, y - e.clientY + r.top);
        if (d <= distance) { best = i; distance = d; }
      });
      return best;
    }

    draw() {
      const w = this.canvas.clientWidth, h = this.canvas.clientHeight, ratio = root.devicePixelRatio || 1;
      if (w < 30 || !h) return;
      this.canvas.width = Math.round(w * ratio); this.canvas.height = Math.round(h * ratio);
      const c = this.canvas.getContext("2d");
      c.setTransform(ratio, 0, 0, ratio, 0, 0);
      c.fillStyle = "#232b3e";
      for (let k = 0; k < 5; k++) {
        c.fillRect(Math.round(PAD + (w - 2 * PAD) * k / 4), PAD, 1, h - 2 * PAD);
        c.fillRect(PAD, Math.round(PAD + (h - 2 * PAD) * k / 4), w - 2 * PAD, 1);
      }
      if (!this.active || (this.mixed && this.held < 0)) {
        c.strokeStyle = "#a4b1ca"; c.lineWidth = 2; c.setLineDash([4, 4]);
        c.beginPath(); c.moveTo(PAD, PAD); c.lineTo(w - PAD, PAD); c.stroke();
        c.fillStyle = "#a4b1ca"; c.font = '12px "Segoe UI", system-ui, sans-serif'; c.textAlign = "center"; c.textBaseline = "middle";
        c.fillText(this.active ? "Verschiedene Kurven" : this.empty, w / 2, h / 2);
        return;
      }
      const height = shape(this.points);
      const trace = () => { for (let x = 0; x <= 100; x++) c.lineTo(...this.place([x, height(x)])); };
      c.fillStyle = "#1f4d45";
      c.beginPath(); c.moveTo(PAD, h - PAD); trace(); c.lineTo(w - PAD, h - PAD); c.fill();
      c.strokeStyle = "#62e2c2"; c.lineWidth = 2;
      c.beginPath(); trace(); c.stroke();
      c.fillStyle = "#f0f4fc";
      for (const p of this.points) { c.beginPath(); c.arc(...this.place(p), 5, 0, 7); c.fill(); }
    }

    press(e) {
      if (!this.active) return;
      if (this.mixed) this.points = STRAIGHT;
      this.held = this.near(e);
      if (this.held < 0 && this.points.length < MAX_POINTS) {
        const p = this.value(e);
        if (p[0] > 0 && p[0] < 100 && !this.points.some(q => q[0] === p[0])) {
          this.points = this.points.concat([p]).sort((a, b) => a[0] - b[0]);
          this.held = this.points.indexOf(p);
        }
      }
      if (this.held >= 0) this.canvas.setPointerCapture(e.pointerId);
      this.draw();
    }

    move(e) {
      const i = this.held;
      if (i < 0) return;
      let [x, y] = this.value(e);
      const p = this.points;
      // The ends stay at the edges, the others between their neighbours.
      x = i === 0 || i === p.length - 1 ? p[i][0] : Math.max(p[i - 1][0] + 1, Math.min(p[i + 1][0] - 1, x));
      this.points = p.map((q, k) => (k === i ? [x, y] : q));
      this.draw();
    }

    release() {
      if (this.held < 0) return;
      this.held = -1;
      this.action(checked(this.points));
    }

    remove(e) {
      const i = this.active && !this.mixed && this.held < 0 ? this.near(e) : -1;
      if (i > 0 && i < this.points.length - 1) this.action(checked(this.points.filter((_, k) => k !== i)));
    }
  }

  root.SW = root.SW || {};
  root.SW.curve = { MAX_POINTS, STRAIGHT, PRESETS, checked, shape, level, gains, section, Editor };
  if (typeof module !== "undefined" && module.exports) module.exports = root.SW.curve;
})(typeof window !== "undefined" ? window : globalThis);
