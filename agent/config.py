"""All tunables in one place. Override any of them with environment variables."""
import os
from dataclasses import dataclass

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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
    hedge_ms: int = _env("AGENT_HEDGE_MS", 1200, int)        # send a backup request if nothing arrived by then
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
    tentative_silence_ms: int = _env("AGENT_TENTATIVE_MS", 150, int)  # start speculative inference
    final_silence_ms: int = _env("AGENT_FINAL_MS", 400, int)          # commit the utterance
    stt: str = _env("AGENT_STT", "vosk")                  # vosk (streaming, fast) | whisper
    vosk_model: str = _env("AGENT_VOSK_MODEL", os.path.join(_ROOT, "models", "vosk-model-small-en-us-0.15"))
    whisper_model: str = _env("AGENT_WHISPER", "tiny.en")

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
