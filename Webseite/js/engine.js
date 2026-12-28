"use strict";
// Wiedergabe, Aufnahme und Export über die Web-Audio-API.
(function (root) {
  const M = root.SW.model, F = root.SW.files, S = root.SW.synth, K = root.SW.curve;
  const RATE = M.RATE;
  const BLEND = Math.round(.005 * RATE);  // between the volumes of two joined clips
  const dbToGain = db => Math.pow(10, db / 20);

  const WORKLET = `
class SongstudioRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.on = true; this.parts = []; this.size = 0; this.time = 0;
    this.port.onmessage = e => { if (e.data === "stop") { this.flush(); this.on = false; } };
  }
  flush() {
    if (!this.size) return;
    this.port.postMessage({ time: this.time, channels: this.parts.length ? this.join() : [] });
    this.parts = []; this.size = 0;
  }
  join() {
    const count = this.parts[0].length;
    const out = [];
    for (let c = 0; c < count; c++) {
      const data = new Float32Array(this.size);
      let at = 0;
      for (const part of this.parts) { data.set(part[c], at); at += part[c].length; }
      out.push(data);
    }
    return out;
  }
  process(inputs) {
    if (!this.on) return false;
    const input = inputs[0];
    if (input && input.length) {
      if (!this.size) this.time = currentTime;
      this.parts.push(input.map(c => c.slice()));
      this.size += input[0].length;
      if (this.size >= 2048) this.flush();
    }
    return true;
  }
}
registerProcessor("songstudio-recorder", SongstudioRecorder);`;

  class Engine {
    constructor() {
      this.ctx = null;
      this.mode = null;
      this.buffers = new Map();
      this.sources = new Set();
      this.gains = new Map();
      this.segments = [];
      this.loop = null;
      this.token = 0;
      this.timer = 0;
      this.outputId = "";
      this.worklet = null;
      this.record = null;
    }

    context() {
      if (!this.ctx) {
        const Ctx = root.AudioContext || root.webkitAudioContext;
        if (!Ctx) throw new Error("Dieser Browser kann kein Audio abspielen.");
        this.ctx = new Ctx({ latencyHint: "interactive" });
        this.master = this.ctx.createGain();
        this.analyser = this.ctx.createAnalyser();
        this.analyser.fftSize = 2048;
        this.master.connect(this.analyser).connect(this.ctx.destination);
        this.samples = new Float32Array(this.analyser.fftSize);
        if (this.outputId) this.setOutput(this.outputId).catch(() => {});
      }
      if (this.ctx.state === "suspended") this.ctx.resume();
      return this.ctx;
    }

    async setOutput(id) {
      this.outputId = id || "";
      if (this.ctx && this.ctx.setSinkId) await this.ctx.setSinkId(this.outputId);
    }

    canChooseOutput() {
      return typeof AudioContext !== "undefined" && "setSinkId" in AudioContext.prototype;
    }

    bufferFor(asset) {
      let buffer = this.buffers.get(asset.id);
      if (!buffer) {
        buffer = new AudioBuffer({ numberOfChannels: asset.channels.length, length: Math.max(1, asset.length), sampleRate: RATE });
        asset.channels.forEach((data, c) => buffer.copyToChannel(data, c));
        this.buffers.set(asset.id, buffer);
      }
      return buffer;
    }

    forget(keep) {
      for (const id of this.buffers.keys()) if (!keep.has(id)) this.buffers.delete(id);
    }

    /** Every clip and every rendered note track as {buffer, at, from, length}. */
    async parts(tracks, assets) {
      const out = [];
      for (const t of tracks) {
        const items = [];
        if (t.instrument) {
          const rendered = await S.render(t);
          if (rendered) items.push({ buffer: rendered.buffer, at: rendered.at, from: 0, length: rendered.buffer.length });
        } else {
          let before = null;
          for (const c of t.clips) {
            const asset = assets.get(c.asset);
            // The volume at the end of a joined clip, for a step without a click.
            const last = before && M.clipEnd(before) === c.offset ? K.level(before.curve)(1) : null;
            if (asset) items.push({ buffer: this.bufferFor(asset), at: c.offset, from: c.start, length: c.stop - c.start, curve: c.curve, last });
            before = c;
          }
        }
        out.push({ track: t, items });
      }
      return out;
    }

    /**
     * Connect src with out. A volume curve runs from sample lo to hi of the item, starting at when.
     * Returns the gain node, or null without a curve.
     */
    shape(ctx, src, out, item, lo, hi, when) {
      const step = lo < BLEND && item.last != null && item.last !== K.level(item.curve)(0);
      if (!(item.curve && item.curve.length) && !step) { src.connect(out); return null; }
      const g = ctx.createGain(), gain = K.level(item.curve);
      let from = lo;
      if (step) {
        const blend = Math.min(BLEND, item.length), target = gain(blend / item.length);
        from = Math.min(hi, blend);
        g.gain.setValueAtTime(item.last + (target - item.last) * lo / blend, when);
        g.gain.linearRampToValueAtTime(item.last + (target - item.last) * from / blend, when + (from - lo) / RATE);
      }
      if (from < hi) g.gain.setValueCurveAtTime(K.gains(item.curve, from / item.length, hi / item.length), when + (from - lo) / RATE, (hi - from) / RATE);
      src.connect(g).connect(out);
      return g;
    }

    async prepare(tracks) {
      await Promise.all(tracks.filter(t => t.instrument).map(t => S.render(t)));
    }

    gainOf(track, tracks) {
      const solo = tracks.some(t => t.solo);
      const on = solo ? track.solo : !track.mute;
      return on ? dbToGain(track.gain) : 0;
    }

    updateGains(tracks) {
      if (!this.ctx) return;
      for (const t of tracks) {
        const node = this.gains.get(t.id);
        if (node) node.gain.setTargetAtTime(this.gainOf(t, tracks), this.ctx.currentTime, .015);
      }
    }

    /** Start playback at `from`. With loop = [a, b] the range repeats. */
    async play({ tracks, assets, from, end, loop }) {
      this.stop();
      const ctx = this.context();
      const token = ++this.token;
      const parts = await this.parts(tracks, assets);
      if (token !== this.token) return false;
      this.mode = this.record ? "record" : "play";
      this.segments = [];
      this.begin(parts, tracks, ctx.currentTime + .06, from, end, loop, 0);
      return true;
    }

    /** Exchange the tracks of the running playback without a gap: the new mix takes over in place. */
    async swap({ tracks, assets, end, loop }) {
      if (this.paused != null) return;  // play() uses the new tracks
      const token = this.token, turn = this.turn = (this.turn || 0) + 1;
      const parts = await this.parts(tracks, assets);
      // Stopped, started again or changed once more while notes were rendered.
      if (token !== this.token || turn !== this.turn || this.mode !== "play") return;
      const fade = .008;
      let when = this.ctx.currentTime + .05, running = this.segments[0];
      if (when < running.when) when = running.when;
      this.segments = this.segments.filter(s => s.when <= when);
      running = this.segments[this.segments.length - 1];
      let from = Math.min(running.to, running.from + (when - running.when) * RATE);
      if (loop && (from < loop[0] || from >= loop[1])) from = loop[0];
      const gains = Array.from(this.gains.values());
      for (const g of gains) {
        g.gain.cancelScheduledValues(when);
        g.gain.setValueAtTime(g.gain.value, when);
        g.gain.linearRampToValueAtTime(0, when + fade);
      }
      for (const src of this.sources) { try { src.stop(when + fade); } catch (e) { /* already stopped */ } }
      setTimeout(() => gains.forEach(g => g.disconnect()), 400);
      this.begin(parts, tracks, when, Math.round(from), end, loop, fade);
    }

    begin(parts, tracks, when, from, end, loop, fade) {
      clearInterval(this.timer);
      this.gains = new Map();
      for (const { track } of parts) {
        const g = this.ctx.createGain(), level = this.gainOf(track, tracks);
        g.gain.value = level;
        if (fade) {
          g.gain.setValueAtTime(0, when);
          g.gain.linearRampToValueAtTime(level, when + fade);
        }
        g.connect(this.master);
        this.gains.set(track.id, g);
      }
      this.scheduled = parts;
      this.loop = loop || null;
      this.end = loop ? loop[1] : end;
      this.schedule(when, from, this.end);
      if (this.loop) {
        this.timer = setInterval(() => {
          const last = this.segments[this.segments.length - 1];
          const finish = last.when + (last.to - last.from) / RATE;
          if (this.ctx.currentTime > finish - .6) this.schedule(finish, this.loop[0], this.loop[1]);
        }, 120);
      }
    }

    schedule(when, from, to) {
      this.segments.push({ when, from, to });
      if (this.segments.length > 8) this.segments.splice(0, this.segments.length - 8);
      if (to <= from) return;
      for (const { track, items } of this.scheduled) {
        const out = this.gains.get(track.id);
        for (const item of items) {
          const lo = Math.max(from, item.at), hi = Math.min(to, item.at + item.length);
          if (lo >= hi) continue;
          const src = this.ctx.createBufferSource();
          src.buffer = item.buffer;
          const start = when + (lo - from) / RATE;
          const curve = this.shape(this.ctx, src, out, item, lo - item.at, hi - item.at, start);
          src.start(start, (item.from + lo - item.at) / RATE, (hi - lo) / RATE);
          src.onended = () => { this.sources.delete(src); if (curve) curve.disconnect(); };
          this.sources.add(src);
        }
      }
    }

    latency() {
      return this.ctx ? (this.ctx.outputLatency || 0) + (this.ctx.baseLatency || 0) : 0;
    }

    /** Timeline position the listener hears right now. */
    position() {
      if (this.paused != null) return this.paused;
      if (!this.mode || !this.segments.length) return null;
      const now = this.ctx.currentTime - this.latency();
      let seg = this.segments[0];
      for (const s of this.segments) if (s.when <= now) seg = s;
      if (now < seg.when) return seg.from;
      return Math.min(seg.to, seg.from + (now - seg.when) * RATE);
    }

    finished() {
      if (this.mode !== "play" || this.paused != null || this.loop || !this.segments.length) return false;
      const last = this.segments[this.segments.length - 1];
      return this.ctx.currentTime - this.latency() >= last.when + (last.to - last.from) / RATE;
    }

    /** Fall silent and keep the position. play() from there continues. */
    pause() {
      const at = this.position();
      if (this.mode !== "play" || this.paused != null || at == null) return;
      this.token += 1;
      clearInterval(this.timer);
      const now = this.ctx.currentTime, gains = Array.from(this.gains.values());
      for (const g of gains) {
        g.gain.cancelScheduledValues(now);
        g.gain.setValueAtTime(g.gain.value, now);
        g.gain.linearRampToValueAtTime(0, now + .008);
      }
      for (const src of this.sources) { try { src.stop(now + .01); } catch (e) { /* already stopped */ } }
      setTimeout(() => gains.forEach(g => g.disconnect()), 400);
      this.sources = new Set();
      this.gains = new Map();
      this.segments = [];
      this.paused = Math.round(at);
    }

    stop() {
      this.paused = null;
      this.token += 1;
      clearInterval(this.timer);
      for (const src of this.sources) { try { src.stop(); } catch (e) { /* already stopped */ } }
      this.sources.clear();
      for (const g of this.gains.values()) g.disconnect();
      this.gains.clear();
      this.segments = [];
      if (this.mode === "play") this.mode = null;
    }

    level() {
      const analyser = this.record ? this.record.analyser : this.mode ? this.analyser : null;
      if (!analyser) return 0;
      if (analyser.getFloatTimeDomainData) analyser.getFloatTimeDomainData(this.samples);
      let peak = 0;
      for (let i = 0; i < this.samples.length; i++) peak = Math.max(peak, Math.abs(this.samples[i]));
      return peak;
    }

    async inputs() {
      if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return [];
      const devices = await navigator.mediaDevices.enumerateDevices();
      return devices.filter(d => d.kind === "audioinput");
    }

    async outputs() {
      if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return [];
      const devices = await navigator.mediaDevices.enumerateDevices();
      return devices.filter(d => d.kind === "audiooutput");
    }

    async microphone(deviceId, channels) {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw new Error("Aufnehmen geht nur über https oder eine lokale Datei in einem aktuellen Browser.");
      }
      try {
        return await navigator.mediaDevices.getUserMedia({
          audio: {
            deviceId: deviceId ? { exact: deviceId } : undefined, channelCount: { ideal: channels },
            echoCancellation: false, noiseSuppression: false, autoGainControl: false,
          },
        });
      } catch (error) {
        if (error && (error.name === "NotAllowedError" || error.name === "SecurityError")) {
          throw new Error("Der Browser hat den Zugriff auf das Mikrofon nicht erlaubt. Erlaube ihn über das Schloss neben der Adresse.");
        }
        if (error && (error.name === "NotFoundError" || error.name === "OverconstrainedError")) {
          throw new Error("Es wurde kein passender Eingang gefunden. Schließe ein Mikrofon an oder wähle in den Einstellungen einen anderen Eingang.");
        }
        throw error;
      }
    }

    /**
     * Record from the microphone while the other tracks play.
     * The take is aligned to what the singer heard, using the browser's latency figures.
     */
    async startRecording({ deviceId, channels, tracks, assets, from, end, backing, onChunk }) {
      this.stop();
      const ctx = this.context();
      const stream = await this.microphone(deviceId, channels);
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 2048;
      source.connect(analyser);
      const settings = stream.getAudioTracks()[0].getSettings ? stream.getAudioTracks()[0].getSettings() : {};
      const record = { stream, source, analyser, chunks: [], first: null, channels, from, onChunk,
        inputLatency: typeof settings.latency === "number" ? settings.latency : .01, node: null };
      const take = data => {
        if (!data.channels.length) return;
        if (record.first === null) record.first = data.time;
        let chans = data.channels;
        if (channels === 2 && chans.length === 1) chans = [chans[0], chans[0]];
        if (channels === 1 && chans.length > 1) {
          const mono = new Float32Array(chans[0].length);
          for (let i = 0; i < mono.length; i++) mono[i] = .5 * (chans[0][i] + chans[1][i]);
          chans = [mono];
        }
        record.chunks.push(chans);
        if (onChunk) onChunk(chans);
      };
      try {
        if (!this.worklet) {
          const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
          this.worklet = ctx.audioWorklet.addModule(url);
        }
        await this.worklet;
        const node = new AudioWorkletNode(ctx, "songstudio-recorder", {
          numberOfInputs: 1, numberOfOutputs: 1, channelCount: Math.max(1, channels), channelCountMode: "explicit",
        });
        node.port.onmessage = e => take(e.data);
        record.node = node;
      } catch (error) {
        // Older browsers: ScriptProcessor still captures the raw input.
        const node = ctx.createScriptProcessor(4096, channels, channels);
        node.onaudioprocess = e => {
          const chans = [];
          for (let c = 0; c < e.inputBuffer.numberOfChannels; c++) chans.push(e.inputBuffer.getChannelData(c).slice());
          take({ time: ctx.currentTime - e.inputBuffer.duration, channels: chans });
        };
        record.node = node;
        record.legacy = true;
      }
      const silent = ctx.createGain();
      silent.gain.value = 0;
      source.connect(record.node);
      record.node.connect(silent).connect(ctx.destination);
      record.silent = silent;
      this.record = record;
      this.mode = "record";
      const backingTracks = backing ? tracks : [];
      await this.play({ tracks: backingTracks, assets, from, end: Math.max(end, from + RATE * 60 * 60) });
      this.mode = "record";
      record.when = this.segments.length ? this.segments[0].when : ctx.currentTime;
      return record;
    }

    async stopRecording() {
      const record = this.record;
      if (!record) return null;
      if (record.node.port) {
        record.node.port.postMessage("stop");
        await new Promise(r => setTimeout(r, 120));
      }
      this.stop();
      record.source.disconnect();
      record.node.disconnect();
      record.silent.disconnect();
      record.stream.getTracks().forEach(t => t.stop());
      this.record = null;
      this.mode = null;
      if (!record.chunks.length) return null;
      const rate = this.ctx.sampleRate;
      const total = record.chunks.reduce((s, c) => s + c[0].length, 0);
      let channels = Array.from({ length: record.channels }, (_, c) => {
        const data = new Float32Array(total);
        let at = 0;
        for (const chunk of record.chunks) { data.set(chunk[c], at); at += chunk[c].length; }
        return data;
      });
      // A sample captured at context time T belongs where the backing was heard at T minus both latencies.
      const skip = (record.when + this.latency() + record.inputLatency - record.first) * rate;
      let offset = record.from;
      if (skip > 0) {
        const cut = Math.min(total - 1, Math.round(skip));
        channels = channels.map(d => d.subarray(cut));
      } else {
        offset = record.from + Math.round(-skip / rate * RATE);
      }
      if (rate !== RATE) channels = await this.resample(channels, rate);
      return { channels, offset };
    }

    async resample(channels, rate) {
      const length = Math.max(1, Math.round(channels[0].length * RATE / rate));
      const ctx = new OfflineAudioContext(channels.length, length, RATE);
      const buffer = new AudioBuffer({ numberOfChannels: channels.length, length: channels[0].length, sampleRate: rate });
      channels.forEach((d, c) => buffer.copyToChannel(d, c));
      const src = ctx.createBufferSource();
      src.buffer = buffer;
      src.connect(ctx.destination);
      src.start();
      const out = await ctx.startRendering();
      return channels.map((_, c) => out.getChannelData(c).slice());
    }

    /** Decode any audio file the browser understands into channels at 44.1 kHz. */
    async decode(buffer) {
      const wav = F.parseWav(new Uint8Array(buffer));
      if (wav) {
        const channels = wav.channels.slice(0, 2);
        return wav.rate === RATE ? channels : this.resample(channels, wav.rate);
      }
      const ctx = new OfflineAudioContext(2, 1, RATE);
      let audio;
      try {
        audio = await ctx.decodeAudioData(buffer.slice(0));
      } catch (error) {
        throw new Error("Dieses Dateiformat kann der Browser nicht lesen. Versuche WAV oder MP3.");
      }
      const count = Math.min(2, audio.numberOfChannels);
      const channels = [];
      for (let c = 0; c < count; c++) channels.push(audio.getChannelData(c).slice());
      return channels;
    }

    /** Render the export mix. The melody guide never goes into the export. */
    async renderMix(tracks, assets, progress) {
      const audible = tracks.filter(t => t.role !== "Melodievorlage");
      const parts = await this.parts(audible, assets);
      let length = 0;
      for (const { track, items } of parts) {
        if (!this.gainOf(track, audible)) continue;
        for (const item of items) length = Math.max(length, item.at + item.length);
      }
      if (!length) throw new Error("Es gibt nichts zu exportieren. Alle hörbaren Spuren sind leer oder stumm.");
      const ctx = new OfflineAudioContext(2, length, RATE);
      for (const { track, items } of parts) {
        const gain = this.gainOf(track, audible);
        if (!gain) continue;
        const g = ctx.createGain();
        g.gain.value = gain;
        g.connect(ctx.destination);
        for (const item of items) {
          const src = ctx.createBufferSource();
          src.buffer = item.buffer;
          this.shape(ctx, src, g, item, 0, item.length, item.at / RATE);
          src.start(item.at / RATE, item.from / RATE, item.length / RATE);
        }
      }
      if (progress) progress(.2);
      const out = await ctx.startRendering();
      const channels = [out.getChannelData(0), out.getChannelData(1)];
      let peak = 0;
      for (const d of channels) for (let i = 0; i < d.length; i++) peak = Math.max(peak, Math.abs(d[i]));
      // Never clip the file. Louder mixes are turned down as a whole.
      if (peak > .98) {
        const scale = .98 / peak;
        for (const d of channels) for (let i = 0; i < d.length; i++) d[i] *= scale;
      }
      return { channels, peak };
    }
  }

  root.SW.Engine = Engine;
})(window);
