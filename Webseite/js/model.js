"use strict";
// Projektmodell und Schnittoperationen. Clips verweisen auf unveränderte Aufnahmen,
// genau wie in Studioquelle/schnitt.py. Alle Positionen sind Samples bei 44,1 kHz.
(function (root) {
  const K = root.SW && root.SW.curve ? root.SW.curve : require("./kurve.js");
  const RATE = 44100;
  const ROLES = ["Beat", "Gesang", "Keyboard", "Melodievorlage"];
  // Same sounds as Studioquelle/instrumente.py. OLD_SOUNDS only play in older projects.
  const LOW_SOUNDS = ["808", "Bass"];
  const MELODIES = ["Klavier", "E-Piano", "Gitarre", "E-Gitarre", "Zerrgitarre", "Pluck", "Fläche", "Bläser"];
  const DRUMS = ["Kick", "Clap", "Hi-Hat", "Crash"];
  const SOUNDS = LOW_SOUNDS.concat(MELODIES, DRUMS);
  const OLD_SOUNDS = ["E-Bass", "Pick-Bass", "Wurli", "Riser", "808 Slide", "Hi-Hat offen"];
  const BASSES = LOW_SOUNDS.concat(["E-Bass", "Pick-Bass", "808 Slide"]);
  const EFFECTS = DRUMS.concat(["Hi-Hat offen", "Riser"]);  // the drum group with its older sounds
  const NEW_SOUNDS = ["808 Slide", "Bläser", "Riser", "Hi-Hat offen"].concat(DRUMS);
  const ELECTRIC = ["E-Gitarre", "Zerrgitarre"];  // new in 0.8.3
  const PIANO = ["Klavier"];  // new in 0.8.6
  // An imported snippet played at any pitch, as in Studioquelle/instrumente.py.
  // The track keeps it as sample: {asset, root, cents, name}.
  const CUSTOM = "Eigener Klang";
  const SAMPLE_SECONDS = 20;
  const DEFAULT_TIMBRE = [55, 40, 22];
  const LOW = 24, HIGH = 96;
  const NAMES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "B", "H"];
  let counter = 0;

  function uid(prefix) {
    counter += 1;
    return prefix + Date.now().toString(36) + counter.toString(36) + Math.random().toString(36).slice(2, 7);
  }

  function noteName(pitch) {
    return NAMES[pitch % 12] + (Math.floor(pitch / 12) - 1);
  }

  function makeTrack(fields) {
    return Object.assign({
      id: uid("t"), name: "Spur", role: "Gesang", gain: 0, mute: false, solo: false, channels: 1,
      clips: [], instrument: "", bpm: 120, timbre: DEFAULT_TIMBRE.slice(), notes: [], extra: {}, sample: null,
    }, fields);
  }

  /** Every recording a track needs: its clips and its own sound. */
  function assetIds(track) {
    const ids = track.clips.map(c => c.asset).filter(Boolean);
    if (track.sample && track.sample.asset) ids.push(track.sample.asset);
    return ids;
  }

  /**
   * The steady pitch of a snippet as [MIDI note, cents], found with YIN at 22,05 kHz.
   * Unpitched sounds count as C4, like the desktop app.
   */
  function detectRoot(mono) {
    const half = new Float32Array(Math.floor(Math.min(mono.length, RATE * 2) / 2));
    for (let i = 0; i < half.length; i++) half[i] = (mono[2 * i] + mono[2 * i + 1]) / 2;
    const rate = RATE / 2, width = 1024, minLag = Math.floor(rate / 1050), maxLag = Math.ceil(rate / 55);
    if (half.length < width + maxLag + 2) return [60, 0];
    const frames = [];
    let loudest = 0;
    const diff = new Float64Array(maxLag + 2);
    for (let at = 0; at + width + maxLag + 1 < half.length; at += 220) {
      let power = 0;
      for (let j = 0; j < width; j++) power += half[at + j] * half[at + j];
      const rms = Math.sqrt(power / width);
      loudest = Math.max(loudest, rms);
      let sum = 0, lag = -1, best = Infinity, bestLag = minLag;
      const norm = new Float64Array(maxLag + 2);
      for (let tau = 1; tau <= maxLag + 1; tau++) {
        let d = 0;
        for (let j = 0; j < width; j++) { const x = half[at + j] - half[at + j + tau]; d += x * x; }
        diff[tau] = d;
        sum += d;
        norm[tau] = sum > 0 ? d * tau / sum : 1;
      }
      for (let tau = minLag; tau <= maxLag; tau++) {
        if (norm[tau] < best) { best = norm[tau]; bestLag = tau; }
        if (lag < 0 && norm[tau] < .15 && norm[tau] <= norm[tau - 1] && norm[tau] < norm[tau + 1]) lag = tau;
      }
      if (lag < 0) lag = bestLag;
      const a = norm[lag - 1], b = norm[lag], c = norm[lag + 1];
      const shift = Math.max(-.5, Math.min(.5, .5 * (a - c) / Math.max(a - 2 * b + c, 1e-9)));
      frames.push({ hz: rate / (lag + shift), error: b, rms });
    }
    const voiced = frames.filter(f => f.error < .2 && f.rms > Math.max(1e-5, loudest * .01) && f.hz >= 55 && f.hz <= 1050);
    if (voiced.length < 5) return [60, 0];
    const points = voiced.map(f => [69 + 12 * Math.log2(f.hz / 440), Math.max(.21 - f.error, .01)]).sort((x, y) => x[0] - y[0]);
    const total = points.reduce((s, p) => s + p[1], 0);
    let run = 0, exact = points[points.length - 1][0];
    for (const [midi, weight] of points) { run += weight; if (run >= total / 2) { exact = midi; break; } }
    exact = Math.min(HIGH, Math.max(LOW, exact));
    const note = Math.round(exact);
    return [note, Math.max(-50, Math.min(50, Math.round((exact - note) * 100))) || 0];
  }

  /** Trim silence, level the peak to 0.7 and find the root of a fresh import. */
  function prepareSample(channels) {
    channels = channels.slice(0, 2);
    const length = channels[0] ? channels[0].length : 0;
    let peak = 0;
    const level = new Float32Array(length);
    for (let i = 0; i < length; i++) {
      let v = 0;
      for (const d of channels) v = Math.max(v, Math.abs(d[i]));
      level[i] = v;
      if (v > peak) peak = v;
    }
    if (!(peak >= 1e-4)) throw new Error("Die Datei ist stumm. Bitte einen hörbaren Klang wählen.");
    const gate = peak * Math.pow(10, -50 / 20);
    let first = 0, last = length - 1;
    while (level[first] <= gate) first++;
    while (level[last] <= gate) last--;
    first = Math.max(0, first - Math.round(.002 * RATE));
    if (last + 1 - first > RATE * SAMPLE_SECONDS) throw new Error(`Bitte einen kurzen Klang bis ${SAMPLE_SECONDS} Sekunden wählen.`);
    const fade = Math.min(last + 1 - first, Math.round(.004 * RATE));
    const out = channels.map(d => {
      const part = d.slice(first, last + 1);
      for (let i = 0; i < part.length; i++) part[i] *= .7 / peak;
      for (let i = 0; i < fade; i++) part[part.length - fade + i] *= 1 - i / Math.max(1, fade - 1);
      return part;
    });
    // Pitch marks come from the stronger channel, as in melodie.mono.
    const energy = out.map(d => d.reduce((s, x) => s + x * x, 0));
    const [root, cents] = detectRoot(out[energy.indexOf(Math.max(...energy))]);
    return { channels: out, root, cents };
  }

  const clipEnd = c => c.offset + c.stop - c.start;
  const byOffset = (a, b) => a.offset - b.offset;
  const byStart = (a, b) => a[0] - b[0] || a[2] - b[2] || a[1] - b[1];

  /** The same audio clip with another volume curve. A straight one is not stored. */
  function clipCurve(clip, curve) {
    const out = Object.assign({}, clip);
    if (curve && curve.length) out.curve = curve; else delete out.curve;
    return out;
  }

  /** Intersect with [left, right) and translate onto the destination timeline. */
  function section(clips, left, right, shift = 0) {
    const out = [];
    for (const c of clips) {
      const lo = Math.max(left, c.offset);
      const hi = right == null ? clipEnd(c) : Math.min(right, clipEnd(c));
      if (lo < hi) {
        const length = clipEnd(c) - c.offset;
        const part = Object.assign({}, c, { start: c.start + lo - c.offset, stop: c.start + hi - c.offset, offset: lo + shift });
        out.push(c.curve ? clipCurve(part, K.section(c.curve, (lo - c.offset) / length, (hi - c.offset) / length)) : part);
      }
    }
    return out;
  }

  /** The same note with another volume curve. A straight one is not stored. */
  function withCurve(note, curve) {
    return curve && curve.length ? [...note.slice(0, 4), curve] : note.slice(0, 4);
  }

  /** Part of a note. Its volume curve continues where the cut is. */
  function noteCut(note, from, to, shift = 0) {
    const length = note[1] - note[0];
    return withCurve([from + shift, to + shift, note[2], note[3]], K.section(note[4], (from - note[0]) / length, (to - note[0]) / length));
  }

  /** Notes are [start, end, pitch, velocity, curve?]. They are cut at the range edges like clips. */
  function noteSection(notes, left, right, shift = 0) {
    const out = [];
    for (const n of notes) {
      const lo = Math.max(left, n[0]), hi = right == null ? n[1] : Math.min(right, n[1]);
      if (lo < hi) out.push(noteCut(n, lo, hi, shift));
    }
    return out;
  }

  const barOf = track => Math.round(RATE * 240 / (track.bpm || 120));

  /**
   * Group notes into clips like audio clips, as in Studioquelle/instrumente.py: [start, end].
   * A note belongs to the clip it starts in, which grows to hold it. Other notes get
   * whole bars that never reach into a neighbouring clip. Clips without notes vanish.
   */
  function noteBlocks(notes, blocks, bar) {
    const spans = blocks.filter(b => b[0] < b[1]).map(b => [b[0], b[1], []]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const fresh = [];
    for (const n of notes.slice().sort(byStart)) {
      let k = -1;
      for (let i = 0; i < spans.length && spans[i][0] <= n[0]; i++) k = i;
      if (k >= 0 && n[0] < spans[k][1]) { spans[k][2].push(n); continue; }
      const lo = Math.max(Math.floor(n[0] / bar) * bar, k >= 0 ? spans[k][1] : 0);
      let hi = Math.ceil(n[1] / bar) * bar;
      if (k + 1 < spans.length) hi = Math.min(hi, spans[k + 1][0]);
      hi = Math.max(hi, n[1]);
      const last = fresh[fresh.length - 1];
      if (last && lo <= last[1]) { last[1] = Math.max(last[1], hi); last[2].push(n); }
      else fresh.push([lo, hi, [n]]);
    }
    const merged = [];
    for (const [lo, start, group] of spans.concat(fresh).sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
      if (!group.length) continue;
      const hi = Math.max(start, ...group.map(n => n[1]));
      const last = merged[merged.length - 1];
      if (last && lo < last[1]) { last[1] = Math.max(last[1], hi); last[2].push(...group); }
      else merged.push([lo, hi, group.slice()]);
    }
    return merged.map(([lo, hi]) => [lo, hi]);
  }

  /** A note clip has no recording. Its edges frame the notes like an audio clip. */
  function noteClip(lo, hi) {
    return { asset: null, start: 0, stop: hi - lo, offset: lo, name: "" };
  }

  function withContent(track, clips, notes) {
    if (!track.instrument) return Object.assign({}, track, { clips: clips.slice().sort(byOffset), notes: [] });
    notes = notes.slice().sort(byStart);
    const blocks = noteBlocks(notes, clips.map(c => [c.offset, clipEnd(c)]), barOf(track));
    return Object.assign({}, track, { clips: blocks.map(([lo, hi]) => noteClip(lo, hi)), notes });
  }

  /** Change the tempo of a note track. Notes and clip edges keep their beat. */
  function retimeTrack(track, bpm) {
    const ratio = track.bpm / bpm;
    const clips = track.clips.map(c => noteClip(Math.round(c.offset * ratio), Math.round(clipEnd(c) * ratio)));
    return withContent(Object.assign({}, track, { bpm }), clips, retime(track.notes, track.bpm, bpm));
  }

  function lane(track, left, right, shift) {
    return withContent(track, section(track.clips, left, right, shift), noteSection(track.notes, left, right, shift));
  }

  /** Copied lanes. start and rows say where they come from. */
  function copyRange(tracks, rows, left, right, cut = false) {
    return { length: right - left, lanes: rows.map(i => lane(tracks[i], left, right, -left)), start: left, rows: rows.slice(), cut };
  }

  function splice(track, left, right, insert, length = 0) {
    const shift = left + length - right;
    const clips = section(track.clips, 0, left)
      .concat((insert ? insert.clips : []).map(c => Object.assign({}, c, { offset: c.offset + left })))
      .concat(section(track.clips, right, null, shift));
    const notes = noteSection(track.notes, 0, left)
      .concat((insert ? insert.notes : []).map(n => [n[0] + left, n[1] + left, ...n.slice(2)]))
      .concat(noteSection(track.notes, right, null, shift));
    return withContent(track, clips, notes);
  }

  function free(track, left, right) {
    return !track.clips.some(c => c.offset < right && clipEnd(c) > left);
  }

  /** Notes join the ones that are already there. */
  function join(track, at, source) {
    const known = new Set(track.notes.map(n => JSON.stringify(n)));
    const added = source.notes.map(n => [n[0] + at, n[1] + at, ...n.slice(2)]).filter(n => !known.has(JSON.stringify(n)));
    return withContent(track, track.clips, track.notes.concat(added));
  }

  /** Insert at one place. Where the gap is large enough, later clips stay in time. */
  function insert(track, at, source, clipboard, foreign) {
    const end = at + clipboard.length;
    if (free(track, at, end) && (foreign || !clipboard.cut)) return splice(track, at, end, source, clipboard.length);
    if (foreign && track.instrument) return join(track, at, source);
    return splice(track, at, at, source, clipboard.length);
  }

  /** An empty track with the sound of the source. */
  function sibling(tracks, source) {
    const names = new Set(tracks.map(t => t.name));
    let name = source.name + " (Kopie)";
    for (let k = 2; names.has(name); k++) name = `${source.name} (Kopie ${k})`;
    return Object.assign({}, source, { id: uid("t"), name, clips: [], notes: [], mute: false, solo: false });
  }

  /** Put a range on another place or track. Everything else stays where it is. */
  function drop(tracks, rows, left, right, at, down, copy = false) {
    tracks = tracks.slice();
    const length = right - left, lanes = copyRange(tracks, rows, left, right).lanes;
    if (!copy) for (const i of rows) tracks[i] = splice(tracks[i], left, right, null, length);
    const filled = rows.map((row, k) => {
      const source = lanes[k], i = Math.min(row + down, tracks.length);
      if (i === tracks.length) tracks.push(sibling(tracks, source));
      const target = tracks[i];
      if (Boolean(target.instrument) !== Boolean(source.instrument)) {
        throw new Error(source.instrument ? "Noten passen nur auf Notenspuren." : "Aufnahmen passen nur auf Audiospuren.");
      }
      if (free(target, at, at + length)) tracks[i] = splice(target, at, at + length, source, length);
      else if (target.instrument) tracks[i] = join(target, at, source);
      else throw new Error("Hier liegt schon eine Aufnahme. Ziehe auf eine freie Stelle.");
      return i;
    });
    return { tracks, rows: filled };
  }

  function split(track, positions) {
    const clips = [];
    for (const c of track.clips) {
      const cuts = Array.from(new Set(positions.filter(p => c.offset < p && p < clipEnd(c)))).sort((a, b) => a - b);
      const bounds = [c.offset].concat(cuts, [clipEnd(c)]);
      for (let i = 0; i + 1 < bounds.length; i++) clips.push(...section([c], bounds[i], bounds[i + 1]));
    }
    const notes = [];
    for (const n of track.notes) {
      const cuts = positions.filter(p => n[0] < p && p < n[1]).sort((a, b) => a - b);
      const bounds = [n[0]].concat(cuts, [n[1]]);
      for (let i = 0; i + 1 < bounds.length; i++) notes.push(noteCut(n, bounds[i], bounds[i + 1]));
    }
    return withContent(track, clips, notes);
  }

  function trim(track, left, right) {
    return lane(track, left, right, 0);
  }

  /** Move one clip, but never over its neighbours. */
  function moveClip(track, index, offset) {
    const clips = track.clips.slice();
    const c = clips[index];
    offset = Math.max(index ? clipEnd(clips[index - 1]) : 0, offset);
    if (index + 1 < clips.length) offset = Math.min(offset, clips[index + 1].offset - (c.stop - c.start));
    offset = Math.round(offset);
    clips[index] = Object.assign({}, c, { offset });
    // The notes of a note clip travel with it.
    const lo = c.offset, hi = clipEnd(c), delta = offset - c.offset;
    const notes = track.notes.map(n => (n[0] >= lo && n[0] < hi ? [n[0] + delta, n[1] + delta, ...n.slice(2)] : n));
    return withContent(track, clips, notes);
  }

  function shiftTrack(track, delta) {
    const first = Math.min(...track.clips.map(c => c.offset), ...track.notes.map(n => n[0]), Infinity);
    if (first === Infinity) return track;
    delta = Math.round(Math.max(-first, delta));
    return withContent(track, track.clips.map(c => Object.assign({}, c, { offset: c.offset + delta })),
      track.notes.map(n => [n[0] + delta, n[1] + delta, ...n.slice(2)]));
  }

  function paste(tracks, rows, left, right, clipboard) {
    tracks = tracks.slice();
    let targets = rows.slice();
    let sources = clipboard.lanes;
    if (sources.length === 1 && targets.length) {
      sources = targets.map(() => sources[0]);
    } else if (targets.length > 1 && targets.length !== sources.length) {
      throw new Error("Wähle eine Zielspur oder genauso viele Spuren wie beim Kopieren.");
    }
    if (targets.length === 1 && sources.length > 1) {
      targets = [];
      for (let i = rows[0]; i < Math.min(tracks.length, rows[0] + sources.length); i++) targets.push(i);
    }
    const filled = [];
    sources.forEach((source, n) => {
      let i = n < targets.length ? targets[n] : tracks.length;
      // Notes and recordings cannot share a track. Keep both on their own.
      if (i === tracks.length || Boolean(tracks[i].instrument) !== Boolean(source.instrument)) {
        i = tracks.length;
        tracks.push(sibling(tracks, source));
      }
      tracks[i] = left === right ? insert(tracks[i], left, source, clipboard, !(clipboard.rows || []).includes(i)) :
        splice(tracks[i], left, right, source, clipboard.length);
      filled.push(i);
    });
    return { tracks, rows: filled };
  }

  function trackEnd(t) {
    let end = 0;
    for (const c of t.clips) end = Math.max(end, clipEnd(c));
    for (const n of t.notes) end = Math.max(end, n[1]);
    return end;
  }

  function trackStart(t) {
    const first = Math.min(...t.clips.map(c => c.offset), ...t.notes.map(n => n[0]), Infinity);
    return first === Infinity ? 0 : first;
  }

  function duration(tracks) {
    return tracks.reduce((end, t) => Math.max(end, trackEnd(t)), 0);
  }

  /** The coarsest grid from 1/8 on that holds every note, as in Studioquelle/instrumente.py. */
  function finestGrid(notes, beat) {
    // Cutting can leave slivers of a note. They say nothing about the grid.
    const spans = notes.filter(n => n[1] - n[0] >= .04 * beat).map(n => [n[0] / beat, n[1] / beat]);
    if (!spans.length) return "1/8";
    const on = (at, steps, slack) => Math.abs(at - Math.round(at * steps) / steps) < slack;
    const shortest = spans.reduce((least, [a, b]) => Math.min(least, b - a), Infinity);
    // A note played a little short still belongs to its grid.
    const fine = [2, 4].find(steps => shortest * steps >= .6) || 8;
    let starts = spans.map(span => span[0]).filter(a => on(a, 8, .015) || on(a, 3, .015));
    // Freely moved clips lie on no grid. Then the length of the shortest note decides.
    if (2 * starts.length < spans.length) starts = [];
    // An end counts only right on a line. Other ends are just a matter of playing.
    const points = starts.concat(starts.length ? spans.map(span => span[1]).filter(b => on(b, 8, .004) || on(b, 3, .004)) : []);
    const straight = points.filter(q => on(q, 8, .015) && !on(q, 1, .015));
    if (shortest * 3 >= .6 && points.filter(q => !on(q, 8, .015)).length > straight.length) return "Triolen";
    return { 2: "1/8", 4: "1/16", 8: "1/32" }[[2, 4, 8].find(steps => steps >= fine && straight.every(q => on(q, steps, .015))) || 8];
  }

  /** Clip edges for snapping, sorted. */
  function edges(tracks) {
    const set = new Set();
    for (const t of tracks) {
      for (const c of t.clips) { set.add(c.offset); set.add(clipEnd(c)); }
    }
    return Array.from(set).sort((a, b) => a - b);
  }

  /** Keep every boundary on the grid of the new tempo. */
  function retime(notes, oldBpm, newBpm) {
    return notes.map(([s, e, ...rest]) => {
      const start = Math.round(s * oldBpm / newBpm);
      return [start, Math.max(start + 1, Math.round(e * oldBpm / newBpm)), ...rest];
    });
  }

  function sameContent(a, b) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      if (a[i] !== b[i] && JSON.stringify(a[i]) !== JSON.stringify(b[i])) return false;
    }
    return true;
  }

  function audible(tracks) {
    const solo = tracks.some(t => t.solo);
    return tracks.filter(t => (solo ? t.solo : !t.mute));
  }

  const api = {
    RATE, ROLES, LOW_SOUNDS, BASSES, MELODIES, DRUMS, EFFECTS, SOUNDS, OLD_SOUNDS, NEW_SOUNDS, ELECTRIC, PIANO, CUSTOM, SAMPLE_SECONDS, DEFAULT_TIMBRE, LOW, HIGH, uid, noteName, makeTrack, clipEnd,
    assetIds, detectRoot, prepareSample,
    section, noteSection, withCurve, clipCurve, copyRange, splice, drop, split, trim, moveClip, shiftTrack, paste, trackEnd,
    trackStart, duration, edges, finestGrid, retime, sameContent, audible, withContent, noteBlocks, retimeTrack, barOf,
  };
  root.SW = root.SW || {};
  root.SW.model = api;
  if (typeof module !== "undefined") module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
