"""Listening loop: microphone (or a WAV file) -> VAD -> streaming speech-to-text -> events.

Two end-of-speech moments:
  * tentative (~210 ms of silence): transcribe now and let the agent start
    thinking speculatively. Actions are held back.
  * final (~480 ms of silence): commit. If the user spoke again in between,
    the speculative run is cancelled and the full sentence is used instead.

This is how "the user changed the instruction mid-sentence" is handled: any new
speech cancels whatever was planned from the old words.
"""
import json
import os
import queue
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


class VoiceListener:
    def __init__(self, on_event, cfg=CFG, on_level=None):
        self.cfg = cfg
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
        self.stt = VoskSTT(self.cfg) if self.cfg.stt == "vosk" else WhisperSTT(self.cfg)
        return self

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
        while True:
            chunk, t = self.frames.get()
            if len(chunk) != self.frame_len or self.stt is None:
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
                pre_roll = (pre_roll + [chunk])[-10:]
                voiced_run = voiced_run + 1 if is_speech else 0
                if voiced_run >= 3:
                    speaking, utt = True, utt + 1
                    text, silence_ms, tentative_sent, last_voice_t = "", 0, False, t
                    self.stt.reset()
                    for c in pre_roll:
                        self.stt.feed(c)
                    self.on_event(VoiceEvent("speech_start", utt))
                continue

            self.stt.feed(chunk)   # recognition runs while the user is still talking
            if is_speech:
                if tentative_sent:   # user kept talking after a pause: old guess is void
                    self.on_event(VoiceEvent("speech_start", utt))
                    tentative_sent = False
                silence_ms, last_voice_t = 0, t
                continue

            silence_ms += FRAME_MS
            if not tentative_sent and silence_ms >= self.cfg.tentative_silence_ms:
                text = (text + " " + self.stt.flush()).strip()
                tentative_sent = True
                if text:
                    self.on_event(VoiceEvent("tentative", utt, text, last_voice_t))
            elif silence_ms >= self.cfg.final_silence_ms:
                speaking = False
                pre_roll, voiced_run = [], 0
                if not tentative_sent:
                    text = (text + " " + self.stt.flush()).strip()
                if text:
                    self.on_event(VoiceEvent("final", utt, text, last_voice_t))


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


class WhisperSTT:
    """More accurate, but transcribes only after speech ends (~300 ms tiny, ~700 ms base on a laptop CPU)."""

    def __init__(self, cfg):
        from faster_whisper import WhisperModel
        self.model = WhisperModel(cfg.whisper_model, device="cpu", compute_type="int8",
                                  download_root=os.path.join(os.environ.get("HF_HOME", ".models"), "whisper"))
        self.model.transcribe(np.zeros(8000, np.float32), language="en")
        self.reset()

    def reset(self):
        self.buf = []

    def feed(self, chunk):
        self.buf.append(chunk)

    def flush(self) -> str:
        if not self.buf:
            return ""
        audio = np.concatenate(self.buf).astype(np.float32) / 32768.0
        self.buf = []
        segs, _ = self.model.transcribe(audio, language="en", beam_size=1, without_timestamps=True,
                                        condition_on_previous_text=False, vad_filter=False)
        return " ".join(s.text.strip() for s in segs).strip()
