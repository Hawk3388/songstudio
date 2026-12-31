"""Band-limited synthesizer for basses, leads, electric guitars, drums and risers.

Every filter position has its own wavetable, built from the exact harmonics of
the played key. The filter moves by fading between neighbouring tables, so it
cannot alias, click or become unstable.
"""
import numpy as np
from scipy import signal

from pegel import RATE, resample

BLOCK = 2**15  # fits the processor cache, yet several threads do not hold each other up
STEPS = 48
# Drums decay by themselves, however long the tile is. Seconds at the default decay.
DRUMS = {"Kick":.42, "Clap":.45, "Hi-Hat":.12, "Hi-Hat offen":.5, "Crash":2.6}
# A tile that ends earlier damps them. Seconds of the damping at the default decay.
DAMPED = {"Kick":.2, "Clap":.16, "Hi-Hat":.06, "Hi-Hat offen":.16, "Crash":.5}
SOUNDS = ("Bass","808","808 Slide","Pluck","Fläche","Bläser","Riser","E-Gitarre","Zerrgitarre")+tuple(DRUMS)

STEREO = ("Pluck","Fläche","Bläser","Riser","E-Gitarre","Zerrgitarre","Clap","Crash")


def frequency(pitch):
    return 440*2**((pitch-69)/12)


def tables(hz, cutoffs, shape, resonance, poles):
    """One waveform per cutoff, with no harmonic above 19 kHz."""
    k = np.arange(1,max(1,int(19000/hz))+1)
    size = max(2048,2**int(np.ceil(np.log2(8*len(k)))))
    x = k*hz/cutoffs[:,None]
    gain = 1/np.sqrt((1-x*x)**2+(x/resonance)**2)
    if poles == 4:
        gain /= np.sqrt((1-x*x)**2+(x/.54)**2)
    spectrum = np.zeros((len(cutoffs),size//2+1),complex)
    spectrum[:,1:len(k)+1] = -.5j*size*shape(k)*gain
    waves = np.fft.irfft(spectrum,size,axis=1).astype(np.float32)
    return np.concatenate((waves,waves[:,:1]),axis=1)


def packed(waves):
    """Four numbers for every table position, so that one memory access fetches them all.

    They are the wave, its step to the next sample, and how far both differ in the next table.
    """
    near = waves[:,:-1]
    cells = np.empty((len(waves)-1,near.shape[1],4),np.float32)
    cells[...,0] = near[:-1]
    cells[...,1] = np.diff(waves,axis=1)[:-1]
    cells[...,2:] = np.diff(np.stack((near,np.diff(waves,axis=1)),2),axis=0)
    return cells.view(np.complex128).ravel()


def look_up(cells, size, at, lower, fade):
    """Read the packed tables at a position in cycles, blended between two neighbours."""
    at = at*size
    index = at.astype(np.int64)
    between = (at-index).astype(np.float32)
    index &= size-1
    index += lower
    cell = cells.take(index).view(np.float32).reshape(-1,4)
    return cell[:,0]+cell[:,1]*between+(cell[:,2]+cell[:,3]*between)*fade


def oscillators(hz, cutoff, shape, voices, resonance=.9, poles=4, cycles=None):
    """Sum detuned voices into stereo. Each voice is (cents, phase, pan, gain).

    A moving pitch comes as cycles since the start and must not rise far above hz.
    """
    low, high = float(cutoff.min()), float(cutoff.max())*1.001
    waves = tables(hz,np.geomspace(low,high,STEPS),shape,resonance,poles)
    size = waves.shape[1]-1
    cells = packed(waves)
    out = np.zeros((len(cutoff),2),np.float32)
    # Constant power panning keeps the width even when summed to mono.
    voices = [(2**(cents/1200),phase,np.float32(gain*np.cos((pan+1)*np.pi/4)),
               np.float32(gain*np.sin((pan+1)*np.pi/4))) for cents, phase, pan, gain in voices]
    for start in range(0,len(cutoff),BLOCK):
        part = cutoff[start:start+BLOCK]
        row = np.log(part/low)*((STEPS-1)/np.log(high/low))
        lower = np.minimum(row.astype(np.int64),STEPS-2)
        fade = (row-lower).astype(np.float32)
        lower *= size
        turns = np.arange(start,start+len(part))*(hz/RATE) if cycles is None else cycles[start:start+len(part)]
        left = right = np.float32(0)
        for detune, phase, l, r in voices:
            voice = look_up(cells,size,phase+turns*detune,lower,fade)
            left = left+voice*l
            right = right+voice*r
        out[start:start+len(part),0] = left
        out[start:start+len(part),1] = right
    return out


def saw(k):
    return 1/k


def hollow(k):
    """Saw with a weaker second harmonic, for a round bass."""
    return np.where(k%2==1,1.,.62)/k


def opened(brightness, velocity):
    """Both controls move the filter in octaves, as on a hardware synthesizer."""
    return 2**((brightness-55)/20+(velocity-96)/42)


def noise(seed, frames, band, decay):
    """A short transient. It gives the attack definition on small speakers."""
    frames = min(frames,round(decay*9*RATE))
    raw = np.random.default_rng(seed).standard_normal(frames)
    raw = signal.sosfilt(signal.butter(2,band,"bandpass",fs=RATE,output="sos"),raw)
    return raw*np.exp(-np.arange(frames)/(decay*RATE))


def pluck(hz, t, brightness, velocity):
    # Fast filter decay, slower level decay: bright attack, warm tail.
    tone = opened(brightness,velocity)
    key = (hz/261.6)**.45
    snap = np.exp(-t/.085)
    cutoff = np.clip(key*tone*(950+9500*snap+1900*np.exp(-t/.36)),hz*1.1,18000)
    voices = ((0,0,0,1.), (-7,.31,-.85,.8), (7.6,.67,.85,.8),
              (-12.5,.12,1,.5), (12.1,.83,-1,.5))
    body = oscillators(hz,cutoff,saw,voices,1.5)*.5
    level = .62*np.exp(-t/.17)+.38*np.exp(-t/(.62*(261.6/hz)**.2))
    root = .26*np.sin(2*np.pi*hz*t)*np.exp(-t/.34)
    body = body*level[:,None]+root[:,None]
    tick = noise(11,len(t),(1800,9000),.0022)*.34*min(1.6,tone)
    body[:len(tick)] += tick[:,None]
    return .335*(261.6/hz)**.12*body, .0008


def pad(hz, t, brightness, velocity):
    tone = opened(brightness,velocity)
    key = (hz/261.6)**.5
    motion = 1+.13*np.sin(2*np.pi*.19*t-1.2)
    cutoff = np.clip(key*tone*motion*(3000-1500*np.exp(-t/.5)),hz*1.1,18000)
    voices = ((0,0,0,.9), (-4.5,.37,-.6,.65), (4.9,.71,.6,.65), (-9.4,.13,.9,.6),
              (9.1,.59,-.9,.6), (-14.2,.88,-1,.4), (14.6,.24,1,.4))
    body = oscillators(hz,cutoff,saw,voices,.75,2)*.5
    body += .22*np.sin(2*np.pi*hz*t)[:,None]
    return .16*body, .13


def bass(hz, t, brightness, velocity):
    tone = opened(brightness,velocity)
    cutoff = np.clip(tone*(430+5*hz)*(1+3.2*np.exp(-t/.095)),hz*1.2,16000)
    # One centred oscillator keeps the low end solid in mono and on every key.
    body = oscillators(hz,cutoff,hollow,((0,0,0,1.),),1.35)[:,0]*np.sqrt(2)
    body = .62*body+.6*np.sin(2*np.pi*hz*t)
    body *= .8+.2*np.exp(-t/.12)
    drive = 1.15
    return .235*np.tanh(drive*body)/np.tanh(drive), .006


def sub808(hz, t, brightness, velocity):
    # The pitch drops about an octave and a half into the played key.
    phase = 2*np.pi*hz*t
    phase += 2*np.pi*min(95,hz*1.8)*.021*(-np.expm1(-t/.021))
    level = .88*np.exp(-t/.72)+.12*np.exp(-t/.06)
    # Saturation adds the overtones that make an 808 audible on a phone.
    drive = (.9+.048*brightness)*(velocity/96)**.8*min(1,(330/hz)**.5)
    body = level*(np.sin(phase)+.17*level*np.sin(2*phase))
    body = np.tanh(drive*body)/np.tanh(drive)*np.exp(-t/2.2)
    knock = noise(29,len(t),(500,4200),.0035)*.22*opened(brightness,velocity)**.5
    body[:len(knock)] += knock
    return .25*body, .0015


def slide808(hz, t, brightness, velocity, hold):
    """One attack. In the middle of the tile the same tone glides up an octave."""
    glide = np.clip((t-.42*hold)/min(.22,.36*hold),0,1)
    glide = glide*glide*(3-2*glide)
    freq = hz*2**glide+min(95,hz*1.8)*np.exp(-t/.021)
    drive = (1.2+.048*brightness)*(velocity/96)**.8*min(1,(330/hz)**.5)
    body = np.tanh(drive*np.sin(2*np.pi*np.cumsum(freq)/RATE))/np.tanh(drive)
    return .235*body*np.exp(-t/1.3), .0015


def brass(hz, t, brightness, velocity):
    # Players scoop into the note, open up and add vibrato only to longer tones.
    tone = opened(brightness,velocity)
    bend = -1.2*np.exp(-t/.026)+.1*np.sin(2*np.pi*5.3*t)*np.clip((t-.35)/.4,0,1)
    bloom = (1-np.exp(-t/.028))*(.6+.4*np.exp(-t/.25))

    def horn(k):
        f = k*hz
        return (1+1.6*np.exp(-((f-620)/330)**2)+1.3*np.exp(-((f-1500)/480)**2)
                +.7*np.exp(-((f-2900)/700)**2))/k

    k = np.arange(1,max(2,int(4500/hz)+1))
    cutoff = np.clip((hz/261.6)**.4*tone*(350+6500*bloom),hz*1.1,18000)
    voices = ((0,0,0,1.), (-6,.31,-.75,.75), (7,.67,.75,.75))
    body = oscillators(hz,cutoff,horn,voices,.8,2,np.cumsum(hz*2**(bend/12))/RATE)
    body *= (bloom**.5/np.sqrt(np.sum(horn(k)**2)))[:,None]
    raw = np.random.default_rng(41).standard_normal(len(t))
    breath = signal.sosfilt(signal.butter(2,(1500,7000),"bandpass",fs=RATE,output="sos"),raw)
    body = np.tanh(1.1*body)+.02*(breath*bloom)[:,None]
    return .235*(261.6/hz)**.1*body, .003


def string(hz, t, tone, pickup, places, takes):
    """A plucked steel string in front of a pickup.

    High partials die away first. That only takes a few snapshots of the wave,
    spaced ever wider in time. Each take is (cents, phase), one channel per take.
    """
    k = np.arange(1,min(120,max(1,int(16000/hz)))+1)
    x = k*hz/pickup
    # Where the pick and the pickup sit decides which partials are weak.
    start = (np.sin(np.pi*k*places[0])*np.sin(np.pi*k*places[1])+.1*(-1.)**k)/k**(1/min(1.4,max(.8,tone**.3)))
    start /= np.sqrt((1-x*x)**2+(x/1.3)**2)
    start *= 1/np.sqrt(np.sum(start**2))
    rate = (1+.05*k+.005*k*k)/(2.7*(196/hz)**.4)
    times = np.concatenate(([0],np.geomspace(.004,max(1.,t[-1]+.01),31)))
    size = max(1024,2**int(np.ceil(np.log2(8*len(k)))))
    spectrum = np.zeros((len(times),size//2+1),complex)
    spectrum[:,1:len(k)+1] = -.5j*size*start*np.exp(-times[:,None]*rate)
    waves = np.fft.irfft(spectrum,size,axis=1).astype(np.float32)
    cells = packed(np.concatenate((waves,waves[:,:1]),axis=1))
    # A plucked string starts a touch sharp.
    turns = hz*(t-.0002*np.expm1(-t/.05))
    out = np.empty((len(t),len(takes)),np.float32)
    for start in range(0,len(t),BLOCK):
        part = slice(start,start+BLOCK)
        row = np.interp(t[part],times,np.arange(len(times)))
        lower = np.minimum(row.astype(np.int64),len(times)-2)
        fade = (row-lower).astype(np.float32)
        lower *= size
        for channel, (cents, phase) in enumerate(takes):
            out[part,channel] = look_up(cells,size,phase+turns[part]*2**(cents/1200),lower,fade)
    return out*(.72+.28*np.exp(-t/.07))[:,None].astype(np.float32)


def clean_guitar(hz, t, brightness, velocity):
    tone = opened(brightness,velocity)
    # The string itself in the middle, two slightly detuned ones make it shimmer.
    middle, left, right = string(hz,t,tone,4300*tone**.6,(.14,.21),((0,0),(-3.1,.02),(3.4,.98))).T
    body = np.stack((middle+.42*left,middle+.42*right),1)
    pick = noise(53,len(t),(1400,7000),.0026)*.42*min(1.7,tone**.7)
    body[:len(pick)] += pick[:,None]
    return .2*(261.6/hz)**.1*np.tanh(.8*body)/.8, .0012


def driven_guitar(hz, t, brightness, velocity):
    """The bare strings, played twice. The amplifier follows for the whole chord, see amp()."""
    tone = opened(brightness,velocity)
    body = string(hz,t,tone,2900*tone**.5,(.24,.3),((-1.7,0),(1.9,.08)))
    late = round(.007*RATE)
    body[:,1] = np.concatenate((np.zeros(min(late,len(t)),np.float32),body[:max(0,len(t)-late),1]))
    for channel, (seed, start) in enumerate(((57,0),(58,late))):
        pick = noise(seed,max(0,len(t)-start),(900,4500),.004)*.5
        body[start:start+len(pick),channel] += pick
    return .25*(196/hz)**.1*body, .001


def peak(freq, db, q):
    """Bell equalizer as a second order section."""
    a, w = 10**(db/40), 2*np.pi*freq/RATE
    alpha = np.sin(w)/(2*q)
    b = np.array((1+alpha*a,-2*np.cos(w),1-alpha*a,1+alpha/a,-2*np.cos(w),1-alpha/a))
    return (b/b[3])[None]


def amp(strings, brightness):
    """A crunchy tube amplifier with its speaker, for all strings of a chord together."""
    tight = signal.sosfilt(signal.butter(1,130,"highpass",fs=RATE,output="sos"),strings,axis=0).astype(np.float32)
    # Four times the rate, so that the new overtones do not fold back.
    x = resample(tight,4,1)
    bias = .22
    x = np.tanh(15*x+bias)-np.tanh(bias)
    x = resample(x,1,4)[:len(strings)]
    top = min(9000,4700*2**((brightness-55)/45))
    for sos in (signal.butter(2,85,"highpass",fs=RATE,output="sos"), peak(420,-3,.8), peak(2500,5,.9),
                signal.butter(4,top,"lowpass",fs=RATE,output="sos")):
        x = signal.sosfilt(sos,x,axis=0)
    return (.17*(x+.28*x[:,::-1])).astype(np.float32)


def riser(hz, t, brightness, velocity, hold):
    """Noise and a tone climb until the tile ends, whatever its length."""
    tone = opened(brightness,velocity)
    p = np.clip(t/hold,0,1)
    top = 2*hz
    cycles = np.cumsum(top*4**(p-1))/RATE
    cutoff = np.clip(tone*400*20**p,min(top*1.1,15000),18000)
    lead = oscillators(top,cutoff,saw,((-8,.1,-.6,.7),(8,.6,.6,.7)),.9,2,cycles)*p[:,None]**2.5
    air = np.zeros((len(t),2))
    for channel in range(2):
        raw = np.random.default_rng(61+channel).standard_normal(len(t))
        for i, low in enumerate((300,750,1900,4700)):
            band = signal.butter(1,(low,low*2.5),"bandpass",fs=RATE,output="sos")
            air[:,channel] += signal.sosfilt(band,raw)*np.exp(-((3.4*p-i)/.75)**2)
    return .19*(air*p[:,None]**1.6+.5*min(1.6,tone)*lead), .003


def drum(sound, pitch, frames, brightness, velocity, release):
    """A one-shot. C4 is the natural pitch, "Ausklang" stretches the decay."""
    ring = release/(DAMPED[sound]*RATE) if release else 1
    t = np.arange(min(frames,round(DRUMS[sound]*ring*RATE)))/RATE
    pitched = 2**((pitch-60)/12)
    tone = opened(brightness,velocity)

    def air(seed, low, high):
        high = min(high*pitched**.5*tone**.5,18500)
        low = min(low*pitched**.5,.6*high)
        raw = np.random.default_rng(seed).standard_normal(len(t))
        return signal.sosfilt(signal.butter(2,(low,high),"bandpass",fs=RATE,output="sos"),raw)

    if sound == "Kick":
        # A fast fall from the beater to the body, saturated so that phones play it.
        phase = 2*np.pi*pitched*(52*t-150*.028*np.expm1(-t/.028))
        body = np.tanh(1.8*np.sin(phase)*np.exp(-t/(.13*ring)))
        body = .62*body+.3*tone**.5*air(29,1500,7000)*np.exp(-t/.003)
    elif sound == "Clap":
        # Several hands a few milliseconds apart, then the room.
        level = .8*np.exp(-np.maximum(0,t-.031)/(.085*ring))*(t >= .031)
        for start in (0,.011,.022):
            level += np.exp(-np.maximum(0,t-start)/.007)*(t >= start)
        middle = air(31,800,5500)
        body = np.stack([middle+.55*air(seed,900,8000) for seed in (32,33)],1)*level[:,None]
        body = .42*(body+(.25*np.sin(2*np.pi*195*pitched*t)*np.exp(-t/.05))[:,None])
    elif sound == "Crash":
        body = np.stack([air(seed,2500,14000) for seed in (37,38)],1)*np.exp(-t/(.6*ring))[:,None]
        body *= .2
    else:
        metal = sum(np.sign(np.sin(2*np.pi*f*pitched**.5*t)) for f in (3170,4210,5410,6350,7890,8730))/6
        high = min(15500*tone**.5*pitched**.5,18500)
        sos = signal.butter(3,(min(7000*pitched**.5,.6*high),high),"bandpass",fs=RATE,output="sos")
        body = signal.sosfilt(sos,metal+.7*np.random.default_rng(43).standard_normal(len(t)))
        body *= .32*np.exp(-t/((.022 if sound=="Hi-Hat" else .12)*ring))
    fade = min(len(t),round(.01*RATE))
    body = body.reshape(len(t),-1)
    body[len(t)-fade:] *= np.linspace(1,0,fade)[:,None]
    result = np.zeros((frames,body.shape[1]))
    result[:len(t)] = body
    return result, .0003


def voice(sound, pitch, frames, velocity, brightness, release=0):
    """Return the raw voice and its attack in seconds. Pluck and pad are stereo."""
    if sound in DRUMS:
        return drum(sound,pitch,frames,brightness,velocity,release)
    t = np.arange(frames)/RATE
    if sound in ("808 Slide","Riser"):
        # Their movement follows the length of the tile, not the release behind it.
        render = slide808 if sound == "808 Slide" else riser
        body, attack = render(frequency(pitch),t,brightness,velocity,max(1,frames-release)/RATE)
        return body.reshape(frames,-1), attack
    render = {"Bass":bass,"808":sub808,"Pluck":pluck,"Fläche":pad,"Bläser":brass,
              "E-Gitarre":clean_guitar,"Zerrgitarre":driven_guitar}[sound]
    body, attack = render(frequency(pitch),t,brightness,velocity)
    return body.reshape(frames,-1), attack
