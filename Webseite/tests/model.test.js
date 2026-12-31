"use strict";
// node --test Webseite/tests/model.test.js
const test = require("node:test");
const assert = require("node:assert");
const M = require("../js/model.js");
const F = require("../js/files.js");

const clip = (asset, start, stop, offset) => ({ asset, start, stop, offset, name: "" });
const audio = clips => M.makeTrack({ name: "A", clips });
const notes = list => M.makeTrack({ name: "N", instrument: "Bass", notes: list });

test("section cuts clips at the range and shifts them", () => {
  const out = M.section([clip("a", 0, 100, 50)], 80, 120, -80);
  assert.deepStrictEqual(out, [clip("a", 30, 70, 0)]);
});

test("delete closes the gap, gap keeps later clips in place", () => {
  const t = audio([clip("a", 0, 100, 0), clip("b", 0, 50, 200)]);
  const closed = M.splice(t, 50, 100, null, 0);
  assert.deepStrictEqual(closed.clips.map(c => [c.asset, c.offset, c.start, c.stop]), [["a", 0, 0, 50], ["b", 150, 0, 50]]);
  const gap = M.splice(t, 50, 100, null, 50);
  assert.deepStrictEqual(gap.clips.map(c => [c.asset, c.offset]), [["a", 0], ["b", 200]]);
});

test("copy and paste inserts behind the target", () => {
  const t = audio([clip("a", 0, 100, 0)]);
  const board = M.copyRange([t], [0], 10, 30);
  assert.strictEqual(board.length, 20);
  const { tracks, parts } = M.paste([t], [0], 100, 100, board);
  assert.deepStrictEqual(parts, [[0, 100, 120]]);
  assert.deepStrictEqual(tracks[0].clips.map(c => [c.offset, c.start, c.stop]), [[0, 0, 100], [100, 10, 30]]);
});

test("the grid follows the shortest note", () => {
  const beat = 22050, grid = (...list) => M.finestGrid(list.map(([at, length]) => [Math.round(at * beat), Math.round((at + length) * beat), 60, 96]), beat);
  assert.strictEqual(M.finestGrid([], beat), "1/8");
  assert.strictEqual(grid([0, 1], [1, .5]), "1/8");
  assert.strictEqual(grid([0, 1], [1.25, .5]), "1/16");
  assert.strictEqual(grid([0, 1], [1, .25]), "1/16");
  assert.strictEqual(grid([0, .125]), "1/32");
  assert.strictEqual(grid([0, 1 / 3], [1 / 3, 1 / 3]), "Triolen");
  assert.strictEqual(grid([.09, .25], [1.59, 1]), "1/16");
  assert.strictEqual(grid([0, 1], [1, .375]), "1/32");
  assert.strictEqual(grid([0, 1], [1.125, 1]), "1/32");
  assert.strictEqual(grid([0, 1], [1.125, .5], [2.06, .5]), "1/32");
  assert.strictEqual(grid([0, 1], [1, .625]), "1/32");
  assert.strictEqual(grid([0, 1], [1, .425]), "1/32");
  assert.strictEqual(grid([0, 1.4], [2, 1]), "1/32");
  assert.strictEqual(grid([.09, .625], [1.59, 1]), "1/32");
  assert.strictEqual(grid([0, .7], [1, 1]), "1/16");
  assert.strictEqual(grid([0, .45], [1, .96], [2, .002]), "1/8");
});

test("notes and recordings never share a track", () => {
  const a = audio([clip("a", 0, 100, 0)]), n = notes([[0, 50, 40, 96]]);
  const board = M.copyRange([a, n], [1], 0, 50);
  const { tracks, parts } = M.paste([a, n], [0], 0, 0, board);
  assert.strictEqual(tracks.length, 3);
  assert.deepStrictEqual(parts, [[2, 0, 50]]);
  assert.strictEqual(tracks[2].instrument, "Bass");
  assert.deepStrictEqual(tracks[2].notes, [[0, 50, 40, 96]]);
  assert.deepStrictEqual(tracks[0].clips, a.clips);
});

test("split cuts clips and notes", () => {
  const t = M.split(audio([clip("a", 0, 100, 0)]), [40]);
  assert.deepStrictEqual(t.clips.map(c => [c.offset, c.start, c.stop]), [[0, 0, 40], [40, 40, 100]]);
  const n = M.split(notes([[0, 100, 40, 96]]), [40]);
  assert.deepStrictEqual(n.notes, [[0, 40, 40, 96], [40, 100, 40, 96]]);
});

test("clips move past each other and take the nearest gap", () => {
  const t = audio([clip("a", 0, 100, 0), clip("b", 0, 100, 300)]);
  const move = (part, at) => M.move([t], [part], at, 0).tracks[0].clips.map(c => [c.asset, c.offset]);
  assert.deepStrictEqual(move([0, 0, 100], 1000), [["b", 300], ["a", 1000]]);
  assert.deepStrictEqual(move([0, 0, 100], 250), [["a", 200], ["b", 300]]);
  assert.deepStrictEqual(move([0, 0, 100], 360), [["b", 300], ["a", 400]]);
  assert.deepStrictEqual(move([0, 300, 400], 10), [["a", 0], ["b", 100]]);
  // A recording pasted where one lies goes to the next gap. Nothing is pushed away.
  const { tracks, parts } = M.paste([t], [0], 50, 50, M.copyRange([t], [0], 0, 100));
  assert.deepStrictEqual([tracks[0].clips.map(c => c.offset), parts], [[0, 100, 300], [[0, 100, 200]]]);
});

test("parts on several tracks belong together", () => {
  const a = audio([clip("a", 0, 100, 0)]), b = audio([clip("b", 0, 50, 200)]);
  const parts = M.add([[1, 200, 250]], [[0, 0, 100]]);
  assert.deepStrictEqual(parts, [[0, 0, 100], [1, 200, 250]]);
  assert.deepStrictEqual(M.remove(parts, [0, 0, 100]), [[1, 200, 250]]);
  assert.deepStrictEqual(M.remove(parts, [0, 40, 60]), [[0, 0, 40], [0, 60, 100], [1, 200, 250]]);
  const moved = M.move([a, b], parts, 30, 1);
  assert.deepStrictEqual(moved.tracks.map(t => t.clips.map(c => c.offset)), [[], [30], [230]]);
  assert.deepStrictEqual(moved.parts, [[1, 30, 130], [2, 230, 280]]);
  const copied = M.move([a, b], parts, 400, 0, true);
  assert.deepStrictEqual(copied.tracks.map(t => t.clips.map(c => c.offset)), [[0, 400], [200, 600]]);
  assert.deepStrictEqual(M.clear([a, b], [parts[0]]).map(t => t.clips.length), [0, 1]);
});

test("paste keeps the distance of several tracks", () => {
  const a = audio([clip("a", 0, 100, 0)]), b = audio([clip("b", 0, 100, 0)]), c = audio([]);
  const board = M.copyRange([a, b], [0, 1], 0, 10);
  const { tracks } = M.paste([a, b, c], [1, 2], 300, 300, board);
  assert.deepStrictEqual(tracks.map(t => t.clips.map(k => k.offset)), [[0], [0, 300], [300]]);
  assert.strictEqual(M.paste([a, b, c], [2], 0, 0, board).tracks.length, 4);
});

test("retime keeps notes on the new grid", () => {
  assert.deepStrictEqual(M.retime([[22050, 44100, 60, 96]], 120, 60), [[44100, 88200, 60, 96]]);
});

test("WAV round trip in 24 bit and float", () => {
  const left = Float32Array.from({ length: 300 }, (_, i) => Math.sin(i / 7) * .8);
  const right = Float32Array.from(left, v => -v);
  for (const format of ["pcm24", "float"]) {
    const parsed = F.parseWav(F.encodeWav([left, right], 44100, format));
    assert.strictEqual(parsed.rate, 44100);
    assert.strictEqual(parsed.channels.length, 2);
    for (let i = 0; i < 300; i++) assert.ok(Math.abs(parsed.channels[1][i] - right[i]) < 2e-6);
  }
});

test("songstudio round trip keeps clips, notes and desktop fields", async () => {
  const asset = F.makeAsset([Float32Array.from({ length: 1000 }, (_, i) => (i % 100) / 100)]);
  const assets = new Map([[asset.id, asset]]);
  const vocal = M.makeTrack({ name: "Stimme", role: "Gesang", gain: -3, clips: [clip(asset.id, 100, 600, 2000)], extra: { strength: 76, hall: 30 } });
  const bass = M.makeTrack({ name: "Bass 1", role: "Keyboard", channels: 2, instrument: "808", bpm: 96, notes: [[0, 22050, 36, 96]] });
  const parts = F.saveSongstudio([vocal, bass], assets);
  const bytes = Buffer.concat(parts.map(p => Buffer.from(p.buffer, p.byteOffset, p.byteLength)));
  const loaded = await F.loadSongstudio(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length), () => assert.fail());
  const [v, b] = loaded.tracks;
  assert.strictEqual(v.name, "Stimme");
  assert.strictEqual(v.gain, -3);
  assert.deepStrictEqual(v.extra, { strength: 76, hall: 30 });
  assert.deepStrictEqual([v.clips[0].start, v.clips[0].stop, v.clips[0].offset], [100, 600, 2000]);
  const back = loaded.assets.get(v.clips[0].asset);
  assert.strictEqual(back.length, 1000);
  assert.ok(Math.abs(back.channels[0][555] - asset.channels[0][555]) < 1e-7);
  assert.strictEqual(b.instrument, "808");
  assert.strictEqual(b.bpm, 96);
  assert.deepStrictEqual(b.notes, [[0, 22050, 36, 96]]);
});

test("note clips split, move, grow and save like audio clips", async () => {
  const bar = 2 * M.RATE, R = M.RATE;
  const edges = t => t.clips.map(c => [c.offset, M.clipEnd(c)]);
  const t = M.withContent(notes([]), [], [[0, R, 60, 96], [R, bar, 62, 96], [3 * bar, 3 * bar + R, 64, 96]]);
  // A gap of a whole bar separates two clips. Each clip spans whole bars.
  assert.deepStrictEqual(edges(t), [[0, bar], [3 * bar, 4 * bar]]);
  const split = M.split(t, [R]);
  assert.deepStrictEqual(edges(split), [[0, R], [R, bar], [3 * bar, 4 * bar]]);
  const moved = M.move([split], [[0, R, bar]], 2 * bar, 0).tracks[0];
  assert.deepStrictEqual(edges(moved), [[0, R], [2 * bar, 2 * bar + R], [3 * bar, 4 * bar]]);
  assert.deepStrictEqual(moved.notes.map(n => n[0]), [0, 2 * bar, 3 * bar]);
  // Roll edits: a note grows its clip, a loose note gets its own bar, an emptied clip goes.
  const edited = M.withContent(moved, moved.clips, [[0, R + 100, 60, 96], [2 * bar, 2 * bar + R, 62, 96],
    [3 * bar, 3 * bar + R, 64, 96], [5 * bar + 10, 5 * bar + R, 67, 96]]);
  assert.deepStrictEqual(edges(edited), [[0, R + 100], [2 * bar, 2 * bar + R], [3 * bar, 4 * bar], [5 * bar, 6 * bar]]);
  assert.strictEqual(M.withContent(edited, edited.clips, edited.notes.slice(1)).clips.length, 3);
  const joined = M.withContent(edited, edited.clips, edited.notes.concat([[2 * bar + 100, 3 * bar + 100, 70, 96]]));
  assert.deepStrictEqual(edges(joined)[1], [2 * bar, 4 * bar]);
  const slow = M.retimeTrack(moved, 60);
  assert.deepStrictEqual(edges(slow), [[0, bar], [4 * bar, 5 * bar], [6 * bar, 8 * bar]]);
  assert.deepStrictEqual(slow.notes[1], [4 * bar, 5 * bar, 62, 96]);
  // Copy and paste behind itself keeps two clips, like audio.
  const board = M.copyRange([t], [0], 0, bar);
  const pasted = M.paste([t], [0], bar, bar, board).tracks[0];
  assert.deepStrictEqual(edges(pasted).slice(0, 2), [[0, bar], [bar, 2 * bar]]);
  // Only moved or split clips are written, as version 8. Desktop 0.5.0 still reads the rest.
  for (const [track, version] of [[t, 7], [moved, 8]]) {
    const parts = F.saveSongstudio([track], new Map());
    const bytes = Buffer.concat(parts.map(p => Buffer.from(p.buffer, p.byteOffset, p.byteLength)));
    const loaded = await F.loadSongstudio(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length), () => assert.fail());
    assert.deepStrictEqual(edges(loaded.tracks[0]), edges(track));
    assert.deepStrictEqual(loaded.tracks[0].notes, track.notes);
    assert.deepStrictEqual(loaded.tracks[0].extra, {});
    const json = JSON.parse(Buffer.from(F.readZip(bytes).get("projekt.json") ? await F.unzip(bytes, F.readZip(bytes).get("projekt.json")) : []).toString());
    assert.strictEqual(json.version, version);
  }
});

test("own sound is trimmed, tuned and saved as version 9", async () => {
  const R = M.RATE, hz = 220 * Math.pow(2, 30 / 1200);
  const raw = new Float32Array(2000 + R * .6 + 9000);
  for (let i = 0; i < R * .6; i++) raw[2000 + i] = Math.sin(2 * Math.PI * hz * i / R) * Math.exp(-3 * i / R);
  const prepared = M.prepareSample([raw, raw.map(x => x / 2)]);
  assert.deepStrictEqual([prepared.root, prepared.cents >= 25 && prepared.cents <= 35], [57, true]);
  assert.ok(prepared.channels[0].length < raw.length - 9000);
  assert.ok(Math.abs(Math.max(...prepared.channels[0].map(Math.abs)) - .7) < 1e-3);
  assert.throws(() => M.prepareSample([new Float32Array(R)]), /stumm/);
  let seed = 7;
  const noise = new Float32Array(R / 4).map(() => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x3fffffff - 1; });
  assert.strictEqual(M.prepareSample([noise]).root, 60);

  const asset = F.makeAsset(prepared.channels);
  const sample = { asset: asset.id, root: 57, cents: prepared.cents, name: "Chop" };
  const own = M.withContent(M.makeTrack({ name: "Chop", role: "Keyboard", instrument: M.CUSTOM, sample }), [], [[0, R, 57, 96]]);
  const piano = Object.assign({}, own, { name: "Piano", instrument: "E-Piano" });
  assert.deepStrictEqual(M.assetIds(own), [asset.id]);
  const assets = new Map([[asset.id, asset]]);
  const parts = F.saveSongstudio([own, Object.assign({}, own, { name: "Kopie" }), piano], assets);
  const bytes = Buffer.concat(parts.map(p => Buffer.from(p.buffer, p.byteOffset, p.byteLength)));
  const zip = F.readZip(bytes);
  const json = JSON.parse(Buffer.from(await F.unzip(bytes, zip.get("projekt.json"))).toString());
  assert.strictEqual(json.version, 9);
  assert.deepStrictEqual(json.tracks[0].sample, { file: "klaenge/0.wav", root: 57, cents: prepared.cents, name: "Chop" });
  assert.strictEqual(json.tracks[1].sample.file, "klaenge/0.wav");
  assert.strictEqual(json.tracks[2].sample, undefined);
  const loaded = await F.loadSongstudio(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length), () => assert.fail());
  const back = loaded.tracks[0];
  assert.strictEqual(back.instrument, M.CUSTOM);
  assert.deepStrictEqual([back.sample.root, back.sample.cents, back.sample.name], [57, prepared.cents, "Chop"]);
  assert.strictEqual(back.sample.asset, loaded.tracks[1].sample.asset);
  assert.deepStrictEqual(Array.from(loaded.assets.get(back.sample.asset).channels[0].slice(0, 50)), Array.from(prepared.channels[0].slice(0, 50)));
  assert.deepStrictEqual(back.notes, own.notes);
  assert.strictEqual(loaded.tracks[2].sample, null);
});

test("audio clips keep their volume curve when cut, moved and saved", async () => {
  const K = require("../js/kurve.js");
  const asset = F.makeAsset([new Float32Array(1000).fill(.5)]), rise = K.PRESETS.Lauter;
  const clip = { asset: asset.id, start: 0, stop: 1000, offset: 0, name: "" };
  const lane = M.makeTrack({ name: "Beat", role: "Beat", clips: [M.clipCurve(clip, rise)] });
  const halves = M.split(lane, [500]);
  assert.deepStrictEqual(halves.clips.map(c => c.curve), [[[0, 0], [100, 50]], [[0, 50], [100, 100]]]);
  assert.deepStrictEqual(M.move([halves], [[0, 500, 1000]], 800, 0).tracks[0].clips[1].curve, [[0, 50], [100, 100]]);
  assert.ok(!("curve" in M.clipCurve(lane.clips[0], [])));
  assert.ok(Math.abs(K.gains(rise, .5, 1)[128] - .75 * .75) < 1e-6);
  for (const [track, version] of [[lane, 11], [Object.assign({}, lane, { clips: [clip] }), 5]]) {
    const parts = F.saveSongstudio([track], new Map([[asset.id, asset]]));
    const data = Buffer.concat(parts.map(p => Buffer.from(p.buffer, p.byteOffset, p.byteLength)));
    assert.ok(data.includes(`"version":${version}`));
    const back = await F.loadSongstudio(data.buffer.slice(data.byteOffset, data.byteOffset + data.length), () => { throw new Error("resample"); });
    assert.deepStrictEqual(back.tracks[0].clips[0].curve, track.clips[0].curve);
  }
});

test("volume curves match the desktop, follow cuts and are saved as version 11", async () => {
  const K = require("../js/kurve.js");
  const curve = [[0, 0], [30, 80], [55, 40], [100, 100]];
  // Values from Studioquelle/kurve.py.
  const desktop = [0.0, 32.59259259, 65.18518519, 80.0, 65.92, 44.16, 41.39917695, 51.11111111, 66.74897119, 84.36213992, 100.0];
  desktop.forEach((v, i) => assert.ok(Math.abs(K.shape(curve)(i * 10) - v) < 1e-6, `${i}: ${K.shape(curve)(i * 10)} != ${v}`));
  assert.deepStrictEqual(K.checked([[0, 100], [50, 100], [100, 100]]), []);
  assert.throws(() => K.checked([[0, 0], [50, 101], [100, 0]]));
  const rise = K.PRESETS.Lauter;
  const lane = M.withContent(M.makeTrack({ name: "N", role: "Keyboard", instrument: "Fläche" }), [], [[0, 2000, 60, 96, rise], [2000, 3000, 62, 96]]);
  assert.deepStrictEqual(M.split(lane, [1000]).notes.map(n => n[4]), [[[0, 0], [100, 50]], [[0, 50], [100, 100]], undefined]);
  assert.deepStrictEqual(M.shift(lane, 500).notes[0], [500, 2500, 60, 96, rise]);
  assert.deepStrictEqual(M.retimeTrack(lane, 60).notes[0], [0, 4000, 60, 96, rise]);
  const parts = F.saveSongstudio([lane], new Map());
  const data = Buffer.concat(parts.map(p => Buffer.from(p.buffer, p.byteOffset, p.byteLength)));
  assert.ok(data.includes('"version":11'));
  const back = await F.loadSongstudio(data.buffer.slice(data.byteOffset, data.byteOffset + data.length), () => { throw new Error("resample"); });
  assert.deepStrictEqual(back.tracks[0].notes, lane.notes);
});

test("a block curve runs once over a note clip, like on the desktop", async () => {
  const K = require("../js/kurve.js"), beat = 22050, fall = K.PRESETS.Leiser, rise = K.PRESETS.Lauter;
  const notes = Array.from({ length: 8 }, (_, k) => [k * beat, (k + 1) * beat, 60, 96]);
  const plain = M.withContent(M.makeTrack({ name: "Klavier", role: "Keyboard", instrument: "Klavier" }), [], notes);
  const end = M.clipEnd(plain.clips[0]);
  const soft = M.shade(plain, M.places(plain, [[0, end]]), fall);
  assert.deepStrictEqual(soft.clips.map(c => c.curve), [fall]);
  assert.deepStrictEqual(soft.notes, plain.notes);
  assert.deepStrictEqual(M.retimeTrack(soft, 90).clips[0].curve, fall);
  assert.deepStrictEqual(M.withContent(soft, soft.clips, soft.notes.slice(1)).clips[0].curve, fall);
  assert.deepStrictEqual(M.split(soft, [4 * beat]).clips.map(c => c.curve), [[[0, 100], [100, 50]], [[0, 50], [100, 0]]]);
  assert.deepStrictEqual(M.move([soft], [[0, 0, end]], 20 * beat, 0).tracks[0].clips.map(c => c.curve), [fall]);
  const spots = M.places(plain, [[2 * beat + 7000, 5 * beat]]);
  assert.deepStrictEqual(spots, [[2 * beat, 5 * beat, []]]);
  const part = M.shade(plain, spots, rise);
  assert.deepStrictEqual([part.clips.map(c => c.curve), part.notes], [[undefined, rise, undefined], plain.notes]);
  const rough = M.withContent(plain, [], notes.map(n => [n[0], n[1] + 1, n[2], n[3]]));
  assert.strictEqual(M.shade(rough, M.places(rough, [[2 * beat, 4 * beat]]), rise).notes.length, 8);
  const parts = F.saveSongstudio([part], new Map());
  const data = Buffer.concat(parts.map(p => Buffer.from(p.buffer, p.byteOffset, p.byteLength)));
  assert.ok(data.includes('"version":14'));
  const back = await F.loadSongstudio(data.buffer.slice(data.byteOffset, data.byteOffset + data.length), () => { throw new Error("resample"); });
  assert.deepStrictEqual(back.tracks[0].clips, part.clips);
});

test("copied notes follow a new tempo, copies keep mute and get their own name", () => {
  const lane = M.withContent(M.makeTrack({ name: "A", role: "Keyboard", instrument: "Bass", bpm: 120, mute: true, solo: false }), [], [[22050, 44100, 40, 96]]);
  const copy = M.atTempo(M.grab([lane], [[0, 0, 88200]]), 60);
  assert.deepStrictEqual([copy.length, copy.parts, copy.lanes[0].notes[0].slice(0, 2)], [176400, [[0, 0, 176400]], [44100, 88200]]);
  const one = M.sibling([lane], lane), two = M.sibling([lane, one], one);
  assert.deepStrictEqual([one.name, two.name, one.mute], ["A (Kopie)", "A (Kopie 2)", true]);
});

test("a cut never leaves tiny notes", () => {
  const lane = M.withContent(M.makeTrack({ name: "A", instrument: "Bass", bpm: 120 }), [],
    [[0, 22250, 40, 96], [22250, 44100, 43, 96], [43800, 66150, 45, 96]]);
  const end = M.clipEnd(lane.clips[0]), cut = M.split(lane, [22050, 44100]);
  assert.deepStrictEqual(cut.notes.map(n => n.slice(0, 2)), [[0, 22050], [22250, 44100], [44100, 66150]]);
  assert.deepStrictEqual(cut.clips.map(c => [c.offset, M.clipEnd(c)]), [[0, 22050], [22050, 44100], [44100, end]]);
  assert.deepStrictEqual(M.split(lane, [11025]).notes.map(n => n.slice(0, 2)).slice(0, 2), [[0, 11025], [11025, 22250]]);
});

test("notes move and copy between tracks without shifting the rest", () => {
  const note = (at, pitch) => [at, at + 50, pitch, 96];
  const lane = (name, ...notes) => M.withContent(M.makeTrack({ name, instrument: "Bass" }), [], notes);
  const a = lane("A", note(0, 40), note(100, 41)), b = lane("B"), c = lane("C", note(0, 50), note(300, 51));
  const starts = t => t.notes.map(n => n[0]);
  const board = M.copyRange([a, b, c], [0], 100, 200);
  // An empty track, notes in the same place and a free gap: nothing moves away.
  assert.deepStrictEqual(starts(M.paste([a, b, c], [1], 100, 100, board).tracks[1]), [100]);
  assert.deepStrictEqual(starts(M.paste([a, b, c], [2], 0, 0, board).tracks[2]), [0, 0, 300]);
  assert.deepStrictEqual(starts(M.paste([a, b, c], [2], 250, 250, board).tracks[2]), [0, 250, 300]);
  const moved = M.move([a, b, c], [[0, 100, 200]], 100, 1);
  assert.deepStrictEqual(moved.tracks.map(starts), [[0], [100], [0, 300]]);
  const copied = M.move([a, b, c], [[0, 0, 200]], 400, 3, true);
  assert.deepStrictEqual([copied.parts.map(p => p[0]), copied.tracks.map(starts)], [[3], [[0, 100], [], [0, 300], [400, 500]]]);
  const audio = Object.assign(M.makeTrack({ name: "D" }), { clips: [] });
  assert.throws(() => M.move([a, audio], [[0, 0, 200]], 0, 1), /Notenspuren/);
});
