"use strict";
// WAV, ZIP und das .songstudio-Format der Desktop-App. Alles läuft im Browser.
(function (root) {
  const M = root.SW ? root.SW.model : require("./model.js");
  const K = root.SW && root.SW.curve ? root.SW.curve : require("./kurve.js");
  const RATE = M.RATE;
  const PEAK = 512;

  /** An asset is immutable audio. Peaks hold the loudest sample of each 512-sample block. */
  function makeAsset(channels, id) {
    const length = channels[0].length;
    const peaks = channels.map(data => {
      const out = new Float32Array(Math.ceil(length / PEAK));
      for (let b = 0; b < out.length; b++) {
        let max = 0;
        const end = Math.min(length, (b + 1) * PEAK);
        for (let i = b * PEAK; i < end; i++) {
          const v = data[i] < 0 ? -data[i] : data[i];
          if (v > max) max = v;
        }
        out[b] = max;
      }
      return out;
    });
    return { id: id || M.uid("a"), channels, length, peaks };
  }

  // ---------- WAV ----------
  function encodeWav(channels, rate, format) {
    const float = format === "float";
    const bytes = float ? 4 : 3;
    const n = channels[0].length, count = channels.length;
    const size = n * count * bytes;
    const buffer = new ArrayBuffer(44 + size);
    const view = new DataView(buffer);
    const text = (at, s) => { for (let i = 0; i < s.length; i++) view.setUint8(at + i, s.charCodeAt(i)); };
    text(0, "RIFF"); view.setUint32(4, 36 + size, true); text(8, "WAVE");
    text(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, float ? 3 : 1, true);
    view.setUint16(22, count, true); view.setUint32(24, rate, true);
    view.setUint32(28, rate * count * bytes, true); view.setUint16(32, count * bytes, true);
    view.setUint16(34, bytes * 8, true); text(36, "data"); view.setUint32(40, size, true);
    let at = 44;
    if (float) {
      const out = new Float32Array(buffer, 44, n * count);
      for (let i = 0, k = 0; i < n; i++) for (let c = 0; c < count; c++) out[k++] = channels[c][i];
    } else {
      const out = new Uint8Array(buffer);
      for (let i = 0; i < n; i++) {
        for (let c = 0; c < count; c++) {
          const v = Math.max(-1, Math.min(1, channels[c][i]));
          const s = Math.round(v < 0 ? v * 8388608 : v * 8388607);
          out[at] = s & 255; out[at + 1] = (s >> 8) & 255; out[at + 2] = (s >> 16) & 255;
          at += 3;
        }
      }
    }
    return new Uint8Array(buffer);
  }

  /** Parse PCM 8/16/24/32 bit and IEEE float WAV. Returns null for other formats. */
  function parseWav(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const tag = at => String.fromCharCode(bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]);
    if (bytes.length < 12 || tag(0) !== "RIFF" || tag(8) !== "WAVE") return null;
    let at = 12, fmt = null, data = null;
    while (at + 8 <= bytes.length) {
      const id = tag(at);
      let size = view.getUint32(at + 4, true);
      if (id === "data" && (size === 0xffffffff || at + 8 + size > bytes.length)) size = bytes.length - at - 8;
      if (id === "fmt ") {
        let code = view.getUint16(at + 8, true);
        if (code === 0xfffe && size >= 26) code = view.getUint16(at + 32, true);
        fmt = { code, channels: view.getUint16(at + 10, true), rate: view.getUint32(at + 12, true), bits: view.getUint16(at + 22, true) };
      } else if (id === "data") {
        data = { at: at + 8, size };
      }
      at += 8 + size + (size & 1);
    }
    if (!fmt || !data || !(fmt.code === 1 || fmt.code === 3) || !fmt.channels) return null;
    const step = fmt.bits / 8, count = fmt.channels;
    const frames = Math.floor(data.size / (step * count));
    const channels = Array.from({ length: count }, () => new Float32Array(frames));
    let p = data.at;
    for (let i = 0; i < frames; i++) {
      for (let c = 0; c < count; c++, p += step) {
        let v;
        if (fmt.code === 3) v = step === 8 ? view.getFloat64(p, true) : view.getFloat32(p, true);
        else if (step === 2) v = view.getInt16(p, true) / 32768;
        else if (step === 3) v = ((bytes[p] | (bytes[p + 1] << 8) | (bytes[p + 2] << 16)) << 8 >> 8) / 8388608;
        else if (step === 4) v = view.getInt32(p, true) / 2147483648;
        else v = (bytes[p] - 128) / 128;
        channels[c][i] = v;
      }
    }
    return { rate: fmt.rate, channels };
  }

  // ---------- ZIP ----------
  const CRC = (() => {
    const table = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      table[n] = c >>> 0;
    }
    return table;
  })();

  function crc32(data) {
    let c = 0xffffffff;
    for (let i = 0; i < data.length; i++) c = CRC[(c ^ data[i]) & 255] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  }

  /** Uncompressed ZIP, like Python's ZipFile writes it. Returns a list of parts for a Blob. */
  function writeZip(files) {
    const parts = [], central = [];
    let offset = 0;
    const encoder = new TextEncoder();
    for (const file of files) {
      const name = encoder.encode(file.name);
      const crc = crc32(file.data);
      if (file.data.length >= 0xffffffff || offset >= 0xffffffff) throw new Error("Das Projekt ist zu groß für eine Datei.");
      const local = new DataView(new ArrayBuffer(30 + name.length));
      local.setUint32(0, 0x04034b50, true); local.setUint16(4, 20, true); local.setUint16(6, 0x0800, true);
      local.setUint16(8, 0, true); local.setUint16(10, 0, true); local.setUint16(12, 0x21, true);
      local.setUint32(14, crc, true); local.setUint32(18, file.data.length, true); local.setUint32(22, file.data.length, true);
      local.setUint16(26, name.length, true); local.setUint16(28, 0, true);
      new Uint8Array(local.buffer).set(name, 30);
      const entry = new DataView(new ArrayBuffer(46 + name.length));
      entry.setUint32(0, 0x02014b50, true); entry.setUint16(4, 20, true); entry.setUint16(6, 20, true);
      entry.setUint16(8, 0x0800, true); entry.setUint16(10, 0, true); entry.setUint16(12, 0, true); entry.setUint16(14, 0x21, true);
      entry.setUint32(16, crc, true); entry.setUint32(20, file.data.length, true); entry.setUint32(24, file.data.length, true);
      entry.setUint16(28, name.length, true); entry.setUint32(42, offset, true);
      new Uint8Array(entry.buffer).set(name, 46);
      parts.push(new Uint8Array(local.buffer), file.data);
      central.push(new Uint8Array(entry.buffer));
      offset += 30 + name.length + file.data.length;
    }
    const size = central.reduce((s, c) => s + c.length, 0);
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true); end.setUint16(8, files.length, true); end.setUint16(10, files.length, true);
    end.setUint32(12, size, true); end.setUint32(16, offset, true);
    return parts.concat(central, [new Uint8Array(end.buffer)]);
  }

  function readZip(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let eocd = -1;
    for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 65557); i--) {
      if (view.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) throw new Error("Die Datei ist kein Songstudio-Projekt.");
    let count = view.getUint16(eocd + 10, true);
    let start = view.getUint32(eocd + 16, true);
    if ((start === 0xffffffff || count === 0xffff) && eocd >= 20 && view.getUint32(eocd - 20, true) === 0x07064b50) {
      const record = Number(view.getBigUint64(eocd - 12, true));
      count = Number(view.getBigUint64(record + 32, true));
      start = Number(view.getBigUint64(record + 48, true));
    }
    const entries = new Map();
    const decoder = new TextDecoder();
    let at = start;
    for (let n = 0; n < count; n++) {
      if (view.getUint32(at, true) !== 0x02014b50) throw new Error("Das Projekt ist beschädigt.");
      const method = view.getUint16(at + 10, true);
      let packed = view.getUint32(at + 20, true), size = view.getUint32(at + 24, true);
      const nameLength = view.getUint16(at + 28, true), extraLength = view.getUint16(at + 30, true);
      const commentLength = view.getUint16(at + 32, true);
      let offset = view.getUint32(at + 42, true);
      const name = decoder.decode(bytes.subarray(at + 46, at + 46 + nameLength));
      let x = at + 46 + nameLength;
      const extraEnd = x + extraLength;
      while (x + 4 <= extraEnd) {
        const id = view.getUint16(x, true), length = view.getUint16(x + 2, true);
        if (id === 1) {
          let p = x + 4;
          if (size === 0xffffffff) { size = Number(view.getBigUint64(p, true)); p += 8; }
          if (packed === 0xffffffff) { packed = Number(view.getBigUint64(p, true)); p += 8; }
          if (offset === 0xffffffff) { offset = Number(view.getBigUint64(p, true)); }
        }
        x += 4 + length;
      }
      entries.set(name, { method, packed, size, offset });
      at = extraEnd + commentLength;
    }
    return entries;
  }

  async function unzip(bytes, entry) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const begin = entry.offset + 30 + view.getUint16(entry.offset + 26, true) + view.getUint16(entry.offset + 28, true);
    const raw = bytes.subarray(begin, begin + entry.packed);
    if (entry.method === 0) return raw;
    if (entry.method !== 8 || typeof DecompressionStream === "undefined") {
      throw new Error("Diese Projektdatei ist auf eine Art gepackt, die der Browser nicht lesen kann.");
    }
    const stream = new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }

  // ---------- .songstudio ----------
  const OWN = new Set(["name", "role", "gain", "mute", "solo", "channels", "instrument", "bpm", "timbre", "notes", "blocks", "clips",
    "file", "start", "stop", "offset", "extra_clips", "clip_name", "asset", "sample"]);

  /** decode(bytes) turns a non-WAV member into {rate, channels}; resample(data) brings it to 44,1 kHz. */
  async function loadSongstudio(buffer, resample) {
    const bytes = new Uint8Array(buffer);
    const entries = readZip(bytes);
    const manifestEntry = entries.get("projekt.json");
    if (!manifestEntry) throw new Error("In der Datei fehlt projekt.json. Ist es ein Songstudio-Projekt?");
    const manifest = JSON.parse(new TextDecoder().decode(await unzip(bytes, manifestEntry)));
    if (![1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14].includes(manifest.version)) throw new Error("Diese Projektversion wird nicht unterstützt.");
    const assets = new Map(), byFile = new Map(), tracks = [];
    async function member(file) {
      if (!byFile.has(file)) {
        const found = entries.get(file);
        if (!found) throw new Error("Im Projekt fehlt die Audiodatei " + file + ".");
        let audio = parseWav(await unzip(bytes, found));
        if (!audio) throw new Error("Die Audiodatei " + file + " kann nicht gelesen werden.");
        if (audio.rate !== RATE) audio = { rate: RATE, channels: await resample(audio) };
        const asset = makeAsset(audio.channels);
        assets.set(asset.id, asset);
        byFile.set(file, asset);
      }
      return byFile.get(file);
    }
    for (const entry of manifest.tracks) {
      const parts = manifest.version >= 3 ? entry.clips || [] :
        [{ file: entry.file, start: entry.start || 0, stop: entry.stop, offset: entry.offset || 0 }];
      const clips = [];
      for (const part of parts) {
        const asset = await member(part.file);
        const clip = M.clipCurve({ asset: asset.id, start: part.start, stop: part.stop, offset: part.offset, name: String(part.name || "") },
          part.curve == null ? [] : K.checked(part.curve));
        if (![clip.start, clip.stop, clip.offset].every(Number.isInteger) || clip.start < 0 || clip.stop <= clip.start ||
            clip.stop > asset.length || clip.offset < (clips.length ? M.clipEnd(clips[clips.length - 1]) : 0)) {
          throw new Error("Ungültige Clipposition im Projekt.");
        }
        clips.push(clip);
      }
      const extra = {};
      for (const key of Object.keys(entry)) if (!OWN.has(key)) extra[key] = entry[key];
      const instrument = entry.instrument || "";
      if (!M.ROLES.includes(entry.role)) throw new Error("Ungültige Spurdaten im Projekt.");
      const notes = instrument ? (entry.notes || []).map(n => M.withCurve(n.slice(0, 4).map(Math.round), n[4] == null ? [] : K.checked(n[4]))) : [];
      let channels = entry.channels === 2 ? 2 : 1;
      for (const c of clips) channels = Math.max(channels, assets.get(c.asset).channels.length);
      const blocks = instrument && Array.isArray(entry.blocks) ? entry.blocks : [];
      if (blocks.some(b => !Array.isArray(b) || b.length < 2 || b.length > 3 || !b.slice(0, 2).every(Number.isInteger) || b[0] < 0 || b[1] <= b[0])) {
        throw new Error("Ungültige Notenclips im Projekt.");
      }
      let sample = null;
      if (entry.sample != null) {
        const s = entry.sample;
        const cents = s.cents == null ? 0 : s.cents;
        if (typeof s !== "object" || typeof s.file !== "string" || !Number.isInteger(s.root) || s.root < M.LOW || s.root > M.HIGH ||
            !Number.isInteger(cents) || Math.abs(cents) > 50) throw new Error("Ungültiger eigener Klang im Projekt.");
        sample = { asset: (await member(s.file)).id, root: s.root, cents, name: String(s.name || "").slice(0, 80) };
      }
      if (instrument === M.CUSTOM && !sample) throw new Error("Ungültiger eigener Klang im Projekt.");
      const track = M.makeTrack({
        name: String(entry.name || "Spur"), role: entry.role, gain: Number(entry.gain) || 0,
        // Up to 0.8.4 both buttons could be on.
        mute: Boolean(entry.mute && (!entry.solo || entry.role === "Melodievorlage")), solo: Boolean(entry.solo), channels: Math.min(2, channels),
        clips: instrument ? [] : clips, instrument, bpm: Number(entry.bpm) || 120,
        timbre: Array.isArray(entry.timbre) ? entry.timbre.slice(0, 3) : M.DEFAULT_TIMBRE.slice(), notes, extra, sample,
      });
      const frames = blocks.map(([lo, hi, curve]) =>
        M.clipCurve({ asset: null, start: 0, stop: hi - lo, offset: lo, name: "" }, curve == null ? [] : K.checked(curve)));
      tracks.push(instrument ? M.withContent(track, frames, notes) : track);
    }
    return { tracks, assets };
  }

  function saveSongstudio(tracks, assets) {
    const files = [], members = new Map(), sounds = new Map(), entries = [];
    for (const t of tracks) {
      const entry = Object.assign({}, t.extra, { name: t.name, role: t.role, gain: t.gain, mute: t.mute, solo: t.solo, channels: t.channels });
      entry.clips = [];
      if (t.instrument) {
        Object.assign(entry, { instrument: t.instrument, bpm: t.bpm, timbre: t.timbre, notes: t.notes });
        // Moved or split note clips need Songstudio 0.5.5. Untouched ones stay readable for 0.5.0.
        const blocks = t.clips.map(c => [c.offset, M.clipEnd(c), ...(c.curve ? [c.curve] : [])]);
        if (JSON.stringify(blocks) !== JSON.stringify(M.noteBlocks(t.notes, [], M.barOf(t)))) entry.blocks = blocks;
        if (t.instrument === M.CUSTOM && t.sample) {
          // Imported sounds need Songstudio 0.6.0.
          if (!sounds.has(t.sample.asset)) sounds.set(t.sample.asset, "klaenge/" + sounds.size + ".wav");
          entry.sample = { file: sounds.get(t.sample.asset), root: t.sample.root, cents: t.sample.cents || 0, name: t.sample.name || "" };
        }
      } else {
        for (const c of t.clips) {
          if (!members.has(c.asset)) members.set(c.asset, "spuren/" + members.size + ".wav");
          entry.clips.push({ file: members.get(c.asset), start: c.start, stop: c.stop, offset: c.offset, name: c.name || "", ...(c.curve ? { curve: c.curve } : {}) });
        }
      }
      entries.push(entry);
    }
    for (const [id, member] of [...members, ...sounds]) {
      const asset = assets.get(id);
      files.push({ name: member, data: encodeWav(asset.channels, RATE, "float") });
    }
    // The horns, drums and slides are unknown to desktop 0.6.1 and older.
    // Volume curves are unknown to 0.7.0 and older.
    // The electric guitars are unknown to 0.8.2 and older.
    // The piano is unknown to 0.8.5 and older.
    // Volume curves over whole note clips are unknown to 0.8.11 and older.
    const shaded = tracks.some(t => t.instrument && t.clips.some(c => c.curve));
    const version = shaded ? 14 : tracks.some(t => M.PIANO.includes(t.instrument)) ? 13 : tracks.some(t => M.ELECTRIC.includes(t.instrument)) ? 12 : tracks.some(t => t.notes.some(n => n[4]) || t.clips.some(c => c.curve)) ? 11 : tracks.some(t => M.NEW_SOUNDS.includes(t.instrument)) ? 10 : sounds.size ? 9 : entries.some(e => e.blocks) ? 8 : tracks.some(t => t.instrument) ? 7 : 5;
    files.push({ name: "projekt.json", data: new TextEncoder().encode(JSON.stringify({ version, tracks: entries })) });
    return writeZip(files);
  }

  const api = { makeAsset, encodeWav, parseWav, crc32, writeZip, readZip, unzip, loadSongstudio, saveSongstudio, PEAK };
  if (root.SW) root.SW.files = api;
  if (typeof module !== "undefined") module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
