"use strict";
// Klänge für Notenspuren. Die Synthesizer folgen Studioquelle/synth.py, die Aufnahmeklänge
// der Desktop-App (E-Piano, Gitarre und in älteren Projekten Wurli, E-Bass, Pick-Bass) werden hier nachgebildet.
// Das Klavier spielt Aufnahmen aus klavier.js.
(function (root) {
  const M = root.SW.model;
  const RATE = M.RATE;
  const shapes = new WeakMap();
  const noises = new WeakMap();
  const rooms = new WeakMap();
  const renders = new Map();
  const sampleBuffers = new Map();
  let lookup = () => null;
  const folder = document.currentScript ? document.currentScript.src.replace(/[^/]*$/, "") : "js/";
  let piano = null, loading = null;

  const hzOf = pitch => 440 * Math.pow(2, (pitch - 69) / 12);
  const opened = (bright, vel) => Math.pow(2, (bright - 55) / 20 + (vel - 96) / 42);
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  // Drums decay by themselves, however long the tile is. Seconds at the default decay.
  const DRUMS = { "Kick": .42, "Clap": .45, "Hi-Hat": .12, "Hi-Hat offen": .5, "Crash": 2.6 };
  // A tile that ends earlier damps them. Seconds of the damping at the default decay.
  const DAMPED = { "Kick": .2, "Clap": .16, "Hi-Hat": .06, "Hi-Hat offen": .16, "Crash": .5 };
  const drumBuffers = new Map();

  /** Release in seconds for each sound, scaled by "Ausklang" (0 to 100, default 40). */
  function release(sound, timbre) {
    // Same curve as Studioquelle/instrumente.synthesize for an imported sound.
    if (sound === M.CUSTOM) return .045 + 1.35 * Math.pow(timbre[1] / 100, 2);
    if (DAMPED[sound]) return DAMPED[sound] * Math.pow(2, (timbre[1] - 40) / 40);
    const base = { "808 Slide": .1, "Bläser": .16, "Riser": .05, "Bass": .06, "808": .12, "E-Bass": .08, "Pick-Bass": .07, "Klavier": .3, "E-Piano": .15, "Wurli": .25,
      "Gitarre": .3, "E-Gitarre": .22, "Zerrgitarre": .13, "Pluck": .25, "Fläche": .42 }[sound] || .2;
    return base * Math.pow(2, (timbre[1] - 40) / 22);
  }

  function shaper(ctx, drive) {
    let cache = shapes.get(ctx);
    if (!cache) { cache = new Map(); shapes.set(ctx, cache); }
    const key = Math.round(drive * 100);
    if (!cache.has(key)) {
      const curve = new Float32Array(1025);
      const d = Math.max(.05, key / 100);
      for (let i = 0; i < curve.length; i++) {
        const x = (i / 512 - 1) * 2;
        curve[i] = Math.tanh(d * x) / Math.tanh(d * 2);
      }
      cache.set(key, curve);
    }
    const node = ctx.createWaveShaper();
    node.curve = cache.get(key);
    node.oversample = "2x";
    return node;
  }

  function noise(ctx) {
    if (!noises.has(ctx)) {
      const buffer = ctx.createBuffer(1, RATE / 2, RATE);
      const data = buffer.getChannelData(0);
      let seed = 12345;
      for (let i = 0; i < data.length; i++) {
        seed = (seed * 1103515245 + 12345) & 0x7fffffff;
        data[i] = seed / 0x3fffffff - 1;
      }
      noises.set(ctx, buffer);
    }
    return noises.get(ctx);
  }

  /** A short filtered noise burst. It gives the attack definition on small speakers. */
  function tick(ctx, out, when, low, high, decay, level) {
    const src = ctx.createBufferSource();
    src.buffer = noise(ctx);
    const band = ctx.createBiquadFilter();
    band.type = "bandpass";
    band.frequency.value = Math.sqrt(low * high);
    band.Q.value = Math.sqrt(low * high) / (high - low);
    const g = ctx.createGain();
    g.gain.setValueAtTime(level, when);
    g.gain.setTargetAtTime(0, when, decay);
    src.connect(band).connect(g).connect(out);
    src.start(when);
    src.stop(when + decay * 10);
  }

  function hollowWave(ctx) {
    const n = 64, real = new Float32Array(n), imag = new Float32Array(n);
    for (let k = 1; k < n; k++) imag[k] = (k % 2 ? 1 : .62) / k;
    return ctx.createPeriodicWave(real, imag);
  }

  /** Gain envelope: attack, exponential decay towards sustain, release at the note end. */
  function envelope(param, when, end, peak, attack, decay, sustain, rel) {
    param.setValueAtTime(0, when);
    param.linearRampToValueAtTime(peak, when + attack);
    param.setTargetAtTime(peak * sustain, when + attack, decay);
    const held = end - when - attack;
    const level = held > 0 ? peak * sustain + (peak - peak * sustain) * Math.exp(-held / decay) : peak;
    param.setValueAtTime(level, Math.max(end, when + attack));
    param.setTargetAtTime(0, Math.max(end, when + attack), rel / 4);
    return Math.max(end, when + attack) + rel * 1.6 + .02;
  }

  function osc(ctx, type, hz, cents) {
    const o = ctx.createOscillator();
    if (typeof type === "string") o.type = type; else o.setPeriodicWave(type);
    o.frequency.value = hz;
    o.detune.value = cents || 0;
    return o;
  }

  function pan(ctx, value) {
    if (ctx.createStereoPanner) {
      const p = ctx.createStereoPanner();
      p.pan.value = value;
      return p;
    }
    return ctx.createGain();
  }

  function pluck(ctx, out, hz, when, end, vel, timbre, rel) {
    const tone = opened(timbre[0], vel), key = Math.pow(hz / 261.6, .45);
    const f = ctx.createBiquadFilter();
    f.type = "lowpass"; f.Q.value = 1.6;
    const top = clamp(key * tone * (950 + 9500 + 1900), hz * 1.1, 18000);
    f.frequency.setValueAtTime(top, when);
    f.frequency.setTargetAtTime(clamp(key * tone * 2850, hz * 1.1, 18000), when, .085);
    f.frequency.setTargetAtTime(clamp(key * tone * 950, hz * 1.1, 18000), when + .2, .36);
    const vca = ctx.createGain();
    const stop = envelope(vca.gain, when, end, .17 * Math.pow(261.6 / hz, .12), .0008, .62 * Math.pow(261.6 / hz, .2) * .55, 0, rel);
    f.connect(vca).connect(out);
    for (const [cents, p, g] of [[0, 0, 1], [-7, -.85, .8], [7.6, .85, .8], [-12.5, 1, .5], [12.1, -1, .5]]) {
      const o = osc(ctx, "sawtooth", hz, cents), level = ctx.createGain();
      level.gain.value = g;
      o.connect(level).connect(pan(ctx, p)).connect(f);
      o.start(when); o.stop(stop);
    }
    const root = osc(ctx, "sine", hz), rg = ctx.createGain();
    envelope(rg.gain, when, end, .09, .0008, .34, 0, rel);
    root.connect(rg).connect(out);
    root.start(when); root.stop(stop);
    tick(ctx, out, when, 1800, 9000, .0022, .12 * Math.min(1.6, tone));
  }

  function pad(ctx, out, hz, when, end, vel, timbre, rel) {
    const tone = opened(timbre[0], vel), key = Math.sqrt(hz / 261.6);
    const f = ctx.createBiquadFilter();
    f.type = "lowpass"; f.Q.value = .75;
    const base = clamp(key * tone * 3000, hz * 1.1, 18000);
    f.frequency.setValueAtTime(clamp(key * tone * 1500, hz * 1.1, 18000), when);
    f.frequency.setTargetAtTime(base, when, .5);
    const lfo = osc(ctx, "sine", .19), depth = ctx.createGain();
    depth.gain.value = base * .13;
    lfo.connect(depth).connect(f.frequency);
    const vca = ctx.createGain();
    const stop = envelope(vca.gain, when, end, .13, .13, 1, 1, rel);
    f.connect(vca).connect(out);
    lfo.start(when); lfo.stop(stop);
    for (const [cents, p, g] of [[0, 0, .9], [-4.5, -.6, .65], [4.9, .6, .65], [-9.4, .9, .6], [9.1, -.9, .6], [-14.2, -1, .4], [14.6, 1, .4]]) {
      const o = osc(ctx, "sawtooth", hz, cents), level = ctx.createGain();
      level.gain.value = g;
      o.connect(level).connect(pan(ctx, p)).connect(f);
      o.start(when + (cents + 15) * .0004); o.stop(stop);
    }
    const s = osc(ctx, "sine", hz), sg = ctx.createGain();
    sg.gain.value = .22;
    s.connect(sg).connect(vca);
    s.start(when); s.stop(stop);
  }

  function bass(ctx, out, hz, when, end, vel, timbre, rel) {
    const tone = opened(timbre[0], vel);
    const f = ctx.createBiquadFilter();
    f.type = "lowpass"; f.Q.value = 1.35;
    const cutoff = clamp(tone * (430 + 5 * hz), hz * 1.2, 16000);
    f.frequency.setValueAtTime(clamp(cutoff * 4.2, hz * 1.2, 16000), when);
    f.frequency.setTargetAtTime(cutoff, when, .095);
    const mix = ctx.createGain();
    mix.gain.value = .5;
    const drive = shaper(ctx, 1.15);
    const vca = ctx.createGain();
    const stop = envelope(vca.gain, when, end, .3 * Math.pow(vel / 96, .7), .006, .12, .8, rel);
    const o = osc(ctx, hollowWave(ctx), hz), og = ctx.createGain();
    og.gain.value = .62 * 1.2;
    o.connect(og).connect(f).connect(mix);
    const s = osc(ctx, "sine", hz), sg = ctx.createGain();
    sg.gain.value = .6;
    s.connect(sg).connect(mix);
    mix.connect(drive).connect(vca).connect(out);
    o.start(when); s.start(when); o.stop(stop); s.stop(stop);
  }

  function sub808(ctx, out, hz, when, end, vel, timbre, rel) {
    const o = osc(ctx, "sine", hz);
    o.frequency.setValueAtTime(hz + Math.min(95, hz * 1.8), when);
    o.frequency.setTargetAtTime(hz, when, .021);
    const level = ctx.createGain();
    envelope(level.gain, when, end, 1, .0015, .72, 0, rel);
    const drive = (.9 + .048 * timbre[0]) * Math.pow(vel / 96, .8) * Math.min(1, Math.sqrt(330 / hz));
    const vca = ctx.createGain();
    vca.gain.value = .3;
    const pre = ctx.createGain();
    pre.gain.value = .5;
    o.connect(level).connect(pre).connect(shaper(ctx, drive)).connect(vca).connect(out);
    o.start(when); o.stop(Math.min(end, when + 4) + rel * 1.6 + .05);
    tick(ctx, out, when, 500, 4200, .0035, .07 * Math.sqrt(opened(timbre[0], vel)));
  }

  /** One attack. In the middle of the tile the same tone glides up an octave. */
  function slide808(ctx, out, hz, when, end, vel, timbre, rel) {
    const hold = end - when, from = when + .42 * hold;
    const o = osc(ctx, "sine", hz);
    o.frequency.setValueAtTime(hz + Math.min(95, hz * 1.8), when);
    o.frequency.setTargetAtTime(hz, when, .021);
    o.frequency.setValueAtTime(hz, from);
    o.frequency.exponentialRampToValueAtTime(2 * hz, from + Math.min(.22, .36 * hold));
    const level = ctx.createGain();
    const stop = envelope(level.gain, when, end, .235 * vel / 96, .0015, 1.3, 0, rel);
    const drive = (1.2 + .048 * timbre[0]) * Math.pow(vel / 96, .8) * Math.min(1, Math.sqrt(330 / hz));
    const pre = ctx.createGain();
    pre.gain.value = .5;
    o.connect(pre).connect(shaper(ctx, drive)).connect(level).connect(out);
    o.start(when); o.stop(stop);
  }

  /** Three players scoop into the note, open up and add vibrato to longer tones. */
  function brass(ctx, out, hz, when, end, vel, timbre, rel) {
    const n = clamp(Math.floor(19000 / hz), 2, 128) + 1;
    const real = new Float32Array(n), imag = new Float32Array(n);
    let power = 0;
    for (let k = 1; k < n; k++) {
      const f = k * hz, bump = (centre, width) => Math.exp(-Math.pow((f - centre) / width, 2));
      imag[k] = (1 + 1.6 * bump(620, 330) + 1.3 * bump(1500, 480) + .7 * bump(2900, 700)) / k;
      if (k === 1 || f < 4500) power += imag[k] * imag[k];
    }
    const wave = ctx.createPeriodicWave(real, imag, { disableNormalization: true });
    const top = clamp(Math.pow(hz / 261.6, .4) * opened(timbre[0], vel) * 5200, hz * 1.1, 18000);
    const f = ctx.createBiquadFilter();
    f.type = "lowpass"; f.Q.value = .8;
    f.frequency.setValueAtTime(Math.max(350, hz), when);
    f.frequency.setTargetAtTime(top, when, .035);
    const vca = ctx.createGain();
    const stop = envelope(vca.gain, when, end, .21 * Math.pow(261.6 / hz, .1) * vel / 96 / Math.sqrt(power), .03, .25, .8, rel);
    f.connect(vca).connect(out);
    const lfo = osc(ctx, "sine", 5.3), depth = ctx.createGain();
    depth.gain.setValueAtTime(0, when);
    depth.gain.setTargetAtTime(10, when + .35, .2);
    lfo.connect(depth);
    lfo.start(when); lfo.stop(stop);
    for (const [cents, p, g] of [[0, 0, 1], [-6, -.75, .75], [7, .75, .75]]) {
      const o = osc(ctx, wave, hz), level = ctx.createGain();
      o.detune.setValueAtTime(cents - 120, when);
      o.detune.setTargetAtTime(cents, when, .026);
      depth.connect(o.detune);
      level.gain.value = g;
      o.connect(level).connect(pan(ctx, p)).connect(f);
      o.start(when); o.stop(stop);
    }
  }

  /** Noise and a tone climb until the tile ends, whatever its length. */
  function riser(ctx, out, hz, when, end, vel, timbre, rel) {
    const hold = end - when, tone = opened(timbre[0], vel), stop = end + rel * 2;
    const swell = (level, power) => {
      const g = ctx.createGain(), curve = new Float32Array(65);
      for (let i = 0; i < 65; i++) curve[i] = level * Math.pow(i / 64, power);
      g.gain.setValueCurveAtTime(curve, when, hold * .999);
      g.gain.setTargetAtTime(0, end, rel / 4);
      g.connect(out);
      return g;
    };
    const src = ctx.createBufferSource();
    src.buffer = drumBuffer("air", 60, 96, 55, 1);
    src.loop = true;
    const f = ctx.createBiquadFilter();
    f.type = "bandpass"; f.Q.value = .8;
    f.frequency.setValueAtTime(450, when);
    f.frequency.exponentialRampToValueAtTime(7500, end);
    src.connect(f).connect(swell(.16 * vel / 96, 1.6));
    src.start(when); src.stop(stop);
    const lead = swell(.06 * Math.min(1.6, tone) * vel / 96, 2.5);
    for (const [cents, p] of [[-8, -.6], [8, .6]]) {
      const o = osc(ctx, "sawtooth", hz / 2, cents);
      o.frequency.setValueAtTime(hz / 2, when);
      o.frequency.exponentialRampToValueAtTime(hz * 2, end);
      o.connect(pan(ctx, p)).connect(lead);
      o.start(when); o.stop(stop);
    }
  }

  /** Second-order filter in place, "low" or "high". */
  function filtered(data, kind, hz) {
    const w = 2 * Math.PI * Math.min(hz, 20000) / RATE, c = Math.cos(w), a = Math.sin(w) / Math.SQRT2;
    const edge = kind === "low" ? (1 - c) / 2 : (1 + c) / 2;
    const b0 = edge / (1 + a), b1 = (kind === "low" ? 2 : -2) * b0, a1 = -2 * c / (1 + a), a2 = (1 - a) / (1 + a);
    let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
    for (let i = 0; i < data.length; i++) {
      const x = data[i], y = b0 * x + b1 * x1 + b0 * x2 - a1 * y1 - a2 * y2;
      x2 = x1; x1 = x; y2 = y1; y1 = y;
      data[i] = y;
    }
    return data;
  }

  /** A whole drum hit, computed once like drum() in Studioquelle/synth.py. */
  function drumBuffer(sound, pitch, vel, bright, ring) {
    const key = [sound, pitch, vel, bright, ring].join();
    if (drumBuffers.has(key)) return drumBuffers.get(key);
    const length = Math.round((DRUMS[sound] || 4) * ring * RATE);
    const pitched = Math.pow(2, (pitch - 60) / 12), tone = opened(bright, vel);
    const white = seed => {
      const data = new Float32Array(length);
      let s = seed * 7919 + 1;
      for (let i = 0; i < length; i++) {
        s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
        data[i] = (s / 2147483648 - 1) * 1.732;
      }
      return data;
    };
    const air = (seed, low, high) => {
      high = Math.min(high * Math.sqrt(pitched * tone), 18500);
      return filtered(filtered(white(seed), "high", Math.min(low * Math.sqrt(pitched), .6 * high)), "low", high);
    };
    const each = f => { const d = new Float32Array(length); for (let i = 0; i < length; i++) d[i] = f(i / RATE, i); return d; };
    let channels;
    if (sound === "air") {
      channels = [white(61), white(62)];
    } else if (sound === "Kick") {
      const click = air(29, 1500, 7000);
      channels = [each((t, i) => {
        const phase = 2 * Math.PI * pitched * (52 * t - 150 * .028 * Math.expm1(-t / .028));
        return .62 * Math.tanh(1.8 * Math.sin(phase) * Math.exp(-t / (.13 * ring))) + .3 * Math.sqrt(tone) * click[i] * Math.exp(-t / .003);
      })];
    } else if (sound === "Clap") {
      const middle = air(31, 800, 5500);
      channels = [32, 33].map(seed => {
        const side = air(seed, 900, 8000);
        return each((t, i) => {
          let level = t >= .031 ? .8 * Math.exp(-(t - .031) / (.085 * ring)) : 0;
          for (const start of [0, .011, .022]) if (t >= start) level += Math.exp(-(t - start) / .007);
          return .42 * ((middle[i] + .55 * side[i]) * level + .25 * Math.sin(2 * Math.PI * 195 * pitched * t) * Math.exp(-t / .05));
        });
      });
    } else if (sound === "Crash") {
      channels = [37, 38].map(seed => { const n = air(seed, 2500, 14000); return each((t, i) => .2 * n[i] * Math.exp(-t / (.6 * ring))); });
    } else {
      const n = white(43), high = Math.min(15500 * Math.sqrt(tone * pitched), 18500);
      const metal = each((t, i) => {
        let sum = 0;
        for (const f of [3170, 4210, 5410, 6350, 7890, 8730]) sum += Math.sign(Math.sin(2 * Math.PI * f * Math.sqrt(pitched) * t));
        return sum / 6 + .7 * n[i];
      });
      filtered(filtered(metal, "high", Math.min(7000 * Math.sqrt(pitched), .6 * high)), "low", high);
      const decay = (sound === "Hi-Hat" ? .022 : .12) * ring;
      channels = [each((t, i) => .32 * metal[i] * Math.exp(-t / decay))];
    }
    if (sound !== "air") {
      const fade = Math.min(length, Math.round(.01 * RATE));
      for (const d of channels) for (let i = 0; i < fade; i++) d[length - 1 - i] *= i / fade;
    }
    const buffer = new AudioBuffer({ numberOfChannels: channels.length, length, sampleRate: RATE });
    channels.forEach((d, c) => buffer.copyToChannel(d, c));
    drumBuffers.set(key, buffer);
    if (drumBuffers.size > 160) drumBuffers.delete(drumBuffers.keys().next().value);
    return buffer;
  }

  function drum(ctx, out, sound, pitch, when, end, vel, timbre) {
    const src = ctx.createBufferSource(), g = ctx.createGain();
    src.buffer = drumBuffer(sound, pitch, vel, timbre[0], Math.pow(2, (timbre[1] - 40) / 40));
    g.gain.value = vel / 96;
    src.connect(g).connect(out);
    src.start(when);
    const rel = release(sound, timbre);
    g.gain.setValueCurveAtTime(Float32Array.from({ length: 65 }, (_, i) => vel / 96 * Math.pow(1 - i / 64, 2) * Math.exp(-2.2 * i / 64)), end, rel);
    src.stop(end + rel);
  }

  /** The recordings of the piano, fetched once when a track first needs them. */
  function loadPiano() {
    if (!loading) {
      loading = new Promise((resolve, reject) => {
        // A script also loads when index.html is opened from the disk.
        const script = document.createElement("script");
        script.src = folder + "klavier.js";
        script.onload = resolve;
        script.onerror = () => { script.remove(); reject(new Error("Das Klavier konnte nicht geladen werden. Prüfe die Internetverbindung und versuche es erneut.")); };
        document.head.append(script);
      }).then(async () => {
        const ctx = new OfflineAudioContext(1, 1, RATE);
        const keys = await Promise.all(Object.entries(root.SW.piano).map(async ([key, [cents, data]]) => {
          const buffer = await ctx.decodeAudioData(Uint8Array.from(atob(data), c => c.charCodeAt(0)).buffer);
          // Browsers differ in the silence they leave in front of an MP3.
          const sides = Array.from({ length: buffer.numberOfChannels }, (_, c) => buffer.getChannelData(c));
          let peak = 0, first = 0;
          for (const d of sides) for (let i = 0; i < RATE / 5; i++) peak = Math.max(peak, Math.abs(d[i]));
          while (sides.every(d => Math.abs(d[first]) < peak * .05)) first++;
          return { root: +key, cents, buffer, start: Math.max(0, first / RATE - .0015) };
        }));
        delete root.SW.piano;
        piano = keys;
      }).catch(error => { loading = null; throw error; });
    }
    return loading;
  }

  /** Grand piano. The nearest recorded key at another speed, a softer touch sounds darker. */
  function grand(ctx, out, hz, when, end, vel, timbre, rel) {
    const pitch = 69 + 12 * Math.log2(hz / 440);
    const key = piano.reduce((a, b) => Math.abs(b.root - pitch) < Math.abs(a.root - pitch) ? b : a);
    const src = ctx.createBufferSource();
    src.buffer = key.buffer;
    src.playbackRate.value = Math.pow(2, (pitch - key.root + key.cents / 100) / 12);
    const shelf = ctx.createBiquadFilter(), db = 2 + (timbre[0] - 55) * .18 + (vel - 96) * .1;
    shelf.type = "highshelf";
    shelf.frequency.value = 1350;
    shelf.gain.value = db;
    const vca = ctx.createGain(), level = .78 * vel / 96 * Math.pow(10, -.18 * db / 20);
    vca.gain.setValueAtTime(0, when);
    vca.gain.linearRampToValueAtTime(level, when + .0015);
    vca.gain.setValueAtTime(level, end);
    vca.gain.setTargetAtTime(0, end, rel / 4);
    src.connect(shelf).connect(vca).connect(out);
    src.start(when, key.start);
    src.stop(end + rel * 2);
  }

  /** FM electric piano. The modulator decays faster than the tone, as on a struck tine. */
  function epiano(ctx, out, hz, when, end, vel, timbre, rel, wurli) {
    const tone = opened(timbre[0], vel);
    const carrier = osc(ctx, "sine", hz);
    const mod = osc(ctx, "sine", hz * (wurli ? 1 : 1.0006)), depth = ctx.createGain();
    const index = (wurli ? 2.4 : 1.3) * Math.min(2.5, tone) * Math.pow(261.6 / hz, .25);
    depth.gain.setValueAtTime(hz * index, when);
    depth.gain.setTargetAtTime(hz * index * (wurli ? .35 : .18), when, wurli ? .18 : .3);
    mod.connect(depth).connect(carrier.frequency);
    const bell = osc(ctx, "sine", hz * 14), bellDepth = ctx.createGain();
    bellDepth.gain.setValueAtTime(hz * (wurli ? .3 : .9) * Math.min(2, tone), when);
    bellDepth.gain.setTargetAtTime(0, when, .02);
    bell.connect(bellDepth).connect(carrier.frequency);
    const vca = ctx.createGain();
    const decay = (wurli ? 1.1 : 1.9) * Math.pow(261.6 / hz, .5);
    const stop = envelope(vca.gain, when, end, .2 * Math.pow(vel / 96, .9), .002, decay, wurli ? .05 : .08, rel);
    let chain = carrier.connect(vca);
    if (wurli) {
      const pre = ctx.createGain();
      pre.gain.value = 1.6;
      const post = ctx.createGain();
      post.gain.value = .36;
      chain = chain.connect(pre).connect(shaper(ctx, 1.4)).connect(post);
    }
    chain.connect(pan(ctx, clamp((Math.log2(hz / 261.6)) * .25, -.5, .5))).connect(out);
    for (const o of [carrier, mod, bell]) { o.start(when); o.stop(stop); }
  }

  /** Karplus-Strong string, computed directly into a buffer. */
  function string(ctx, out, hz, when, end, vel, timbre, rel, kind) {
    const tone = opened(timbre[0], vel);
    const held = end - when;
    const length = Math.ceil((held + rel * 2 + .05) * RATE);
    const buffer = ctx.createBuffer(1, length, RATE);
    const data = buffer.getChannelData(0);
    const period = RATE / hz;
    const sustain = kind === "Gitarre" ? 3.2 : kind === "E-Bass" ? 5 : 3.8;
    const t60 = sustain * Math.pow(261.6 / hz, kind === "Gitarre" ? .45 : .2);
    const loss = Math.pow(10, -3 / (t60 * hz));
    const bright = clamp((kind === "E-Bass" ? .35 : kind === "Pick-Bass" ? .75 : .6) * Math.sqrt(tone), .08, .98);
    // Averaging filter with a tuned fractional delay keeps high notes in pitch:
    // line length - damping + fraction is exactly one period.
    const damping = clamp(.5 - bright * .1, .38, .5);
    const line = new Float32Array(Math.max(2, Math.floor(period + damping - .2)));
    const frac = period + damping - line.length;
    let seed = (Math.round(hz * 1000) ^ 0x5bd1e995) & 0x7fffffff, low = 0;
    for (let i = 0; i < line.length; i++) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      low += bright * ((seed / 0x3fffffff - 1) - low);
      line[i] = low;
    }
    let mean = 0;
    for (let i = 0; i < line.length; i++) mean += line[i];
    mean /= line.length;
    for (let i = 0; i < line.length; i++) line[i] -= mean;
    const ap = (1 - frac) / (1 + frac);
    let idx = 0, apIn = 0, apOut = 0, env = 1;
    const stopAt = Math.round(held * RATE), fade = Math.exp(-4 / Math.max(1, rel * RATE));
    for (let i = 0; i < length; i++) {
      const a = line[idx], b = line[(idx + 1) % line.length];
      let y = loss * ((1 - damping) * a + damping * b);
      const delayed = ap * (y - apOut) + apIn;
      apIn = y; apOut = delayed; y = delayed;
      line[idx] = y;
      idx = (idx + 1) % line.length;
      if (i > stopAt) env *= fade;
      data[i] = a * env;
    }
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    const body = ctx.createBiquadFilter();
    body.type = kind === "Gitarre" ? "peaking" : "lowpass";
    body.frequency.value = kind === "Gitarre" ? 220 : kind === "E-Bass" ? 1400 : 2600;
    if (kind === "Gitarre") { body.gain.value = 4; body.Q.value = 1.1; } else { body.Q.value = .7; }
    const vca = ctx.createGain();
    vca.gain.value = (kind === "Gitarre" ? .4 : .55) * Math.pow(vel / 96, .8);
    src.connect(body).connect(vca).connect(kind === "Gitarre" ? pan(ctx, .1) : ctx.createGain()).connect(out);
    src.start(when);
    if (kind === "Pick-Bass") tick(ctx, out, when, 1500, 6000, .002, .1 * Math.sqrt(tone));
  }

  const strings = new Map();

  /** Snapshots of a plucked steel string: high partials die away first. As in Studioquelle/synth.py. */
  function stringWaves(hz, tone, pickup, places, seconds) {
    const key = [hz, tone, pickup, places[0], seconds].map(v => v.toFixed(3)).join();
    if (strings.has(key)) return strings.get(key);
    const count = Math.min(120, Math.max(1, Math.floor(16000 / hz)));
    const size = Math.max(1024, Math.pow(2, Math.ceil(Math.log2(8 * count))));
    const times = [0];
    const longest = Math.max(1, seconds + .01);
    for (let i = 0; i < 31; i++) times.push(.004 * Math.pow(longest / .004, i / 30));
    const start = new Float64Array(count + 1), rate = new Float64Array(count + 1);
    const slope = 1 / Math.min(1.4, Math.max(.8, Math.pow(tone, .3)));
    let sum = 0;
    for (let k = 1; k <= count; k++) {
      const x = k * hz / pickup;
      start[k] = (Math.sin(Math.PI * k * places[0]) * Math.sin(Math.PI * k * places[1]) + (k % 2 ? -.1 : .1)) / Math.pow(k, slope)
        / Math.sqrt(Math.pow(1 - x * x, 2) + Math.pow(x / 1.3, 2));
      rate[k] = (1 + .05 * k + .005 * k * k) / (2.7 * Math.pow(196 / hz, .4));
      sum += start[k] * start[k];
    }
    const sine = new Float64Array(size);
    for (let i = 0; i < size; i++) sine[i] = Math.sin(2 * Math.PI * i / size) / Math.sqrt(sum);
    const waves = new Float32Array(times.length * (size + 1));
    times.forEach((t, row) => {
      const at = row * (size + 1);
      for (let k = 1; k <= count; k++) {
        const a = start[k] * Math.exp(-t * rate[k]);
        if (Math.abs(a) < 1e-4) continue;
        for (let i = 0, p = 0; i < size; i++, p = (p + k) & (size - 1)) waves[at + i] += a * sine[p];
      }
      waves[at + size] = waves[at];
    });
    const result = { waves, size, times };
    strings.set(key, result);
    if (strings.size > 160) strings.delete(strings.keys().next().value);
    return result;
  }

  /** Read the snapshots at the played pitch, one take per call, starting `late` samples in. */
  function pluckString(data, { waves, size, times }, hz, cents, phase, level, late = 0) {
    const speed = hz * Math.pow(2, cents / 1200);
    let row = 0;
    for (let i = late; i < data.length; i++) {
      const t = (i - late) / RATE;
      while (row < times.length - 2 && t >= times[row + 1]) row++;
      const fade = Math.min(1, (t - times[row]) / (times[row + 1] - times[row]));
      const turns = phase + speed * (t + .0002 * (1 - Math.exp(-t / .05)));
      const at = (turns - Math.floor(turns)) * size, k = Math.min(size - 1, Math.floor(at)), f = at - k;
      const a = row * (size + 1) + k, b = a + size + 1;
      const near = waves[a] + (waves[a + 1] - waves[a]) * f;
      const far = waves[b] + (waves[b + 1] - waves[b]) * f;
      data[i] += level * (near + (far - near) * fade) * (.72 + .28 * Math.exp(-t / .07));
    }
  }

  function electric(ctx, out, hz, when, end, vel, timbre, rel, driven) {
    // Rounded a little, so that notes of similar touch and length share their waves.
    const tone = Math.pow(2, Math.round(Math.log2(opened(timbre[0], vel)) * 8) / 8), seconds = end - when + rel * 1.6;
    const longest = Math.pow(2, Math.ceil(Math.log2(Math.max(1, seconds))));
    const buffer = ctx.createBuffer(2, Math.ceil(seconds * RATE), RATE);
    const left = buffer.getChannelData(0), right = buffer.getChannelData(1);
    const waves = driven ? stringWaves(hz, tone, 2900 * Math.sqrt(tone), [.24, .3], longest) :
      stringWaves(hz, tone, 4300 * Math.pow(tone, .6), [.14, .21], longest);
    if (driven) {
      // Played twice, once for each side. The amplifier follows for the whole chord.
      pluckString(left, waves, hz, -1.7, 0, 1);
      pluckString(right, waves, hz, 1.9, .08, 1, Math.round(.007 * RATE));
    } else {
      pluckString(left, waves, hz, 0, 0, 1);
      right.set(left);
      pluckString(left, waves, hz, -3.1, .02, .42);
      pluckString(right, waves, hz, 3.4, .98, .42);
      for (const d of [left, right]) for (let i = 0; i < d.length; i++) d[i] = Math.tanh(.8 * d[i]) / .8;
    }
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    const vca = ctx.createGain();
    const level = vel / 96 * (driven ? .25 * Math.pow(196 / hz, .1) : .2 * Math.pow(261.6 / hz, .1));
    vca.gain.setValueAtTime(0, when);
    vca.gain.linearRampToValueAtTime(level, when + .001);
    vca.gain.setValueAtTime(level, end);
    vca.gain.setTargetAtTime(0, end, rel / 4);
    src.connect(vca).connect(out);
    src.start(when);
    src.stop(when + seconds);
    if (driven) tick(ctx, out, when, 900, 4500, .004, .125 * vel / 96);
    else tick(ctx, out, when, 1400, 7000, .0026, .084 * Math.min(1.7, Math.pow(tone, .7)) * vel / 96);
  }

  /** The crunchy amplifier with its speaker, for all strings that sound together. */
  function amp(ctx, out, brightness) {
    const filter = (type, freq, q, gain) => {
      const f = ctx.createBiquadFilter();
      f.type = type; f.frequency.value = freq; f.Q.value = q; f.gain.value = gain || 0;
      return f;
    };
    const input = ctx.createGain();
    input.channelCount = 2; input.channelCountMode = "explicit";
    const tube = ctx.createWaveShaper(), curve = new Float32Array(8193), bias = .22;
    for (let i = 0; i < curve.length; i++) curve[i] = Math.tanh(15 * (i / 4096 - 1) * 2 + bias) - Math.tanh(bias);
    tube.curve = curve; tube.oversample = "4x";
    const half = ctx.createGain();
    half.gain.value = .5;  // the curve covers inputs from -2 to 2
    const top = Math.min(9000, 4700 * Math.pow(2, (brightness - 55) / 45));
    const chain = [filter("highpass", 130, -3), half, tube, filter("highpass", 85, -3), filter("peaking", 420, .8, -3),
      filter("peaking", 2500, .9, 5), filter("lowpass", top, -5.33), filter("lowpass", top, 2.32)];
    let node = input;
    for (const next of chain) node = node.connect(next);
    const split = ctx.createChannelSplitter(2), merge = ctx.createChannelMerger(2);
    node.connect(split);
    for (const [from, to, level] of [[0, 0, .17], [1, 1, .17], [0, 1, .0476], [1, 0, .0476]]) {
      const g = ctx.createGain();
      g.gain.value = level;
      split.connect(g, from).connect(merge, 0, to);
    }
    merge.connect(out);
    return input;
  }

  const VOICES = {
    "E-Gitarre": (c, o, h, w, e, v, t, r) => electric(c, o, h, w, e, v, t, r, false),
    "Zerrgitarre": (c, o, h, w, e, v, t, r) => electric(c, o, h, w, e, v, t, r, true),
    "Klavier": grand, "Pluck": pluck, "Fläche": pad, "Bass": bass, "808": sub808,
    "808 Slide": slide808, "Bläser": brass, "Riser": riser,
    "E-Piano": (c, o, h, w, e, v, t, r) => epiano(c, o, h, w, e, v, t, r, false),
    "Wurli": (c, o, h, w, e, v, t, r) => epiano(c, o, h, w, e, v, t, r, true),
    "Gitarre": (c, o, h, w, e, v, t, r) => string(c, o, h, w, e, v, t, r, "Gitarre"),
    "E-Bass": (c, o, h, w, e, v, t, r) => string(c, o, h, w, e, v, t, r, "E-Bass"),
    "Pick-Bass": (c, o, h, w, e, v, t, r) => string(c, o, h, w, e, v, t, r, "Pick-Bass"),
  };

  /** An AudioBuffer works in every context, so one copy per imported sound is enough. */
  function sampleBuffer(asset) {
    if (!sampleBuffers.has(asset.id)) {
      const buffer = new AudioBuffer({ numberOfChannels: asset.channels.length, length: asset.length, sampleRate: RATE });
      asset.channels.forEach((d, c) => buffer.copyToChannel(d, c));
      sampleBuffers.set(asset.id, buffer);
      if (sampleBuffers.size > 24) sampleBuffers.delete(sampleBuffers.keys().next().value);
    }
    return sampleBuffers.get(asset.id);
  }

  /** The imported sound at another pitch: faster or slower playback, cut at the key release. */
  function sampled(ctx, out, sample, pitch, when, end, vel, timbre, rel) {
    const asset = sample && lookup(sample.asset);
    if (!asset) return;
    const src = ctx.createBufferSource();
    src.buffer = sampleBuffer(asset);
    src.playbackRate.value = Math.pow(2, (pitch - sample.root - (sample.cents || 0) / 100) / 12);
    const shelf = ctx.createBiquadFilter();
    shelf.type = "highshelf";
    shelf.frequency.value = 1500;
    shelf.gain.value = (timbre[0] - 55) * .18;
    const vca = ctx.createGain();
    const level = vel / 96;
    vca.gain.setValueAtTime(0, when);
    vca.gain.linearRampToValueAtTime(level, when + .001);
    vca.gain.setValueAtTime(level, end);
    vca.gain.setTargetAtTime(0, end, rel / 4);
    src.connect(shelf).connect(vca).connect(out);
    src.start(when);
    src.stop(end + rel);
  }

  /** The volume behind the amplifier: it evens out what comes in, so curve and touch act after it. */
  function amplified(ctx, out, when, seconds, vel, timbre, curve) {
    const g = ctx.createGain(), touch = Math.pow(vel / 96, .6);
    if (curve && curve.length) g.gain.setValueCurveAtTime(root.SW.curve.gains(curve).map(v => v * touch), when, Math.max(.02, seconds));
    else g.gain.value = touch;
    g.connect(out);
    return amp(ctx, g, timbre[0]);
  }

  /** All strings of a track through one amplifier, as in Studioquelle/instrumente.amplified. */
  function band(ctx, out, notes, at, timbre) {
    const hop = 256, rel = release("Zerrgitarre", timbre), count = Math.ceil(ctx.length / hop) + 1;
    const total = new Float32Array(count), level = new Float32Array(count), heard = new Float32Array(count), touch = new Float32Array(count);
    const spans = notes.map(([s, e, p, v, curve]) => {
      const first = Math.floor((s - at) / hop), last = Math.min(count, Math.ceil((e - at + rel * 1.6 * RATE) / hop) + 1);
      const gain = curve && curve.length ? root.SW.curve.level(curve) : null, heights = new Float32Array(last - first);
      for (let i = first; i < last; i++) {
        const t = (i * hop - (s - at)) / RATE, over = Math.max(0, (i * hop - (e - at)) / RATE);
        const power = v / 96 * Math.pow(196 / hzOf(p), .1) * Math.exp(-Math.max(0, t) * .5 - over * 4 / rel) + 1e-9;
        const c = gain ? gain(clamp((i * hop - (s - at)) / (e - s), 0, 1)) : 1;
        heights[i - first] = c;
        // A silent string does not turn down the others.
        total[i] += power; heard[i] += power * c; level[i] += power * c * c; touch[i] += power * Math.pow(v / 96, .6);
      }
      return { first, heights, curved: !!gain };
    });
    const post = new Float32Array(count);
    for (let i = 0; i < count; i++) {
      level[i] = total[i] ? level[i] / Math.max(heard[i], 1e-12) : 1;
      post[i] = level[i] * (total[i] ? touch[i] / total[i] : 1);
    }
    const g = ctx.createGain();
    g.gain.setValueCurveAtTime(post, 0, (count - 1) * hop / RATE);
    g.connect(out);
    const input = amp(ctx, g, timbre[0]);
    const mixed = spans.some(s => s.curved);
    return spans.map(({ first, heights }) => {
      const own = ctx.createGain();
      own.isAmp = true;
      own.connect(input);
      // Only the difference to the common volume acts in front of the amplifier.
      if (mixed && heights.length > 1) {
        const pre = heights.map((c, i) => c / Math.max(level[first + i], 1e-4));
        own.gain.setValueCurveAtTime(pre, first * hop / RATE, (heights.length - 1) * hop / RATE);
      }
      return own;
    });
  }

  function voice(ctx, out, sound, pitch, when, seconds, vel, timbre, sample = null, curve = null) {
    if (sound === "Zerrgitarre") {
      if (!out.isAmp) out = amplified(ctx, out, when, seconds, vel, timbre, curve);
    } else if (curve && curve.length) {
      // The volume runs along the note. The release keeps the last value.
      const g = ctx.createGain();
      g.gain.setValueCurveAtTime(root.SW.curve.gains(curve), when, Math.max(.02, seconds));
      g.connect(out);
      out = g;
    }
    if (sound === M.CUSTOM) {
      sampled(ctx, out, sample, pitch, when, when + Math.max(.02, seconds), vel, timbre, release(sound, timbre));
      return;
    }
    if (DRUMS[sound]) { drum(ctx, out, sound, pitch, when, when + Math.max(.02, seconds), vel, timbre); return; }
    const render = VOICES[sound] || VOICES["E-Piano"];
    render(ctx, out, hzOf(pitch), when, when + Math.max(.02, seconds), vel, timbre, release(sound, timbre));
  }

  /** Stereo reflections for "Raum". A short decaying noise impulse per channel. */
  function room(ctx) {
    if (!rooms.has(ctx)) {
      const length = Math.round(RATE * 1.3);
      const buffer = ctx.createBuffer(2, length, RATE);
      for (let c = 0; c < 2; c++) {
        const data = buffer.getChannelData(c);
        let seed = 777 + c * 991;
        for (let i = 0; i < length; i++) {
          seed = (seed * 1103515245 + 12345) & 0x7fffffff;
          const t = i / RATE;
          data[i] = (seed / 0x3fffffff - 1) * Math.exp(-t / .28) * (t < .008 ? t / .008 : 1);
        }
      }
      rooms.set(ctx, buffer);
    }
    return rooms.get(ctx);
  }

  function bus(ctx, destination, timbre) {
    const input = ctx.createGain();
    input.connect(destination);
    if (timbre[2] > 0) {
      const conv = ctx.createConvolver();
      conv.buffer = room(ctx);
      const wet = ctx.createGain();
      wet.gain.value = timbre[2] / 100 * .5;
      input.connect(conv).connect(wet).connect(destination);
    }
    return input;
  }

  /** The note clips with a volume curve. */
  const shaded = track => track.clips.filter(c => c.curve);

  function renderKey(track) {
    const s = track.instrument === M.CUSTOM && track.sample;
    return JSON.stringify([track.instrument, track.timbre, track.notes, s ? [s.asset, s.root, s.cents] : null, shaded(track).map(c => [c.offset, M.clipEnd(c), c.curve])]);
  }

  /** Render a note track into one buffer that starts at `at` on the timeline. */
  function render(track) {
    if (!track.notes.length) return Promise.resolve(null);
    const key = renderKey(track);
    if (renders.has(key)) return renders.get(key);
    const job = track.instrument === "Klavier" ? loadPiano().then(() => rendered(track)) : rendered(track);
    renders.set(key, job);
    job.catch(() => renders.delete(key));  // try again next time
    if (renders.size > 40) renders.delete(renders.keys().next().value);
    return job;
  }

  function rendered(track) {
    const curved = shaded(track);
    const at = Math.min(...track.notes.map(n => n[0]), ...curved.map(c => c.offset));
    const last = Math.max(...track.notes.map(n => n[1]));
    const tail = release(track.instrument, track.timbre) * 2 + (track.timbre[2] > 0 ? 1.4 : .2);
    const length = Math.ceil(last - at + tail * RATE);
    const ctx = new OfflineAudioContext(2, length, RATE);
    const play = (notes, destination) => {
      if (!notes.length) return;
      const input = bus(ctx, destination, track.timbre);
      const amps = track.instrument === "Zerrgitarre" ? band(ctx, input, notes, at, track.timbre) : null;
      notes.forEach(([s, e, p, v, curve], i) => {
        voice(ctx, amps ? amps[i] : input, track.instrument, p, (s - at) / RATE, (e - s) / RATE, v, track.timbre, track.sample, curve);
      });
    };
    const within = (n, c) => c.offset <= n[0] && n[0] < M.clipEnd(c);
    play(track.notes.filter(n => !curved.some(c => within(n, c))), ctx.destination);
    for (const c of curved) {
      // The curve runs once over the whole clip, behind amplifier and room. What still rings keeps the last volume.
      const g = ctx.createGain();
      g.gain.setValueCurveAtTime(root.SW.curve.gains(c.curve), (c.offset - at) / RATE, (c.stop - c.start) / RATE);
      g.connect(ctx.destination);
      play(track.notes.filter(n => within(n, c)), g);
    }
    return ctx.startRendering().then(buffer => ({ buffer, at }));
  }

  function preview(ctx, destination, sound, pitch, vel, timbre, seconds = .45, sample = null, curve = null) {
    if (sound === "Klavier" && !piano) {
      const asked = performance.now();
      // A key pressed long before the recordings arrive stays silent.
      loadPiano().then(() => { if (performance.now() - asked < 1500) preview(ctx, destination, sound, pitch, vel, timbre, seconds, sample, curve); }).catch(() => {});
      return;
    }
    const input = bus(ctx, destination, timbre);
    voice(ctx, input, sound, pitch, ctx.currentTime + .01, seconds, vel, timbre, sample, curve);
  }

  /** The app tells the synth where imported sounds live: id => asset. */
  function useAssets(find) { lookup = find; }

  root.SW.synth = { render, preview, voice, release, useAssets };
})(window);
