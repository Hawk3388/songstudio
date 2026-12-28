"""Abspielen und Overdubs über den gewählten Windows-Audioeingang."""
import threading
from math import gcd
from scipy import signal

import numpy as np
import sounddevice as sd

from mischpult import RATE, resample


def devices():
    hosts = sd.query_hostapis()
    return [(i, f"{d['name']}  ·  {hosts[d['hostapi']]['name'].replace('Windows ', '')}", d)
            for i, d in enumerate(sd.query_devices())]


def audio_rate(input_id, output_id, channels, listen):
    in_device = sd.query_devices(input_id, "input") if input_id is not None else None
    if in_device and channels>in_device["max_input_channels"]:
        raise ValueError("Für diese Stereo-Spur ist ein Eingang mit zwei Kanälen nötig.")
    out_device = sd.query_devices(output_id, "output") if listen else None
    if in_device and out_device and in_device["hostapi"] != out_device["hostapi"]:
        raise ValueError("Für Aufnahme mit Begleitung bei Eingang und Ausgang denselben Treiber wählen, zum Beispiel WASAPI.")
    rates = [RATE, 48000] + [int(d["default_samplerate"]) for d in (in_device, out_device) if d]
    output_channels = min(2, out_device["max_output_channels"]) if out_device else 0
    for rate in dict.fromkeys(rates):
        try:
            if in_device:
                sd.check_input_settings(input_id, channels, "float32", samplerate=rate)
            if out_device:
                sd.check_output_settings(output_id, output_channels, "float32", samplerate=rate)
            return rate, output_channels
        except sd.PortAudioError:
            continue
    raise ValueError("Diese Gerätekombination unterstützt keine gemeinsame Abtastrate. Andere Kanäle oder Geräte wählen.")


def output_audio(mix, rate, channels):
    if not len(mix):
        return np.empty((0, channels), dtype=np.float32)
    audio = mix if channels == 2 else mix.mean(axis=1, keepdims=True)
    return resample(audio, RATE, rate)


class DeviceAudio:
    """Read device-rate slices without resampling minutes of audio on the UI thread."""
    def __init__(self, audio, rate, channels):
        self.audio = audio
        self.channels = channels
        unit = gcd(rate, RATE)
        self.up, self.down = rate // unit, RATE // unit
        self.length = (len(audio)*self.up + self.down-1)//self.down
        if self.up != self.down:
            size = max(self.up, self.down)
            self.filter = signal.firwin(20*size+1, 1/size, window=("kaiser", 5.)).astype("float32")

    def __len__(self):
        return self.length

    def __getitem__(self, span):
        start, stop, _ = span.indices(self.length)
        # Aligned input blocks keep the same filter phase at every callback,
        # including after a loop. Include the FIR halo on both sides.
        if self.up == self.down:
            block = self.audio[start:stop]
        elif stop <= start:
            block = self.audio[:0]
        else:
            pad = (10*max(self.up, self.down) + self.up*self.down-1)//(self.up*self.down)
            first = max(0, start//self.up - pad)
            last = (stop+self.up-1)//self.up + pad
            src = self.audio[first*self.down:last*self.down]
            block = signal.resample_poly(src, self.up, self.down, axis=0, window=self.filter)
            block = block[start-first*self.up:stop-first*self.up]
        return block if self.channels == 2 else block.mean(axis=1, keepdims=True)


class Transport:
    def __init__(self):
        self.stream = None
        self.sources = (None, None)
        self.blend = self.current_blend = 1.
        self.mode = ""
        self.loop_start = None
        self.smooth_loop = False
        self.finished = threading.Event()
        self.blocks = []
        self.position = self.record_start = 0
        self.rate = RATE
        self.input_peaks = (0.,)
        self.preview = []
        self.output_peaks = (0.,0.)
        self.warning = ""
        self.trim_latency = 0
        self.has_timing = False
        self.paused = False
        self.silent = False  # the fade to a pause has been played

    @property
    def audio(self):
        return self.sources[0]

    @audio.setter
    def audio(self, value):
        self.sources = (value, None)

    def set_audio(self, mix, original=None):
        def device(audio):
            if self.rate == RATE and self.out_channels == 2:
                return audio
            return DeviceAudio(audio, self.rate, self.out_channels)
        if original is not None and len(original) != len(mix):
            raise ValueError("Die Vergleichsspuren müssen gleich lang sein.")
        if self.mode == "play" and self.sources[1] is None and original is not None:
            self.current_blend = 0.
        self.sources = (device(mix), device(original) if original is not None else None)

    def begin(self, mix, cursor, output_id, input_id=None, channels=1, monitor=True, loop=False, original=None,
              paused=False):
        self.stop()
        self.paused = self.silent = paused and input_id is None
        self.finished.clear()
        recording = input_id is not None
        listen = not recording or (monitor and len(mix) > cursor)
        self.rate, self.out_channels = audio_rate(input_id, output_id, channels, listen)
        self.current_blend = self.blend
        if listen:
            self.set_audio(mix, original)
        self.position = round(cursor * self.rate / RATE)
        self.record_start = cursor
        self.loop_start = self.position if loop and not recording else None
        self.blocks = []
        self.warning = ""
        self.trim_latency = 0
        self.has_timing = False
        self.input_peaks = (0.,)*channels
        self.preview = []
        self.mode = "record" if recording else "play"
        settings = dict(samplerate=self.rate, dtype="float32", finished_callback=self.finished.set)
        try:
            if recording and listen:
                self.stream = sd.Stream(device=(input_id, output_id), channels=(channels, self.out_channels),
                                        callback=self.duplex, **settings)
            elif recording:
                self.stream = sd.InputStream(device=input_id, channels=channels, callback=self.input, **settings)
            else:
                self.stream = sd.OutputStream(device=output_id, channels=self.out_channels,
                                              callback=self.output, **settings)
            self.stream.start()
        except BaseException:
            self.stop()
            raise

    def send(self, out, frames):
        audio, original = self.sources
        start = self.loop_start
        target = self.blend
        if start is not None and not 0 <= start < len(audio):
            start = None
        done = 0
        while done < frames:
            if self.position >= len(audio):
                if start is None:
                    out[done:] = 0
                    self.position += frames-done
                    break
                self.position = start
            count = min(frames-done, len(audio)-self.position)
            section = slice(self.position, self.position+count)
            chunk = out[done:done+count]
            if original is None or self.current_blend == target == 1:
                chunk[:] = audio[section]
            elif self.current_blend == target == 0:
                chunk[:] = original[section]
            else:
                dry = original[section]
                delta = target - self.current_blend
                if delta:
                    ramp = np.minimum(1., np.arange(1, count+1, dtype=np.float32) / (.012*self.rate*abs(delta)))
                    weight = self.current_blend + delta*ramp[:,None]
                    self.current_blend = target if ramp[-1] == 1 else float(weight[-1,0])
                else:
                    weight = target
                chunk[:] = dry + (audio[section]-dry)*weight
            # A loop can cut a ringing note mid-cycle. Taper the boundary
            # on the device buffer only, without shifting the next beat.
            if start is not None and self.smooth_loop:
                fade = min(round(self.rate*.003), (len(audio)-start)//4)
                if fade and (self.position<start+fade or self.position+count>len(audio)-fade):
                    pos = np.arange(self.position,self.position+count)
                    edge = np.minimum(pos-start,len(audio)-1-pos)
                    chunk *= (.5-.5*np.cos(np.pi*np.clip(edge/fade,0,1)))[:,None]
            done += count
            self.position += count
            if start is not None and self.position == len(audio):
                self.position = start
                # Very short loops can repeat many times within a device block.
                if count == len(audio)-start and self.current_blend == target and frames-done >= count:
                    repeat = (frames-done)//count
                    out[done:done+repeat*count].reshape(repeat,count,-1)[:] = chunk
                    done += repeat*count
        peaks=np.max(np.abs(out),axis=0)
        self.output_peaks=(peaks[0],peaks[-1])

    def output(self, out, frames, times, status):
        fade = min(frames, round(.008*self.rate))
        if self.paused:
            # The stream stays open, so edits and the position work as during playback.
            out[:] = 0
            if not self.silent:
                self.send(out[:fade], fade)
                out[:fade] *= np.linspace(1, 0, fade, dtype=np.float32)[:,None]
                self.silent = True
            self.output_peaks = (0., 0.)
            return
        if self.position >= len(self.audio) and (self.loop_start is None or self.loop_start >= len(self.audio)):
            raise sd.CallbackStop
        self.send(out, frames)
        if self.silent:
            out[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)[:,None]
            self.silent = False

    def capture(self, data, status):
        if status.input_overflow:
            self.warning = "Der Eingang hat Samples ausgelassen. Prüfe die Aufnahme."
        self.blocks.append(data.copy())
        self.input_peaks = tuple(float(v) for v in np.max(np.abs(data),axis=0))
        frame = max(self.record_start, round((self.position-self.trim_latency)*RATE/self.rate))
        self.preview.append((frame,self.input_peaks))

    def input(self, data, frames, times, status):
        self.capture(data, status)
        self.position += frames

    def duplex(self, data, out, frames, times, status):
        if not self.has_timing:
            delay = times.outputBufferDacTime - times.inputBufferAdcTime
            if 0 < delay < 2:
                self.trim_latency = round(delay * self.rate)
            self.has_timing = True
        self.capture(data, status)
        self.send(out, frames)

    def location(self):
        return max(0, round(self.position * RATE / self.rate))

    def stop(self):
        recording = self.mode == "record"
        if self.stream is not None:
            try:
                self.stream.abort()
            finally:
                self.stream.close()
                self.stream = None
        self.mode = ""
        self.paused = self.silent = False
        self.audio = None
        self.preview.clear()
        if recording and self.blocks:
            samples = np.concatenate(self.blocks, axis=0)
            self.blocks.clear()
            if len(samples) > self.trim_latency:
                samples = samples[self.trim_latency:]
            return resample(samples, self.rate, RATE)
        return None

