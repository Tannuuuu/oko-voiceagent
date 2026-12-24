"""All tunables in one place. Override any of them with environment variables."""
import os
from dataclasses import dataclass

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# speech models download next to Oko (models/hf), never into the user's profile on C:
if not os.environ.get("GROQ_API_KEY") and os.environ.get("GROK_API_KEY", "").startswith("gsk_"):
    os.environ["GROQ_API_KEY"] = os.environ["GROK_API_KEY"]      # a common misspelling of the variable
os.environ.setdefault("HF_HOME", os.path.join(_ROOT, "models", "hf"))
# Once the speech model is on disk, never ask huggingface.co about it again: that online check can hang
# for over a minute and makes Oko slow to start. The first run (no model yet) still downloads it.
if os.path.isdir(os.path.join(os.environ["HF_HOME"], "hub", "models--UsefulSensors--moonshine")):
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def _env(name, default, cast=str):
    v = os.environ.get(name)
    return cast(v) if v is not None else default


DEFAULT_MODELS = {"gemini": "gemini-3.1-flash-lite", "anthropic": "claude-haiku-5-5"}
FALLBACK_MODELS = {"gemini": "gemini-3.5-flash-lite", "anthropic": "claude-haiku-5-5"}


@dataclass(frozen=True)
class Config:
    # Model. Both pipelines always use the same provider and model.
    # gemini (free tier, default) or anthropic (Claude Haiku 5.5).
    provider: str = _env("AGENT_PROVIDER", "gemini")
    model: str = _env("AGENT_MODEL", "")            # empty = provider default below
    thinking_level: str = _env("AGENT_THINKING", "minimal")   # gemini: minimal|low|medium|high
    max_tokens: int = _env("AGENT_MAX_TOKENS", 256, int)
    media_resolution: str = _env("AGENT_MEDIA_RES", "low")  # gemini image detail: low|medium|high      # gemini counts thinking tokens here too

    fallback_model: str = _env("AGENT_FALLBACK_MODEL", "")   # used when a request fails (overloaded, rate limit)
    hedge_ms: int = _env("AGENT_HEDGE_MS", 900, int)        # send a backup request if nothing arrived by then
    max_attempts: int = _env("AGENT_MAX_ATTEMPTS", 3, int)

    def __post_init__(self):
        if not self.model:
            object.__setattr__(self, "model", DEFAULT_MODELS[self.provider])
        if not self.fallback_model:
            object.__setattr__(self, "fallback_model", FALLBACK_MODELS[self.provider])

    # Perception
    capture_fps: int = _env("AGENT_CAPTURE_FPS", 30, int)     # how often we look
    model_width: int = _env("AGENT_MODEL_WIDTH", 1024, int)   # width of the image the model sees
    jpeg_quality: int = _env("AGENT_JPEG_QUALITY", 70, int)
    change_threshold: float = _env("AGENT_CHANGE_THRESHOLD", 2.0, float)  # mean abs diff on 64x36 thumb

    # Voice
    sample_rate: int = 16000
    vad_aggressiveness: int = _env("AGENT_VAD", 2, int)
    # Pauses that end an utterance. Moonshine needs ~0.36 s of trailing silence to read the last word
    # reliably (bench/voice_samples: 9/12 exact at 150 ms, 11/12 at 360+ ms); Vosk can go earlier.
    tentative_silence_ms: int = _env("AGENT_TENTATIVE_MS", 360 if os.environ.get("AGENT_STT", "groq" if os.environ.get("GROQ_API_KEY") else "hybrid") in ("hybrid", "moonshine", "groq") else 150, int)
    final_silence_ms: int = _env("AGENT_FINAL_MS", 420 if os.environ.get("AGENT_STT", "groq" if os.environ.get("GROQ_API_KEY") else "hybrid") in ("hybrid", "moonshine", "groq") else 400, int)
    # hybrid only: guess at this short pause (Moonshine on the words so far; AGENT_EARLY_SOURCE=vosk for the draft) and start the model early;
    # the accurate (Moonshine) words at final_silence_ms keep the guess if they agree. 0 = off.
    groq_model: str = _env("AGENT_GROQ_MODEL", "whisper-large-v3-turbo")
    groq_timeout_ms: int = _env("AGENT_GROQ_TIMEOUT_MS", 1200, int)
    early_silence_ms: int = _env("AGENT_EARLY_MS", 210 if os.environ.get("AGENT_STT", "groq" if os.environ.get("GROQ_API_KEY") else "hybrid") in ("hybrid", "groq") else 0, int)
    stt: str = _env("AGENT_STT", "groq" if os.environ.get("GROQ_API_KEY") else "hybrid")                # hybrid (Vosk preview + Moonshine words) | moonshine | whisper | vosk
    moonshine_model: str = _env("AGENT_MOONSHINE", "base")
    vosk_model: str = _env("AGENT_VOSK_MODEL", os.path.join(_ROOT, "models", "vosk-model-small-en-us-0.15"))
    whisper_model: str = _env("AGENT_WHISPER", "base.en")
    cpu_threads: int = _env("AGENT_STT_THREADS", 6, int)

    # Execution safety
    stale_patch_px: int = _env("AGENT_STALE_PATCH", 48, int)          # half-size of patch checked before click
    stale_threshold: float = _env("AGENT_STALE_THRESHOLD", 18.0, float)
    max_steps: int = _env("AGENT_MAX_STEPS", 6, int)                  # re-plan rounds per instruction


CFG = Config()

# Latency techniques, each switchable so the benchmark can measure what it saves.
# (Mutable on purpose: the benchmark's --ablate flips one at a time.)
FLAGS = {
    "warm": True,        # reuse one keep-alive connection
    "preencode": True,   # use the frame the observer already encoded
    "stream": True,      # run each action as soon as its line streams in
    "speculate": True,   # start thinking at the short pause, commit at the long one
    "fastpath": True,    # commands that need no screen skip the model
    "hedge": True,       # backup request when the first is slow to start
    "local": True,       # "click <visible text>" resolved by on-device OCR, no model call
}
