// Oko dashboard: one WebSocket for live events, REST for history, controls and benchmarks.
const $ = (id) => document.getElementById(id);
// Replay mode: the public demo site has no agent behind it, so it plays a recorded session instead.
const REPLAY = new URLSearchParams(location.search).has("replay")
  || !["127.0.0.1", "localhost"].includes(location.hostname);
const SEGMENTS = [
  ["transcript_ms", "speech to text", "#b9c3f5"],
  ["request_ms", "request out", "#9fb0f7"],
  ["first_token_ms", "first token", "#7b93f6"],
  ["first_action_ms", "first action", "#3fbf83"],
  ["total_ms", "finished", "#c9cde0"],
];
const PATH = { local: "On-device", keys: "Instant", model: "AI model" };
const IDLE_SAY = "Listen. See.<br>Act.";
const IDLE_DESC = "Tap the orb, press <kbd>Space</kbd>, or <kbd>Ctrl</kbd>+<kbd>Space</kbd> from any app, then speak. Oko stops listening when you stop talking.";
const fmt = (v) => v == null ? "—" : (v < 1000 ? `${v} ms` : `${(v / 1000).toFixed(2)} s`);

let status = {};
let screen = { w: 1920, h: 1080 };
let run = null;          // the command in flight
let listening = false;
let timer = null, timerStart = 0, idleTimer = null;

// ---------------- websocket ----------------
function connect() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => resetUI(false);
  ws.onmessage = (m) => handle(JSON.parse(m.data));
  ws.onclose = () => { setMood("off", "RECONNECTING"); setTimeout(connect, 1000); };
}

function handle(ev) {
  switch (ev.type) {
    case "status": renderStatus(ev); if (ev.why) toast(`Paused: ${ev.why}`); break;
    case "level": OkoBlob.set({ level: ev.v }); break;
    case "listen_start": onListenStart(); break;
    case "listen_end": onListenEnd(ev.why); break;
    case "speech_start":
      if (!listening) onListenStart();
      break;
    case "transcript":
      if (ev.partial) { if (listening || !run) setSay(ev.text, "tentative"); break; }   // live preview only
      setSay(ev.text, ev.final ? "" : "tentative");
      step("listen", "on");
      step("hear", "on", ev.final ? `${ev.ms} ms${ev.stt ? " · " + (ev.stt === "groq" ? "Groq Whisper" : "on-device") : ""}` : "");
      if (ev.final) setDesc("Got it.");
      break;
    case "plan_started": startRun(ev); break;
    case "first_token": step("find", "on", `${ev.ms} ms`); break;
    case "action": addAction(ev); break;
    case "stale":
      if (ev.x != null) ping(ev.x, ev.y, true);
      setMood("thinking", "RE-PLANNING");
      setDesc("The screen moved under the target, so Oko is looking again.");
      break;
    case "cancelled":
      addLine(`cancelled · ${ev.why}`, "cancel");
      $("say").classList.add("cancelled");
      setMood("idle", "CANCELLED");
      break;
    case "error":
      addLine(ev.message, "error");
      setMood("error", "ERROR");
      setDesc(ev.message.slice(0, 140));
      break;
    case "done": finishRun(ev); break;
    case "frame": frame(ev); break;
    case "focus": showTarget(ev.target, true); break;
  }
}

// ---------------- mood: state label + blob + body class ----------------
function setMood(mood, label) {
  $("state").textContent = label;
  document.body.classList.remove("listening", "thinking", "acting", "done", "error");
  if (["listening", "thinking", "acting", "done", "error"].includes(mood)) document.body.classList.add(mood);
  OkoBlob.set({ state: status.paused ? "off" : mood });
  clearTimeout(idleTimer);
  if (mood === "done" || mood === "error") idleTimer = setTimeout(() => { if (!listening && !run) setMood("idle", "READY"); }, 3500);
}

function setSay(text, cls) {
  const s = $("say");
  s.textContent = text;
  s.className = "say" + (cls ? " " + cls : "");
}
const setDesc = (html) => ($("desc").innerHTML = html);

function step(name, state, label) {
  const li = document.querySelector(`[data-step="${name}"]`);
  if (!li) return;
  li.classList.remove("active", "on", "skipped");
  if (state) li.classList.add(state);
  if (label !== undefined) li.querySelector("small").textContent = label;
}
function resetSteps() { ["listen", "hear", "find", "act", "done"].forEach((s) => step(s, null, "")); }

// ---------------- listening turn ----------------
function onListenStart() {
  listening = true;
  run = null;
  resetSteps();
  step("listen", "active");
  setSay("Listening…", "tentative");
  setDesc("Speak your command. Oko stops listening when you stop talking.");
  setMood("listening", "LISTENING");
  $("talk").textContent = "LISTENING · TAP TO STOP";
  $("voice-btn").textContent = "Stop listening";
  $("badge").hidden = true;
  timerStart = performance.now();
  clearInterval(timer);
  timer = setInterval(() => {
    const s = Math.floor((performance.now() - timerStart) / 1000);
    $("timer").textContent = `00:${String(s).padStart(2, "0")}`;
  }, 250);
}

function onListenEnd(why) {
  listening = false;
  clearInterval(timer);
  $("talk").textContent = status.mic === false ? "MIC OFF · TYPE BELOW" : "TAP TO SPEAK";
  $("voice-btn").textContent = "Start voice command";
  if (why === "done" || why === "too_long") {
    step("listen", "on");
    if (!run) setMood("thinking", "THINKING");
    return;
  }
  resetSteps();
  if (why === "no_speech") {
    setSay("Didn't catch that.", "tentative");
    setDesc("Nothing was heard. Tap the orb and try again, a little closer to the mic.");
    setMood("error", "NO SPEECH");
  } else {
    $("say").className = "say";
    $("say").innerHTML = IDLE_SAY;
    setDesc(IDLE_DESC);
    setMood("idle", "READY");
  }
}

async function toggleListen() {
  if (REPLAY) { toast(RECORDED); return; }
  if (status.mic === false) { toast("The microphone is off. Type the command below."); $("cmdText").focus(); return; }
  if (status.paused) { toast("Paused. Press Resume first."); return; }
  await api("/api/listen", { action: listening ? "stop" : "start" });
}

// ---------------- a command ----------------
function startRun(ev) {
  run = { n: 0, grounding: ev.grounding };
  ["find", "act", "done"].forEach((x) => step(x, null, ""));   // a new command starts clean
  $("actions").innerHTML = "";
  $("empty-actions").hidden = true;
  if ($("say").textContent !== ev.instruction) {   // typed commands have no transcript
    setSay(ev.instruction, "");
    step("listen", "skipped", "typed");
    step("hear", "on", "0 ms");
  }
  $("say").classList.remove("tentative", "cancelled");
  const b = $("badge");
  b.hidden = false;
  b.className = "badge " + (ev.mode === "baseline" ? "model" : ev.grounding);
  b.textContent = ev.mode === "baseline" ? "Baseline loop" : PATH[ev.grounding] || "AI model";
  if (ev.grounding === "model") {
    step("find", "active");
    setDesc(ev.mode === "baseline" ? "Traditional loop: screenshot, wait for the full reply, then act." : "Asking the vision model where that is.");
    setMood("thinking", "THINKING");
  } else {
    step("find", "on", ev.grounding === "local" ? "on-device" : "instant");
    setDesc(ev.grounding === "local" ? "Found it in the on-screen text. No model call needed." : "A direct command. No screen or model needed.");
    setMood("acting", "ACTING");
  }
}

function addAction(ev) {
  if (!run) run = { n: 0 };
  if (!ev.stale) {
    run.n += 1;
    if (run.n === 1) { step("find", "on"); step("act", "on", `${ev.at_ms} ms`); }
    setMood("acting", "ACTING");
  }
  addLine(`${ev.op} ${ev.args}`.trim() + (ev.stale ? "  · screen moved, re-planning" : ""), ev.stale ? "stale" : "", ev.at_ms,
    ev.stale ? null : (ev.performed === false ? "preview" : ev.performed ? "done" : null));
  if (ev.x != null) ping(ev.x, ev.y, ev.stale);
}

function addLine(text, cls, ms, tag) {
  $("empty-actions").hidden = true;
  const li = document.createElement("li");
  li.className = cls || "";
  li.innerHTML = `<span class="n">${String($("actions").children.length + 1).padStart(2, "0")}</span><span class="a"></span><span class="t">${ms != null ? "+" + ms + " ms" : ""}${tag ? `<span class="tag ${tag}">${tag === "done" ? "performed" : "preview only"}</span>` : ""}</span>`;
  li.querySelector(".a").textContent = text;
  $("actions").appendChild(li);
  const card = li.closest(".card");
  card.scrollTop = card.scrollHeight;   // scroll the log, never the page
}

function finishRun(r) {
  const ok = r.status !== "error" && r.first_action_ms != null;
  step("done", ok ? "on" : "skipped", ok ? fmt(r.total_ms) : "");
  const preview = ok && status.dry_run && !REPLAY;
  setMood(ok ? "done" : "error", preview ? "PREVIEWED" : ok ? "DONE" : (r.status === "error" ? "ERROR" : "NO ACTION"));
  if (preview) setDesc(`Safe mode: this is what Oko would have done (${fmt(r.first_action_ms)}). Switch Actions to <b>Live</b> to perform it.`);
  else if (ok) setDesc(`Done in ${fmt(r.first_action_ms)} from the end of your sentence.` + (r.first_action_ms < 1000 ? " Under the 1 s target." : ""));
  else if (r.error) setDesc(r.error.slice(0, 140));
  renderLatency(r);
  prependHistory(r, true);
  run = null;
}

function renderLatency(r) {
  const v = r.first_action_ms, n = $("lat-num");
  if (v == null) { n.textContent = "—"; n.className = "lat-num mono"; $("verdict").textContent = ""; return; }
  n.textContent = fmt(v);
  n.className = "lat-num mono " + (v < 1000 ? "fast" : "slow");
  $("verdict").textContent = v < 1000 ? "under 1 s" : "over 1 s";
  const span = Math.max(1600, (r.total_ms || v) * 1.05);
  const bars = $("waterfall");
  bars.innerHTML = "";
  const legend = [];
  let prev = 0;
  for (const [key, name, color] of SEGMENTS) {
    const x = r[key];
    if (x == null || x < prev) continue;
    const i = document.createElement("i");
    i.style.left = (prev / span * 100) + "%";
    i.style.width = Math.max(0.5, (x - prev) / span * 100) + "%";
    i.style.background = color;
    i.title = `${name}: ${x} ms`;
    bars.appendChild(i);
    legend.push(`<span><i style="background:${color}"></i>${name} <b>${x}</b></span>`);
    prev = x;
  }
  $("target").style.left = (1000 / span * 100) + "%";
  const extra = [];
  if (r.spec_kept) extra.push("started before you finished");
  if (r.hedged) extra.push("backup request won");
  if (r.retried) extra.push("retried on fallback model");
  if (r.stale_replans) extra.push(`${r.stale_replans} stale re-plan${r.stale_replans > 1 ? "s" : ""}`);
  $("legend").innerHTML = legend.join("") + (extra.length ? `<span>${extra.join(" · ")}</span>` : "");
}

// ---------------- screen: two images cross-fade, so frames never flicker ----------------
let front = "shotA";
function frame(ev) {
  screen = { w: ev.w, h: ev.h };
  const back = front === "shotA" ? "shotB" : "shotA";
  const img = $(back);
  img.onload = () => { img.style.opacity = 1; $(front).style.opacity = 0; front = back; };
  img.src = "data:image/jpeg;base64," + ev.jpeg;
  $("noshot").hidden = true;
}

function ping(x, y, stale) {
  const box = $("clicks");
  box.querySelectorAll(".ping").forEach((o) => o.remove());
  const p = document.createElement("span");
  p.className = "ping" + (stale ? " stale" : "");
  p.style.left = (x / screen.w * 100) + "%";
  p.style.top = (y / screen.h * 100) + "%";
  box.appendChild(p);
}

function showTarget(name, acting) {
  const t = $("app-target");
  t.hidden = !name || REPLAY;
  t.textContent = (acting ? "Acting on " : "Target: ") + name;
}

// ---------------- status, history, stats ----------------
function renderStatus(s) {
  status = s;
  $("model").textContent = s.model || "";
  document.querySelectorAll(".live-seg button").forEach((b) => b.setAttribute("aria-checked", String((b.dataset.live === "1") === !s.dry_run)));
  $("safe-bar").hidden = !s.dry_run || REPLAY;
  if (s.target && !run) showTarget(s.target, false);
  const ob = $("orb-toggle");
  ob.textContent = s.orb ? "Hide the Oko orb" : "Show the Oko orb on my screen";
  ob.classList.toggle("on", !!s.orb);
  document.querySelectorAll(".mode-seg button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === s.mode)));
  const pb = $("pause");
  pb.setAttribute("aria-pressed", String(!!s.paused));
  pb.querySelector(".lbl").textContent = s.paused ? "Resume" : "Pause";
  if (s.paused) setMood("off", "PAUSED");
  else if ($("state").textContent === "PAUSED") setMood("idle", "READY");
  if (s.mic === false && !REPLAY && !listening) $("talk").textContent = "MIC OFF · TYPE BELOW";
  $("s-n").textContent = s.commands ?? 0;
  $("s-p50").textContent = fmt(s.p50_ms);
  if (s.p50_ms != null) {
    $("metric-v").textContent = `${fmt(s.p50_ms)} median`;
    $("metric-s").textContent = `This session · ${s.p50_ms < 1000 ? "under" : "over"} the 1 s target`;
  }
  const g = s.grounding || {};
  const total = (g.local || 0) + (g.keys || 0) + (g.model || 0);
  $("s-local").textContent = total ? `${Math.round(((g.local || 0) + (g.keys || 0)) / total * 100)}%` : "—";
  $("s-cost").textContent = `$${(s.cost_usd || 0).toFixed(s.cost_usd ? 4 : 0)}`;
}

function prependHistory(r, fresh) {
  $("empty-history").hidden = true;
  const tr = document.createElement("tr");
  if (fresh) tr.className = "fresh";
  const g = r.mode === "baseline" ? "model" : (r.grounding || "model");
  tr.innerHTML = `<td class="ins"></td><td><span class="pill ${g}">${r.mode === "baseline" ? "Baseline" : (PATH[g] || g)}</span></td>
    <td class="r">${fmt(r.first_action_ms)}</td><td class="r">${fmt(r.total_ms)}</td>`;
  tr.querySelector(".ins").textContent = r.instruction || "";
  $("history").prepend(tr);
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return res.json();
}

async function loadHistory() {
  const rows = await api("/api/commands?limit=15");
  $("history").innerHTML = "";
  rows.reverse().forEach((r) => prependHistory(r, false));
}

async function loadBench() {
  const runs = REPLAY ? await (await fetch("benchmarks.json")).json() : await api("/api/bench");
  if (!runs.length) return;
  const max = Math.max(...runs.flatMap((r) => Object.values(r.summary).map((s) => s.p50 || 0)), 1000);
  $("bench").className = "";
  $("bench").innerHTML = runs.slice(0, 8).map((r) => {
    const off = Object.entries(JSON.parse(r.flags || "{}")).filter(([, v]) => !v).map(([k]) => k);
    const title = `${r.input === "voice" ? "Voice" : "Typed"} input${off.length ? ` · without ${off.join(", ")}` : ""}`;
    const rows = Object.entries(r.summary).map(([pipe, s]) => `
      <div class="brow"><span>${pipe}</span><div class="bar ${pipe}" style="width:${(s.p50 || 0) / max * 100}%"></div>
        <span class="num">p50 ${fmt(s.p50)} · ${s.success}/${s.n}</span></div>`).join("");
    return `<div class="run"><h4>${title} <span>· ${r.model} · ${r.started_at}</span></h4>${rows}</div>`;
  }).join("");
}

function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 3200);
}

// ---------------- controls ----------------
const RECORDED = "This is a recorded session. Download Oko to give it your own commands.";
document.querySelectorAll(".mode-seg button").forEach((b) =>
  b.addEventListener("click", async () => REPLAY ? toast(RECORDED) : renderStatus(await api("/api/mode", { mode: b.dataset.mode }))));
$("pause").addEventListener("click", async () => REPLAY ? toast(RECORDED) : renderStatus(await api(status.paused ? "/api/resume" : "/api/pause", {})));
async function setLive(live) {
  if (REPLAY) { toast(RECORDED); return; }
  renderStatus(await api("/api/dryrun", { on: !live }));
  toast(live ? "Live: Oko will click and type for real." : "Safe mode: actions are previewed only.");
}
document.querySelectorAll(".live-seg button").forEach((b) => b.addEventListener("click", () => setLive(b.dataset.live === "1")));
$("go-live").addEventListener("click", () => setLive(true));
$("gs-tab").addEventListener("click", () => {
  const open = $("gs").hidden;
  $("gs").hidden = !open;
  $("gs-tab").setAttribute("aria-expanded", String(open));
});
$("orb-toggle").addEventListener("click", async () => {
  if (REPLAY) { toast("The orb runs with Oko on your computer. Download Oko to try it."); return; }
  if (status.mic === false) { toast("The microphone is off, so the orb can't listen."); return; }
  const on = !status.orb;
  renderStatus(await api("/api/orb", { on }));
  toast(on ? "The Oko orb is on your screen, bottom right." : "Orb hidden. Ctrl+Space still works.");
});
$("talk").addEventListener("click", toggleListen);
$("blob").addEventListener("click", toggleListen);
$("voice-btn").addEventListener("click", toggleListen);

async function submit(text) {
  if (!text) return;
  if (REPLAY) { toast(RECORDED); return; }
  resetSteps();
  setSay(text, "");
  const r = await api("/api/command", { text });
  if (!r.accepted) toast("Paused. Press Resume first.");
}
$("cmd").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("cmdText").value.trim();
  $("cmdText").value = "";
  submit(text);
});
document.querySelectorAll(".chip.demo").forEach((c) => c.addEventListener("click", () => submit(c.textContent)));
document.addEventListener("keydown", (e) => {
  const typing = ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName);
  if (e.key === "/" && !typing) { e.preventDefault(); $("cmdText").focus(); }
  else if (e.code === "Space" && !typing && !e.ctrlKey && document.activeElement.tagName !== "BUTTON") { e.preventDefault(); toggleListen(); }
});
document.querySelectorAll('[role="tab"]').forEach((t) => t.addEventListener("click", () => {
  document.querySelectorAll('[role="tab"]').forEach((x) => x.setAttribute("aria-selected", String(x === t)));
  $("tab-history").hidden = t.id !== "t-history";
  $("tab-bench").hidden = t.id !== "t-bench";
  if (t.id === "t-bench") loadBench();
}));

// ---------------- reset + replay ----------------
function resetUI(clearHistory) {
  listening = false;
  run = null;
  clearInterval(timer);
  $("timer").textContent = "00:00";
  ["actions", "waterfall", "legend", "clicks"].forEach((id) => ($(id).innerHTML = ""));
  if (clearHistory) { $("history").innerHTML = ""; $("empty-history").hidden = false; }
  $("empty-actions").hidden = false;
  $("lat-num").textContent = "—";
  $("lat-num").className = "lat-num mono";
  $("verdict").textContent = "";
  $("badge").hidden = true;
  $("say").className = "say";
  $("say").innerHTML = IDLE_SAY;
  setDesc(IDLE_DESC);
  $("talk").textContent = "TAP TO SPEAK";
  resetSteps();
  setMood("idle", "READY");
}

async function replay() {
  document.body.classList.add("replaying");
  $("replay-bar").hidden = false;
  const events = await (await fetch("demo/session.json")).json();
  const end = events.length ? events[events.length - 1].t : 0;
  let timers = [];
  const play = () => {
    timers.forEach(clearTimeout);
    resetUI(true);
    timers = events.map((ev) => setTimeout(() => handle(ev), ev.t * 1000));
    timers.push(setTimeout(play, (end + 5) * 1000));   // loop
  };
  $("replay-again").addEventListener("click", play);
  play();
}

if (REPLAY) replay();
else { connect(); loadHistory(); }
