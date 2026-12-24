"""Listening loop: microphone (or a WAV file) -> VAD -> streaming speech-to-text -> events.

Two end-of-speech moments:
  * tentative (~210 ms of silence): transcribe now and let the agent start
    thinking speculatively. Actions are held back.
  * final (~480 ms of silence): commit. If the user spoke again in between,
    the speculative run is cancelled and the full sentence is used instead.

This is how "the user changed the instruction mid-sentence" is handled: any new
speech cancels whatever was planned from the old words.

Turns (push_to_talk=True, the default): the listener ignores the mic until arm() is called
(tap the orb, Space, or Ctrl+Space), then listens for one utterance and stops by itself at the
final pause. Noise while idle can never cancel a running command.
"""
import json
import os
import queue
import re
import threading
import time
import wave
from dataclasses import dataclass

import numpy as np
import webrtcvad

from .config import CFG

FRAME_MS = 30


@dataclass
class VoiceEvent:
    kind: str            # "speech_start" | "tentative" | "final"
    utt: int             # utterance id
    text: str = ""
    t_speech_end: float = 0.0   # perf_counter of the last voiced frame
    stt: str | None = None      # who read the final words: "groq" | "on-device"


class VoiceListener:
    NO_SPEECH_S = 6.0     # armed but silent this long: give up
    MAX_UTT_S = 15.0      # one utterance can't run longer than this

    def __init__(self, on_event, cfg=CFG, on_level=None, on_listen=None, push_to_talk=True):
        self.cfg = cfg
        self.push_to_talk = push_to_talk
        self.armed = not push_to_talk
        self.on_listen = on_listen        # on_listen("start"|"end", reason)
        self._arm_req = None              # set from other threads, applied by the listen thread
        self.hints_fn = None              # () -> words visible on screen, to bias recognition
        self.on_event = on_event
        self.vad = webrtcvad.Vad(cfg.vad_aggressiveness)
        self.frames: queue.Queue = queue.Queue()
        self.frame_len = cfg.sample_rate * FRAME_MS // 1000
        self._stream = None
        self.stt = None
        self.on_level = on_level          # mic loudness 0..1, ~10 times a second, for the dashboard
        self._level_n, self._level_peak = 0, 0.0
        threading.Thread(target=self._run, daemon=True, name="listen").start()

    # ---- speech-to-text -------------------------------------------------------
    def load_model(self):
        kind = self.cfg.stt
        self.stt = {"vosk": VoskSTT, "whisper": WhisperSTT, "moonshine": MoonshineSTT,
                    "groq": GroqSTT}.get(kind, HybridSTT)(self.cfg)
        self.stt.hints_fn = self.hints_fn
        return self

    # ---- turns -----------------------------------------------------------------
    def arm(self):
        """Start listening for one utterance."""
        self._arm_req = "arm"

    def disarm(self, reason="cancelled"):
        self._arm_req = ("disarm", reason)

    def _take(self, text):
        """Words so far. A cumulative recognizer re-reads the whole utterance; others add the new part."""
        if getattr(self.stt, "cumulative", False):
            return self.stt.flush()
        return (text + " " + self.stt.flush()).strip()

    # ---- inputs --------------------------------------------------------------
    def start_mic(self):
        import sounddevice as sd

        def cb(indata, frames, t, status):
            self.frames.put((indata[:, 0].copy(), time.perf_counter()))

        self._stream = sd.InputStream(samplerate=self.cfg.sample_rate, channels=1, dtype="int16",
                                      blocksize=self.frame_len, callback=cb)
        self._stream.start()
        return self

    def feed_wav(self, path: str, realtime: bool = True):
        """Play a 16 kHz mono WAV into the pipeline as if it came from the mic."""
        with wave.open(path) as w:
            assert w.getframerate() == self.cfg.sample_rate and w.getnchannels() == 1
            pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16)
        start = time.perf_counter()
        for i in range(0, len(pcm) - self.frame_len + 1, self.frame_len):
            if realtime:
                due = start + (i / self.cfg.sample_rate)
                d = due - time.perf_counter()
                if d > 0:
                    time.sleep(d)
            self.frames.put((pcm[i:i + self.frame_len], time.perf_counter()))

    # ---- state machine ---------------------------------------------------------
    def _run(self):
        utt = 0
        speaking = False
        voiced_run = 0
        pre_roll: list = []
        text = ""
        silence_ms = 0
        last_voice_t = 0.0
        tentative_sent = False
        early = self.cfg.early_silence_ms
        armed_t = utt_t = 0.0

        def end_turn(reason):
            nonlocal speaking, pre_roll, voiced_run
            speaking, pre_roll, voiced_run = False, [], 0
            if self.push_to_talk and self.armed:
                self.armed = False
                if self.on_listen:
                    self.on_listen("end", reason)

        while True:
            chunk, t = self.frames.get()
            req, self._arm_req = self._arm_req, None
            if req == "arm" and self.push_to_talk and not self.armed:
                self.armed, armed_t, speaking, voiced_run, pre_roll = True, t, False, 0, []
                if self.on_listen:
                    self.on_listen("start", "")
            elif isinstance(req, tuple) and self.armed:
                end_turn(req[1])
            if len(chunk) != self.frame_len or self.stt is None or not self.armed:
                continue
            is_speech = self.vad.is_speech(chunk.tobytes(), self.cfg.sample_rate)
            if self.on_level:
                rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) / 32768
                self._level_peak = max(self._level_peak, min(1.0, rms * 8))
                self._level_n += 1
                if self._level_n >= 3:
                    self.on_level(round(self._level_peak, 3), bool(is_speech))
                    self._level_n, self._level_peak = 0, 0.0
            if not speaking:
                if self.push_to_talk and t - armed_t > self.NO_SPEECH_S:
                    end_turn("no_speech")
                    continue
                pre_roll = (pre_roll + [chunk])[-10:]
                voiced_run = voiced_run + 1 if is_speech else 0
                if voiced_run >= 3:
                    speaking, utt, utt_t = True, utt + 1, t
                    text, silence_ms, tentative_sent, last_voice_t = "", 0, False, t
                    self.stt.reset()
                    for c in pre_roll:
                        self.stt.feed(c)
                    self.on_event(VoiceEvent("speech_start", utt))
                continue

            self.stt.feed(chunk)   # recognition runs while the user is still talking
            if is_speech and hasattr(self.stt, "partial"):
                self._partial_n = getattr(self, "_partial_n", 0) + 1
                if self._partial_n % 10 == 0:          # live preview ~3 times a second
                    p = self.stt.partial()
                    if p:
                        self.on_event(VoiceEvent("partial", utt, p))
            too_long = self.push_to_talk and t - utt_t > self.MAX_UTT_S
            if is_speech and not too_long:
                if tentative_sent:   # user kept talking after a pause: old guess is void
                    self.on_event(VoiceEvent("speech_start", utt))
                    tentative_sent = False
                silence_ms, last_voice_t = 0, t
                continue

            silence_ms += FRAME_MS
            if early and hasattr(self.stt, "partial"):
                # fast guess from the instant draft; the accurate words come at final_silence_ms
                if not tentative_sent and silence_ms >= early and not too_long:
                    tentative_sent = True
                    if os.environ.get("AGENT_EARLY_SOURCE", "moonshine") == "moonshine":
                        draft = self.stt.early_read() if hasattr(self.stt, "early_read") else self._take("")
                    else:
                        draft = fix_command((self.stt.early() if hasattr(self.stt, "early") else self.stt.partial()).strip())
                    if draft:
                        self.on_event(VoiceEvent("tentative", utt, draft, last_voice_t))
                elif silence_ms >= self.cfg.final_silence_ms or too_long:
                    text = self._take(text)
                    if text:
                        self.on_event(VoiceEvent("final", utt, text, last_voice_t or t, getattr(self.stt, "used", None)))
                        end_turn("too_long" if too_long else "done")
                    else:
                        speaking, pre_roll, voiced_run = False, [], 0
                        if not self.push_to_talk or too_long:
                            end_turn("no_speech")
                continue
            if not tentative_sent and silence_ms >= self.cfg.tentative_silence_ms and not too_long:
                text = self._take(text)
                tentative_sent = True
                if text:
                    self.on_event(VoiceEvent("tentative", utt, text, last_voice_t))
            elif silence_ms >= self.cfg.final_silence_ms or too_long:
                if not tentative_sent:
                    text = self._take(text)
                if text:
                    self.on_event(VoiceEvent("final", utt, text, last_voice_t or t))
                    end_turn("too_long" if too_long else "done")
                else:   # a blip with no words: keep waiting (the 6 s timeout still applies)
                    speaking, pre_roll, voiced_run = False, [], 0
                    if not self.push_to_talk or too_long:
                        end_turn("no_speech")

COMMAND_WORDS = ("click, double-click, right-click, scroll down, scroll up, type, press enter, open, close, "
                 "new tab, menu, button, icon, settings, File, Edit, View, Submit, Cancel, OK, Save")


def command_prompt(screen_words=()):
    """Whisper's initial prompt: the words users say to Oko plus what is on screen right now."""
    seen, extra = set(), []
    for w in screen_words:
        k = w.lower()
        if len(k) > 2 and k not in seen and k not in COMMAND_WORDS.lower():
            seen.add(k)
            extra.append(w)
        if len(extra) >= 40:
            break
    return "Voice commands for a computer: " + COMMAND_WORDS + (". On screen: " + ", ".join(extra) if extra else "") + "."


# command words that speech models commonly mishear at the start of an instruction
_COMMAND_FIXES = [
    (re.compile(r"^(?:try to|try|right to|write|ride|white|rite) click\b", re.I), "right click"),
    (re.compile(r"^(?:double[- ]?click|dabble click|double quick)\b", re.I), "double click"),
    (re.compile(r"^(?:tape|types|tight|taip)\b", re.I), "type"),
    (re.compile(r"^(?:clique|clicks|klick|quick)\b", re.I), "click"),
    (re.compile(r"^(?:school|scroll it|scrawl)\b", re.I), "scroll"),
]


def fix_command(text: str) -> str:
    """Repair the command verb only; the rest of what was said is left alone."""
    for pat, rep in _COMMAND_FIXES:
        new = pat.sub(rep, text, count=1)
        if new != text:
            return new
    return text


def normalize_level(audio):
    """Bring quiet speech up to a steady level (max 8x) so the recognizer hears it clearly."""
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    return audio * min(8.0, 0.9 / peak) if peak > 1e-4 else audio


class VoskSTT:
    """Streaming recognizer: by the time the user stops, the words are already decoded."""

    def __init__(self, cfg):
        import vosk
        vosk.SetLogLevel(-1)
        self.vosk = vosk
        self.model = vosk.Model(cfg.vosk_model)
        self.reset()

    def reset(self):
        self.rec = self.vosk.KaldiRecognizer(self.model, 16000)

    def feed(self, chunk):
        self.rec.AcceptWaveform(chunk.tobytes())

    def flush(self) -> str:
        return json.loads(self.rec.FinalResult()).get("text", "")

    def partial(self) -> str:
        return json.loads(self.rec.PartialResult()).get("partial", "")


class WhisperSTT:
    """More accurate, but transcribes only after speech ends (~300 ms tiny, ~700 ms base on a laptop CPU)."""

    def __init__(self, cfg):
        from faster_whisper import WhisperModel
        self.model = WhisperModel(cfg.whisper_model, device="cpu", compute_type="int8", cpu_threads=cfg.cpu_threads,
                                  download_root=os.path.join(os.environ.get("HF_HOME", ".models"), "whisper"))
        self.model.transcribe(np.zeros(8000, np.float32), language="en")
        self.hints = None           # a fixed prompt (bake-off); otherwise built from hints_fn
        self.hints_fn = None
        self.reset()

    def reset(self):
        self.buf = []

    def feed(self, chunk):
        self.buf.append(chunk)

    def flush(self) -> str:
        if not self.buf:
            return ""
        audio = normalize_level(np.concatenate(self.buf).astype(np.float32) / 32768.0)
        if not getattr(self, "cumulative", False):
            self.buf = []
        prompt = self.hints
        if prompt is None:
            try:
                prompt = command_prompt(self.hints_fn() if self.hints_fn else ())
            except Exception:
                prompt = command_prompt()
        segs, _ = self.model.transcribe(audio, language="en", beam_size=1, without_timestamps=True,
                                        condition_on_previous_text=False, vad_filter=False,
                                        initial_prompt=prompt or None, temperature=0.0)
        segs = [x for x in segs if x.no_speech_prob < 0.6]
        text = " ".join(s.text.strip() for s in segs).strip()
        return text.rstrip(".!?,;: ")        # "Click the File menu." -> "Click the File menu"


class MoonshineSTT:
    """Moonshine (Useful Sensors): an on-device model built for short live commands. Its cost grows with
    the length of what you said (Whisper always pays for a 30 s window), so a 2 s command is read in
    ~0.2 s on a laptop CPU, about as accurately as Whisper. Measured on real voice: scripts/stt_bakeoff.py."""

    def __init__(self, cfg):
        from moonshine_onnx import MoonshineOnnxModel, load_tokenizer
        self.model = MoonshineOnnxModel(model_name=cfg.moonshine_model)
        self.tok = load_tokenizer()
        self.model.generate(np.zeros((1, 16000), np.float32))      # warm up
        self.hints_fn = None
        self.reset()

    def reset(self):
        self.buf = []

    def feed(self, chunk):
        self.buf.append(chunk)

    def flush(self) -> str:
        if not self.buf:
            return ""
        audio = normalize_level(np.concatenate(self.buf).astype(np.float32) / 32768.0)
        if not getattr(self, "cumulative", False):
            self.buf = []
        if len(audio) < 1600:            # under 0.1 s: nothing to read
            return ""
        t = time.perf_counter()
        text = self.tok.decode_batch(self.model.generate(audio[None, :].astype(np.float32)))[0].strip()
        self.last_ms = (time.perf_counter() - t) * 1000
        return fix_command(text.replace('"', "").rstrip(".!?,;: "))


class HybridSTT(MoonshineSTT):
    """Vosk streams a live preview while you talk; Moonshine re-reads the whole utterance at each pause
    and its words are the ones that run. Vosk runs on its own thread (it costs ~15 ms per 30 ms of audio
    on a laptop CPU), so the preview can never slow the listening loop down."""
    cumulative = True

    def __init__(self, cfg):
        super().__init__(cfg)
        self.draft = VoskSTT(cfg)
        self._q: queue.Queue = queue.Queue()
        self._partial = ""
        self._committed = ""          # draft words already finalised at an earlier pause
        threading.Thread(target=self._draft_loop, daemon=True, name="preview").start()

    def early(self, timeout=0.12) -> str:
        """The draft's complete words right now (its last word included), for the early guess."""
        box, done = {}, threading.Event()
        self._q.put(("early", box, done))
        done.wait(timeout)
        return box.get("text") or self._partial

    def _draft_loop(self):
        n = 0
        while True:
            item = self._q.get()
            if item is None:                  # reset
                self.draft.reset()
                self._partial, self._committed, n = "", "", 0
                continue
            if isinstance(item, tuple):       # early(): finish the current words now
                _, box, done = item
                last = json.loads(self.draft.rec.FinalResult()).get("text", "")
                self._committed = (self._committed + " " + last).strip()
                self._partial = box["text"] = self._committed
                done.set()
                continue
            if self._q.qsize() > 30:          # far behind: skip audio rather than lag
                continue
            self.draft.feed(item)
            n += 1
            if n % 8 == 0:
                self._partial = (self._committed + " " + self.draft.partial()).strip()

    def reset(self):
        super().reset()
        self._partial = ""
        if hasattr(self, "_q"):
            self._q.put(None)

    def feed(self, chunk):
        super().feed(chunk)
        self._q.put(chunk)

    def partial(self) -> str:
        return self._partial


class GroqSTT(HybridSTT):
    """Whisper large-v3-turbo on Groq's free cloud for the words that run, primed with the command words
    and the words on screen. The on-device pieces stay: the Vosk live preview, the early Moonshine guess,
    and Moonshine as the automatic fallback when Groq is slow, offline, rate-limited or has no key."""
    URL = "https://api.groq.com/openai/v1/audio/transcriptions"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.cfg = cfg
        import requests
        self.key = os.environ.get("GROQ_API_KEY", "")
        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {self.key}"
        self.used = "groq"                     # who read the last command: "groq" | "on-device"
        self.hints = None                      # a fixed prompt (bake-off); otherwise built from hints_fn
        self.last_error = ""
        self.cool_until = 0.0                  # after a rate-limit reply, skip Groq until then
        threading.Thread(target=self._keep_warm, daemon=True, name="groq-warm").start()

    def _keep_warm(self):
        """One tiny transcription at start-up (Groq's first request is slow), then a free call every
        30 s keeps the TLS connection open, so a command pays no handshake."""
        if self.key:
            try:
                self.http.post(self.URL, files={"file": ("warm.wav", self._wav(np.zeros(8000, np.float32)), "audio/wav")},
                               data={"model": self.cfg.groq_model, "language": "en", "response_format": "json"}, timeout=10)
            except Exception:
                pass
        while True:
            try:
                self.http.get("https://api.groq.com/openai/v1/models", timeout=5)
            except Exception:
                pass
            time.sleep(30)

    def _wav(self, audio_f32):
        import io
        pcm = (np.clip(audio_f32, -1, 1) * 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(self.cfg.sample_rate)
            w.writeframes(pcm.tobytes())
        return buf.getvalue()

    def flush(self) -> str:
        if not self.buf:
            return ""
        audio = normalize_level(np.concatenate(self.buf).astype(np.float32) / 32768.0)
        if len(audio) < 1600:
            return ""
        if self.key and time.time() >= self.cool_until:
            t = time.perf_counter()
            try:
                prompt = self.hints or command_prompt(self.hints_fn() if self.hints_fn else ())
                r = self.http.post(self.URL, files={"file": ("command.wav", self._wav(audio), "audio/wav")},
                                   data={"model": self.cfg.groq_model, "language": "en", "temperature": "0",
                                         "response_format": "json", "prompt": prompt[:800]},
                                   timeout=self.cfg.groq_timeout_ms / 1000)
                if r.status_code == 429:           # free-tier limit: use the on-device model for a bit
                    try:
                        wait = float(r.headers.get("retry-after", "10"))
                    except ValueError:
                        wait = 10.0
                    self.cool_until = time.time() + min(max(wait, 2.0), 60.0)
                r.raise_for_status()
                text = r.json().get("text", "").strip()
                self.last_ms = (time.perf_counter() - t) * 1000
                self.used, self.last_error = "groq", ""
                return fix_command(text.replace('"', "").rstrip(".!?,;: "))
            except Exception as e:
                self.last_error = f"{type(e).__name__}: {str(e)[:120]}"
                print(f"groq failed ({self.last_error}), used on-device", flush=True)
        self.used = "on-device"
        return super().flush()

    def early_read(self) -> str:
        """The early guess always comes from the on-device model (fast, free, no quota)."""
        return super().flush()
