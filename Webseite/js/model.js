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
  function noteClip(lo, hi, curve = null) {
    return clipCurve({ asset: null, start: 0, stop: hi - lo, offset: lo, name: "" }, curve);
  }

  function withContent(track, clips, notes) {
    if (!track.instrument) return Object.assign({}, track, { clips: clips.slice().sort(byOffset), notes: [] });
    notes = notes.slice().sort(byStart);
    const blocks = noteBlocks(notes, clips.map(c => [c.offset, clipEnd(c)]), barOf(track));
    // A clip never changes its start here, so its volume curve finds it again.
    const curves = new Map(clips.map(c => [c.offset, c.curve]));
    return Object.assign({}, track, { clips: blocks.map(([lo, hi]) => noteClip(lo, hi, curves.get(lo))), notes });
  }

  /** Change the tempo of a note track. Notes and clip edges keep their beat. */
  function retimeTrack(track, bpm) {
    const ratio = track.bpm / bpm;
    const clips = track.clips.map(c => noteClip(Math.round(c.offset * ratio), Math.round(clipEnd(c) * ratio), c.curve));
    return withContent(Object.assign({}, track, { bpm }), clips, retime(track.notes, track.bpm, bpm));
  }

  function lane(track, left, right, shift) {
    return withContent(track, section(track.clips, left, right, shift), noteSection(track.notes, left, right, shift));
  }

  // A selection consists of parts: [row, start, end]. They can lie on any tracks.

  /** Both selections together. Parts of one row that overlap become one. */
  function add(parts, extra) {
    const out = [];
    for (const [row, lo, hi] of parts.concat(extra).sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2])) {
      const last = out[out.length - 1];
      if (last && last[0] === row && (lo < last[2] || lo === last[1])) last[2] = Math.max(last[2], hi);
      else out.push([row, lo, hi]);
    }
    return out;
  }

  /** The selection without one part. */
  function remove(parts, [row, lo, hi]) {
    const out = [];
    for (const part of parts) {
      const [i, a, b] = part;
      if (i !== row || b <= lo || hi <= a) { out.push(part); continue; }
      if (a < lo) out.push([i, a, lo]);
      if (hi < b) out.push([i, hi, b]);
    }
    return out;
  }

  /** Whether all of a part is marked. */
  const holds = (parts, [row, lo, hi]) => parts.some(p => p[0] === row && p[1] <= lo && hi <= p[2]);

  function shift(track, delta) {
    return withContent(track, track.clips.map(c => Object.assign({}, c, { offset: c.offset + delta })),
      track.notes.map(n => [n[0] + delta, n[1] + delta, ...n.slice(2)]));
  }

  const rowsOf = parts => Array.from(new Set(parts.map(p => p[0]))).sort((a, b) => a - b);

  const hull = parts => (parts.length ? [Math.min(...parts.map(p => p[1])), Math.max(...parts.map(p => p[2]))] : null);

  /** Copied lanes from start on, the rows they come from, and the copied places counted from start. */
  function grab(tracks, parts) {
    const [start, end] = hull(parts), rows = rowsOf(parts);
    const lanes = rows.map(row => {
      const own = parts.filter(p => p[0] === row), t = tracks[row];
      return withContent(t, own.flatMap(p => section(t.clips, p[1], p[2], -start)), own.flatMap(p => noteSection(t.notes, p[1], p[2], -start)));
    });
    return { length: end - start, lanes, start, rows, parts: parts.map(p => [rows.indexOf(p[0]), p[1] - start, p[2] - start]) };
  }

  function copyRange(tracks, rows, left, right) {
    return grab(tracks, rows.map(row => [row, left, right]));
  }

  /** Remove the parts. Everything behind them stays in place, or moves up with close. */
  function clear(tracks, parts, close = false) {
    tracks = tracks.slice();
    for (const [row, lo, hi] of parts.slice().sort((a, b) => b[1] - a[1])) {
      tracks[row] = splice(tracks[row], lo, hi, null, close ? 0 : hi - lo);
    }
    return tracks;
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

  /** Put clips on a track. Notes that meet others there join them in one clip. */
  function join(track, at, source) {
    const clips = source.clips.map(c => Object.assign({}, c, { offset: c.offset + at }));
    const shifted = source.notes.map(n => [n[0] + at, n[1] + at, ...n.slice(2)]);
    if (clips.every(c => free(track, c.offset, clipEnd(c)))) return withContent(track, track.clips.concat(clips), track.notes.concat(shifted));
    if (!track.instrument) throw new Error("Hier liegt schon eine Aufnahme.");
    const blocks = [];
    for (const c of track.clips.concat(clips).sort(byOffset)) {
      const last = blocks[blocks.length - 1];
      if (last && c.offset < last[1]) last[1] = Math.max(last[1], clipEnd(c));
      else blocks.push([c.offset, clipEnd(c)]);
    }
    const known = new Set(track.notes.map(n => JSON.stringify(n)));
    return withContent(track, blocks.map(([lo, hi]) => noteClip(lo, hi, joinedCurve(track.clips, clips, lo, hi))), track.notes.concat(shifted.filter(n => !known.has(JSON.stringify(n)))));
  }

  /** The volume curve of a clip that note clips merged into: of one that was as long, or that was there first. */
  function joinedCurve(own, added, left, right) {
    const whole = own.concat(added).find(c => c.offset === left && clipEnd(c) === right);
    return (whole || own.find(c => c.curve && left <= c.offset && c.offset < right) || {}).curve;
  }

  /** The nearest place where recordings do not lie on others, with notes for notes too. */
  function room(tracks, clipboard, at, targets, notes = false, forward = false) {
    const taken = [];
    clipboard.lanes.forEach((lane, n) => {
      const track = tracks[targets[n]];
      if (!track || lane.instrument && !notes) return;
      for (const c of lane.clips) for (const other of track.clips) taken.push([other.offset - clipEnd(c), clipEnd(other) - c.offset]);
    });
    const gaps = [];
    for (const [lo, hi] of taken.sort((a, b) => a[0] - b[0])) {
      const last = gaps[gaps.length - 1];
      if (last && lo < last[1]) last[1] = Math.max(last[1], hi);
      else gaps.push([lo, hi]);
    }
    for (const [lo, hi] of gaps) if (lo < at && at < hi) return forward || lo < 0 || hi - at <= at - lo ? hi : lo;
    return at;
  }

  /** An empty track with the sound of the source. */
  function sibling(tracks, source) {
    const names = new Set(tracks.map(t => t.name)), base = source.name.replace(/ \(Kopie( \d+)?\)$/, "");
    let name = base + " (Kopie)";
    for (let k = 2; names.has(name); k++) name = `${base} (Kopie ${k})`;
    return Object.assign({}, source, { id: uid("t"), name, clips: [], notes: [], solo: false });
  }

  /** Put every lane on its row. Rows behind the last track become new tracks. */
  function put(tracks, clipboard, at, targets) {
    tracks = tracks.slice();
    const filled = clipboard.lanes.map((source, n) => {
      let row = targets[n];
      if (row >= tracks.length) {
        row = tracks.length;
        tracks.push(sibling(tracks, source));
      }
      tracks[row] = join(tracks[row], at, source);
      return row;
    });
    return { tracks, parts: clipboard.parts.map(([n, lo, hi]) => [filled[n], at + lo, at + hi]) };
  }

  const fits = (track, source) => Boolean(track.instrument) === Boolean(source.instrument);

  /**
   * Move or copy the parts: the first starts at the frame at, all go down by some rows.
   * Everything else stays in place. Returns the tracks and the parts at their new places.
   */
  function move(tracks, parts, at, down, copy = false) {
    const clipboard = grab(tracks, parts), base = copy ? tracks : clear(tracks, parts);
    const targets = clipboard.rows.map(row => row + down);
    clipboard.lanes.forEach((source, n) => {
      if (targets[n] < base.length && !fits(base[targets[n]], source)) {
        throw new Error(source.instrument ? "Noten passen nur auf Notenspuren." : "Aufnahmen passen nur auf Audiospuren.");
      }
    });
    return put(base, clipboard, room(base, clipboard, at, targets), targets);
  }

  const OVERLAP = 441;  // 10 ms: rounded or slightly held notes do not count as sounding on

  function split(track, positions) {
    if (track.instrument) {
      // What reaches a few samples over a cut would become a note of its own.
      const tidy = n => positions.reduce(([a, b, ...rest], at) => (a < at && at < b && b - a > 2 * OVERLAP ?
        b - at <= OVERLAP ? [a, at, ...rest] : at - a <= OVERLAP ? [at, b, ...rest] : [a, b, ...rest] : [a, b, ...rest]), n);
      track = withContent(track, track.clips, track.notes.map(tidy));
    }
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

  /**
   * Where a volume curve for the marked spans runs: [start, end, curve] in the clips they touch.
   * An edge never cuts a note. It moves out to where none sounds, or to the end of the clip.
   */
  function places(track, spans) {
    const out = [];
    for (const c of track.clips) {
      const found = [], left = c.offset, right = clipEnd(c), length = right - left;
      const notes = track.notes.filter(n => left <= n[0] && n[0] < right);
      for (let [lo, hi] of spans.slice().sort((a, b) => a[0] - b[0])) {
        lo = Math.max(lo, left); hi = Math.min(hi, right);
        if (lo >= hi) continue;
        if (track.instrument) {
          [lo, hi] = [lo, hi].map(at => {
            const near = notes.map(n => n[0]).reduce((a, b) => (Math.abs(b - at) < Math.abs(a - at) ? b : a), Infinity);
            return Math.abs(near - at) <= OVERLAP ? near : at;
          });
          for (const n of notes.slice().sort((a, b) => b[1] - a[1])) if (n[0] < lo && lo < n[1] - OVERLAP) lo = n[0];
          for (const n of notes.slice().sort(byStart)) if (n[0] < hi && hi < n[1] - OVERLAP) hi = n[1];
          if (!notes.some(n => n[0] < lo)) lo = left;
          if (!notes.some(n => n[0] >= hi)) hi = right;
          if (!notes.some(n => lo <= n[0] && n[0] < hi)) continue;
        }
        const last = found[found.length - 1];
        if (last && lo < last[1]) { last[0] = Math.min(last[0], lo); last[1] = Math.max(last[1], hi); }
        else found.push([lo, hi]);
      }
      for (const [lo, hi] of found) out.push([lo, hi, K.section(c.curve, (lo - left) / length, (hi - left) / length)]);
    }
    return out;
  }

  /** Give the places from places() a volume curve. The rest of their clips becomes clips of its own. */
  function shade(track, spots, curve) {
    const cut = split(track, spots.flatMap(([lo, hi]) => [lo, hi]));
    return Object.assign({}, cut, { clips: cut.clips.map(c => (spots.some(([lo, hi]) => lo <= c.offset && c.offset < hi) ? clipCurve(c, curve) : c)) });
  }

  /** Copied notes at another tempo. Recordings stay as long as they are. */
  function atTempo(clipboard, bpm) {
    const first = clipboard.lanes.find(t => t.instrument);
    if (!first || first.bpm === bpm) return clipboard;
    const only = clipboard.lanes.every(t => t.instrument), scale = v => (only ? Math.round(v * first.bpm / bpm) : v);
    return Object.assign({}, clipboard, { length: scale(clipboard.length), start: scale(clipboard.start),
      lanes: clipboard.lanes.map(t => (t.instrument ? retimeTrack(t, bpm) : t)),
      parts: clipboard.parts && clipboard.parts.map(([n, lo, hi]) => [n, scale(lo), scale(hi)]) });
  }

  function trim(track, left, right) {
    return lane(track, left, right, 0);
  }

  /**
   * Insert at left and replace what is marked up to right. Nothing behind it moves.
   * Recordings go to the next gap if there is no room, with gap notes do so as well.
   * Returns the tracks and the parts that were filled.
   */
  function paste(tracks, rows, left, right, clipboard, gap = false) {
    let targets = rows.slice();
    const places = clipboard.parts || clipboard.lanes.map((_, n) => [n, 0, clipboard.length]);
    clipboard = Object.assign({}, clipboard, { parts: places });
    if (clipboard.lanes.length === 1 && targets.length) {
      clipboard.lanes = targets.map(() => clipboard.lanes[0]);
      clipboard.parts = targets.flatMap((_, n) => places.map(p => [n, p[1], p[2]]));
    } else if (targets.length && targets.length !== clipboard.lanes.length) {
      // The first track is the target, the others keep their distance to it.
      targets = clipboard.rows.map(row => targets[0] + row - clipboard.rows[0]);
    }
    let fresh = tracks.length;
    targets = clipboard.lanes.map((source, n) => {
      const row = targets[n];
      // Notes and recordings cannot share a track. They get a new one.
      return row == null || row >= tracks.length || !fits(tracks[row], source) ? fresh++ : row;
    });
    if (left < right) {
      // Only replace what is marked if everything has room there.
      const cleared = clear(tracks, targets.filter(row => row < tracks.length).map(row => [row, left, right]));
      if (room(cleared, clipboard, left, targets) === left) tracks = cleared;
    }
    return put(tracks, clipboard, room(tracks, clipboard, left, targets, gap, true), targets);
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
    const on = (at, steps, slack = .015) => Math.abs(at - Math.round(at * steps) / steps) < slack;
    const shortest = spans.reduce((least, [a, b]) => Math.min(least, b - a), Infinity);
    const fine = [2, 4].find(steps => shortest * steps >= .6) || 8;
    let starts = spans.map(span => span[0]).filter(a => on(a, 8) || on(a, 3)), ends = spans.map(span => span[1]);
    // Freely moved clips lie on no grid. Then only the lengths count.
    if (2 * starts.length < spans.length) { starts = []; ends = spans.map(([a, b]) => b - a); }
    const points = starts.concat(starts.length ? ends.filter(b => on(b, 8, .004) || on(b, 3, .004)) : []);
    if (shortest * 3 >= .6 && points.filter(q => !on(q, 8)).length > points.filter(q => on(q, 8) && !on(q, 1)).length) return "Triolen";
    // Few ends lie right on a line. A note that ends closer to a thirty-second needs that grid.
    const edges = starts.filter(q => on(q, 8)).concat(ends.filter(b => on(b, 8) || !on(b, 3, .004)));
    return { 2: "1/8", 4: "1/16" }[[2, 4].find(steps => steps >= fine && edges.every(q => on(q, steps, .056)))] || "1/32";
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
    section, noteSection, withCurve, clipCurve, add, remove, holds, rowsOf, hull, grab, copyRange, clear, splice, shift, move, split, trim, paste, places, shade, sibling, atTempo, trackEnd,
    trackStart, duration, edges, finestGrid, retime, sameContent, audible, withContent, noteBlocks, retimeTrack, barOf,
  };
  root.SW = root.SW || {};
  root.SW.model = api;
  if (typeof module !== "undefined") module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
