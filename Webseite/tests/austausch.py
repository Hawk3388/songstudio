"""Prüft, dass Desktop-App und Songstudio Web dieselben .songstudio-Dateien lesen.

Aufruf aus dem Stammverzeichnis:
    .venv/Scripts/python.exe Webseite/tests/austausch.py
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Studioquelle"))
import instrumente  # noqa: E402
import schnitt  # noqa: E402
from mischpult import Asset, Clip, Track, load_project, save_project  # noqa: E402

NODE = r"""
const M = require(process.argv[1] + '/js/model.js');
const F = require(process.argv[1] + '/js/files.js');
const fs = require('fs');
(async () => {
  const data = fs.readFileSync(process.argv[2]);
  const { tracks, assets } = await F.loadSongstudio(data.buffer.slice(data.byteOffset, data.byteOffset + data.length), () => { throw new Error('resample'); });
  const summary = tracks.map(t => ({ name: t.name, role: t.role, instrument: t.instrument, channels: t.channels, notes: t.notes,
    clips: t.clips.map(c => (c.asset ? [c.start, c.stop, c.offset, assets.get(c.asset).channels[0][c.start + 3]] : [c.offset, M.clipEnd(c)])),
    sample: t.sample && [t.sample.root, t.sample.cents, t.sample.name, assets.get(t.sample.asset).channels[0][100]] }));
  // The root of an imported sound changed in the browser reaches the desktop app.
  const own = tracks.findIndex(t => t.sample);
  tracks[own] = Object.assign({}, tracks[own], { sample: Object.assign({}, tracks[own].sample, { root: 55 }) });
  // A note clip moved in the browser keeps its place in the desktop app.
  let extra = M.withContent(M.makeTrack({ name: 'Aus dem Web', role: 'Keyboard', instrument: 'Klavier' }), [], [[44100, 66150, 64, 96, [[0, 0], [40, 80], [100, 30]]]]);
  extra = M.move([extra], [[0, extra.clips[0].offset, M.clipEnd(extra.clips[0])]], 3 * 88200 + 500, 0).tracks[0];
  const parts = F.saveSongstudio(tracks.concat([extra]), assets);
  fs.writeFileSync(process.argv[3], Buffer.concat(parts.map(p => Buffer.from(p.buffer, p.byteOffset, p.byteLength))));
  console.log(JSON.stringify(summary));
})().catch(e => { console.error(e); process.exit(1); });
"""


def main():
    rng = np.random.default_rng(3)
    stereo = Asset(rng.uniform(-.5, .5, (44100, 2)).astype("float32"))
    mono = Asset(rng.uniform(-.5, .5, (30000, 1)).astype("float32"))
    beat = Track(stereo, "Beat", "Beat", 44100)
    voice = Track(mono, "Stimme", "Gesang", 20000, start=1000, offset=5000, strength=76, clip_curve=((0, 100), (100, 20)))
    keys = Track(Asset(np.zeros((1, 2), "float32")), "Bass 1", "Keyboard", 0, instrument="808 Slide").with_notes(
        [instrumente.Note(0, 22050, 36, 96), instrumente.Note(22050, 44100, 43, 110, ((0, 20), (100, 90)))])
    # A split note clip, the second half moved: the browser must keep both clips.
    keys = schnitt.split(keys, (22050,))
    keys = schnitt.shade(keys, schnitt.places(keys, [(0, 22050)]), ((0, 100), (100, 10)))
    (keys,), _ = schnitt.move([keys], [(0, keys.clips[1].offset, keys.clips[1].end)], 132300, 0)
    t = np.arange(20000)/44100
    sound = instrumente.Sample(np.sin(2*np.pi*224*t)[:, None].astype("float32"), 57, 30, "Chop")
    chop = Track.instrument_track("Chop", instrumente.CUSTOM, sample=sound).with_notes([instrumente.Note(0, 22050, 60, 96)])
    with tempfile.TemporaryDirectory() as folder:
        first, second = Path(folder) / "desktop.songstudio", Path(folder) / "web.songstudio"
        save_project(first, [beat, voice, keys, chop])
        out = subprocess.run(["node", "-e", NODE, str(ROOT / "Webseite"), str(first), str(second)],
                             capture_output=True, text=True, check=True).stdout
        web = json.loads(out)
        assert [t["name"] for t in web] == ["Beat", "Stimme", "Bass 1", "Chop"], web
        root, cents, name, value = web[3]["sample"]
        assert (web[3]["instrument"], root, cents, name) == (instrumente.CUSTOM, 57, 30, "Chop"), web[3]
        assert abs(value - float(sound.samples[100, 0])) < 1e-6 and web[3]["notes"] == [[0, 22050, 60, 96]]
        assert web[0]["channels"] == 2 and web[1]["channels"] == 1
        start, stop, offset, sample = web[1]["clips"][0]
        assert (start, stop, offset) == (1000, 20000, 5000)
        assert abs(sample - float(mono.samples[1003, 0])) < 1e-6
        assert web[2]["instrument"] == "808 Slide" and web[2]["notes"] == [[0, 22050, 36, 96], [132300, 154350, 43, 110, [[0, 20], [100, 90]]]], web[2]
        assert web[2]["clips"] == [[0, 22050], [132300, 198450]], web[2]["clips"]
        tracks = load_project(second)
        assert [t.name for t in tracks] == ["Beat", "Stimme", "Bass 1", "Chop", "Aus dem Web"]
        mine = tracks.pop(3)
        assert (mine.instrument, mine.sample.root, mine.sample.cents, mine.sample.name) == (instrumente.CUSTOM, 55, 30, "Chop")
        assert np.allclose(mine.sample.samples, sound.samples) and mine.notes == chop.notes
        assert tracks[1].strength == 76, "Desktop-Einstellungen gehen beim Speichern im Web nicht verloren"
        assert [(c.offset, c.curve) for c in tracks[1].clips] == [(5000, ((0, 100), (100, 20)))] and not tracks[0].clip_curve
        assert np.allclose(tracks[0].clips[0].asset.samples, stereo.samples)
        assert [(n.start, n.pitch) for n in tracks[3].notes] == [(3*88200+500+44100, 64)], tracks[3].notes
        assert [(c.offset, c.end) for c in tracks[3].clips] == [(3*88200+500, 4*88200+500)]
        assert [(c.offset, c.end) for c in tracks[2].clips] == [(0, 22050), (132300, 198450)]
        assert tracks[3].instrument == "Klavier" and tracks[3].notes[0].curve == ((0, 0), (40, 80), (100, 30))
        assert [c.curve for c in tracks[2].clips] == [((0, 100), (100, 10)), ()], "Blockkurven gehen in beide Richtungen"
        assert tracks[2].notes[1].curve == ((0, 20), (100, 90))
    print("Austausch Desktop ⇄ Web: OK")


if __name__ == "__main__":
    main()
