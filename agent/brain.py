"""Inference: one warm connection, streamed output, one line = one action.

Two providers behind the same small interface, picked with AGENT_PROVIDER:
  gemini     Google Gemini (free tier), default
  anthropic  Claude
Both pipelines (concurrent and baseline) always use the same provider and model.
"""
import asyncio
import base64
import time

from .actions import parse_line
from .config import CFG, FLAGS

SYSTEM = """You control Google Chrome on a Windows computer for a user who speaks instructions.
You see the current screen as an image. Reply ONLY with action lines, one per line, no prose, no code fences:

CLICK {target}      left click
DCLICK {target}     double click
RCLICK {target}     right click
TYPE text      type text
KEY combo      e.g. enter, ctrl+l, alt+tab, win
SCROLL n       n>0 down, n<0 up
WAIT ms        pause
NEXT           stop here; you will get a fresh screenshot to continue
DONE           the instruction is complete

Rules:
- {coords}
- Put the most important action first. Be brief: usually 1-3 lines.
- If the result of an action must be seen before deciding more (a menu opens, a page loads), end with NEXT.
- End with DONE once the instruction is satisfied. If it is already satisfied, reply DONE.
- If the user corrected themselves mid-sentence ("click X, no, Y"), follow the final intent.
- "Close <site or page>" in a browser means close THAT TAB: KEY ctrl+w if it is the active tab, otherwise click the small x on that tab.
  Never click a window's own close button (top-right corner) or press alt+f4 unless the user asks to close the window, app or browser itself."""

COORDS = {
    # Claude is accurate with absolute pixels of the image it sees.
    "pixels": ("x y", "x y are absolute pixels in the image you see, aimed at the centre of the target."),
    # Gemini is trained to ground objects as boxes [ymin, xmin, ymax, xmax] normalised to 0-1000;
    # asking for the box and clicking its centre is more accurate than asking for a point.
    "box1000": ("ymin xmin ymax xmax", "For clicks give the bounding box of the target element as ymin xmin ymax xmax, "
                "normalised to 0-1000 (0,0 is the top-left corner, 1000,1000 the bottom-right). "
                "The click lands at the centre of the box."),
}


def system_prompt(mode):
    target, rule = COORDS[mode]
    return SYSTEM.format(target=target, coords=rule)


def user_text(instruction, size, history):
    text = f"Instruction: {instruction}\nImage size: {size[0]}x{size[1]}"
    if history:
        text += "\nAlready done for this instruction: " + "; ".join(history)
    return text


def coord_scale(frame, mode):
    """Model coordinates -> screen pixels."""
    if mode == "box1000":
        return frame.size[0] * frame.scale / 1000, frame.size[1] * frame.scale / 1000
    return frame.scale, frame.scale


class LineParser:
    """Feeds streamed text, yields Actions for every completed line."""

    def __init__(self, sx, sy):
        self.sx, self.sy, self.buf = sx, sy, ""

    def feed(self, text):
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            a = parse_line(line, self.sx, self.sy)
            if a:
                yield a

    def flush(self):
        if self.buf.strip():
            a = parse_line(self.buf, self.sx, self.sy)
            self.buf = ""
            if a:
                yield a


# ---- providers -----------------------------------------------------------------

class GeminiProvider:
    coords = "box1000"

    def __init__(self, cfg):
        from google import genai
        from google.genai import types
        self.cfg, self.types = cfg, types
        self.genai = genai
        self.client = genai.Client()
        self.system = system_prompt(self.coords)

    def _config(self):
        t = self.types
        return t.GenerateContentConfig(
            system_instruction=self.system,
            max_output_tokens=self.cfg.max_tokens,
            thinking_config=t.ThinkingConfig(thinking_level=self.cfg.thinking_level),
            media_resolution=getattr(t.MediaResolution, f"MEDIA_RESOLUTION_{self.cfg.media_resolution.upper()}"),
        )

    def _contents(self, jpeg_b64, text):
        return [self.types.Part.from_bytes(data=base64.b64decode(jpeg_b64), mime_type="image/jpeg"), text]

    async def warm(self):
        await self.client.aio.models.get(model=self.cfg.model)  # free metadata call

    async def stream(self, jpeg_b64, text, usage, fresh=False, model=None):
        client = self.genai.Client() if fresh else self.client
        try:
            async for chunk in await client.aio.models.generate_content_stream(
                    model=model or self.cfg.model, contents=self._contents(jpeg_b64, text), config=self._config()):
                if chunk.usage_metadata:
                    u = chunk.usage_metadata
                    usage["input_tokens"] = u.prompt_token_count or 0
                    usage["output_tokens"] = (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)
                if chunk.text:
                    yield chunk.text
        finally:
            if fresh:
                await client.aio.aclose()

    def complete_sync(self, jpeg_b64, text, usage, model=None):
        client = self.genai.Client()  # fresh client per command, as a simple script would
        try:
            r = client.models.generate_content(model=model or self.cfg.model,
                                               contents=self._contents(jpeg_b64, text), config=self._config())
            if r.usage_metadata:
                usage["input_tokens"] = r.usage_metadata.prompt_token_count or 0
                usage["output_tokens"] = ((r.usage_metadata.candidates_token_count or 0)
                                          + (r.usage_metadata.thoughts_token_count or 0))
            return r.text or ""
        finally:
            client.close()

    async def close(self):
        await self.client.aio.aclose()


class AnthropicProvider:
    coords = "pixels"

    def __init__(self, cfg):
        import anthropic
        self.cfg, self.anthropic = cfg, anthropic
        self.client = anthropic.AsyncAnthropic(http_client=anthropic.DefaultAioHttpClient())
        self.system = [{"type": "text", "text": system_prompt(self.coords),
                        "cache_control": {"type": "ephemeral"}}]

    def _kwargs(self):
        # Haiku can run with thinking off; other current models take the lowest effort instead
        if self.cfg.model.startswith("claude-haiku"):
            return {"thinking": {"type": "disabled"}}
        return {"output_config": {"effort": "low"}}

    def _messages(self, jpeg_b64, text):
        return [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": jpeg_b64}},
            {"type": "text", "text": text}]}]

    async def warm(self):
        await self.client.models.retrieve(self.cfg.model)

    async def stream(self, jpeg_b64, text, usage, fresh=False, model=None):
        a = self.anthropic
        client = a.AsyncAnthropic(http_client=a.DefaultAioHttpClient()) if fresh else self.client
        try:
            async with client.messages.stream(model=model or self.cfg.model, max_tokens=self.cfg.max_tokens,
                                              system=self.system, messages=self._messages(jpeg_b64, text),
                                              **self._kwargs()) as s:
                async for t in s.text_stream:
                    yield t
                u = (await s.get_final_message()).usage
                usage["input_tokens"], usage["output_tokens"] = u.input_tokens, u.output_tokens
        finally:
            if fresh:
                await client.close()

    def complete_sync(self, jpeg_b64, text, usage, model=None):
        client = self.anthropic.Anthropic()
        try:
            r = client.messages.create(model=model or self.cfg.model, max_tokens=self.cfg.max_tokens, system=self.system,
                                       messages=self._messages(jpeg_b64, text), **self._kwargs())
            usage["input_tokens"], usage["output_tokens"] = r.usage.input_tokens, r.usage.output_tokens
            return "".join(b.text for b in r.content if b.type == "text")
        finally:
            client.close()

    async def close(self):
        await self.client.close()


def make_provider(cfg=CFG):
    return GeminiProvider(cfg) if cfg.provider == "gemini" else AnthropicProvider(cfg)


# ---- the brain the concurrent pipeline uses ------------------------------------

class Brain:
    """Keeps one client (and its connection) warm and turns streamed text into actions."""

    def __init__(self, cfg=CFG):
        self.cfg = cfg
        self.p = make_provider(cfg)
        self._warm_task = None

    async def start(self):
        await self.warm()
        self._warm_task = asyncio.create_task(self._keep_warm())
        return self

    async def warm(self):
        try:
            await self.p.warm()
        except Exception:
            pass

    async def _keep_warm(self):
        while True:
            await asyncio.sleep(20)
            if FLAGS["warm"]:
                await self.warm()

    async def close(self):
        if self._warm_task:
            self._warm_task.cancel()
        await self.p.close()

    async def stream_actions(self, instruction, frame, history, stats: dict):
        """Yield Actions as soon as each line is complete."""
        parser = LineParser(*coord_scale(frame, self.p.coords))
        text = user_text(instruction, frame.size, history)
        usages: dict = {}
        stats["t_request"] = time.perf_counter()
        try:
            async for chunk in self._hedged(frame.jpeg_b64, text, usages, stats):
                if "t_first_token" not in stats:
                    stats["t_first_token"] = time.perf_counter()
                for a in parser.feed(chunk):
                    yield a
            for a in parser.flush():
                yield a
        finally:
            for u in usages.values():
                stats["input_tokens"] = stats.get("input_tokens", 0) + u.get("input_tokens", 0)
                stats["output_tokens"] = stats.get("output_tokens", 0) + u.get("output_tokens", 0)

    async def _hedged(self, jpeg_b64, text, usages, stats):
        """Stream from the first request that starts answering.

        Free-tier latency has a long tail (most replies start in ~1 s, a few take 10 s+).
        If nothing has arrived after `hedge_ms`, a second identical request is sent and
        whichever starts first wins; the other is cancelled. If a request fails before
        answering (rate limit, "model overloaded"), the retry goes to the fallback model.
        """
        shared: asyncio.Queue = asyncio.Queue()
        tasks: list[asyncio.Task] = []

        async def pump(i, model):
            usages[i] = {}
            try:
                async for t in self.p.stream(jpeg_b64, text, usages[i], fresh=not FLAGS["warm"], model=model):
                    await shared.put((i, "t", t))
                await shared.put((i, "end", None))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                await shared.put((i, "err", e))

        def launch(model):
            tasks.append(asyncio.create_task(pump(len(tasks), model)))

        launch(self.cfg.model)
        winner, failed = None, set()
        hedge_s = self.cfg.hedge_ms / 1000
        try:
            while True:
                can_hedge = winner is None and len(tasks) == 1 and FLAGS["hedge"]
                try:
                    i, kind, val = await asyncio.wait_for(shared.get(), hedge_s if can_hedge else None)
                except TimeoutError:
                    stats["hedged"] = True
                    launch(self.cfg.model)
                    continue
                if winner is None:
                    if kind == "err":
                        failed.add(i)
                        if len(tasks) < self.cfg.max_attempts:
                            stats["retried"] = True
                            launch(self.cfg.fallback_model or self.cfg.model)
                        elif len(failed) == len(tasks):
                            raise val
                        continue
                    winner = i
                    for j, t in enumerate(tasks):
                        if j != i:
                            t.cancel()
                    stats["winner_attempt"] = i
                if i != winner:
                    continue
                if kind == "t":
                    yield val
                elif kind == "end":
                    return
                else:
                    raise val
        finally:
            for t in tasks:
                t.cancel()
