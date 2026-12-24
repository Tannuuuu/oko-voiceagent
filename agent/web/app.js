// Oko dashboard: one WebSocket for live events, REST for history, controls and benchmarks.
const $ = (id) => document.getElementById(id);
// Replay mode: the public demo site has no agent behind it, so it plays a recorded session instead.
const REPLAY = new URLSearchParams(location.search).has("replay")
  || !["127.0.0.1", "localhost"].includes(location.hostname);
const SEGMENTS = [
  ["transcript_ms", "speech to text", "#6b7bff33", "#8fa0ff"],
  ["request_ms", "request out", "#4cc2ff55", "#4cc2ff"],
  ["first_token_ms", "first token", "#4cc2ffaa", "#4cc2ff"],
  ["first_action_ms", "first action", "#3ddc97", "#3ddc97"],
  ["total_ms", "finished", "#2c3440", "#7d8694"],
];
const PATH = { local: "Local OCR", keys: "No model needed", model: "Model" };
let status = {};
let screen = { w: 1920, h: 1080 };
let run = null;       // the command in flight
let levelTimer = null;

// ---------------- websocket ----------------
function connect() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onmessage = (m) => handle(JSON.parse(m.data));
  ws.onclose = () => { setState("Reconnecting…", "off"); setTimeout(connect, 1000); };
}

function handle(ev) {
  switch (ev.type) {
    case "status": renderStatus(ev); if (ev.why) toast(`Paused: ${ev.why}`); break;
    case "level": level(ev.v, ev.speech); break;
    case "speech_start": setState("Listening", "speech"); break;
    case "transcript":
      setTranscript(ev.text, ev.final ? "" : "tentative");
      stage("heard", ev.ms);
      if (ev.final) setState("Heard you", "");
      break;
    case "plan_started": startRun(ev); break;
    case "first_token": stage("token", ev.ms); break;
    case "action": addAction(ev); break;
    case "stale":
      if (ev.x != null) ping(ev.x, ev.y, true);
      setState("Re-planning", "thinking");
      break;
    case "cancelled":
      addLine(`cancelled · ${ev.why}`, "cancel");
      $("transcript").classList.add("cancelled");
      setState("Cancelled", "");
      break;
    case "error": addLine(ev.message, "error"); setState("Error", ""); break;
    case "done": finishRun(ev); break;
    case "frame": frame(ev); break;
  }
}

// ---------------- live card ----------------
function setState(text, cls) {
  $("state").textContent = text;
  $("orb").className = "orb" + (cls ? " " + cls : "") + (status.paused ? " off" : "");
}

function level(v, speech) {
  const orb = $("orb");
  orb.style.setProperty("--lv", v.toFixed(3));
  if (speech) orb.classList.add("speech");
  clearTimeout(levelTimer);
  levelTimer = setTimeout(() => orb.style.setProperty("--lv", 0), 400);
}

function setTranscript(text, cls) {
  const t = $("transcript");
  t.textContent = text;
  t.className = "transcript" + (cls ? " " + cls : "");
}

function stage(name, ms, skip) {
  const li = document.querySelector(`[data-stage="${name}"]`);
  if (!li) return;
  li.classList.add(skip ? "skipped" : "on");
  li.querySelector(".ms").textContent = skip ? "skipped" : (ms != null ? `${ms} ms` : "");
}

function resetStages(keepHeard) {
  document.querySelectorAll(".stages li").forEach((li) => {
    if (keepHeard && li.dataset.stage === "heard") return;
    li.classList.remove("on", "skipped");
    li.querySelector(".ms").textContent = "";
  });
}

function startRun(ev) {
  run = { n: 0, grounding: ev.grounding };
  resetStages(true);
  $("actions").innerHTML = "";
  $("empty-actions").hidden = true;
  if ($("transcript").textContent !== ev.instruction) {   // typed commands have no transcript event
    setTranscript(ev.instruction, "");
    stage("heard", 0);
  }
  $("transcript").classList.remove("tentative", "cancelled");
  stage("planned", null);
  const b = $("badge");
  b.hidden = false;
  b.className = "badge " + ev.grounding;
  b.textContent = ev.mode === "baseline" ? "Baseline · model" : PATH[ev.grounding] || "Model";
  if (ev.grounding !== "model") stage("token", null, true);
  setState(ev.grounding === "model" ? "Thinking" : "Acting", ev.grounding === "model" ? "thinking" : "acting");
}

function addAction(ev) {
  if (!run) run = { n: 0 };
  if (!ev.stale) {
    run.n += 1;
    if (run.n === 1) stage("acted", ev.at_ms);
    setState("Acting", "acting");
  }
  const label = `${ev.op} ${ev.args}`.trim() + (ev.stale ? "  · screen moved, re-planning" : "");
  addLine(label, ev.stale ? "stale" : "", ev.at_ms);
  if (ev.x != null) ping(ev.x, ev.y, ev.stale);
}

function addLine(text, cls, ms) {
  $("empty-actions").hidden = true;
  const li = document.createElement("li");
  li.className = cls || "";
  const n = $("actions").children.length + 1;
  li.innerHTML = `<span class="n">${String(n).padStart(2, "0")}</span><span class="a"></span><span class="t">${ms != null ? "+" + ms + " ms" : ""}</span>`;
  li.querySelector(".a").textContent = text;
  $("actions").appendChild(li);
  const card = li.closest(".card");
  card.scrollTop = card.scrollHeight;   // scroll the log, never the page
}

function finishRun(r) {
  setState(r.status === "error" ? "Error" : "Done", "");
  renderLatency(r);
  prependHistory(r, true);
  run = null;
}

// ---------------- latency card ----------------
function renderLatency(r) {
  const h = $("headline");
  const v = r.first_action_ms;
  if (v == null) {
    h.textContent = r.status === "error" ? "error" : "no action";
    h.className = "headline mono slow";
    $("verdict").textContent = r.error ? r.error.slice(0, 90) : "";
    return;
  }
  h.textContent = v < 1000 ? `${v} ms` : `${(v / 1000).toFixed(2)} s`;
  h.className = "headline mono " + (v < 1000 ? "fast" : "slow");
  const path = r.mode === "baseline" ? "baseline pipeline" : (PATH[r.grounding] || "model").toLowerCase();
  $("verdict").textContent = (v < 1000 ? "under the 1 s target" : "over the 1 s target") + " · " + path;

  const span = Math.max(1600, (r.total_ms || v) * 1.05);
  const bars = $("waterfall");
  bars.innerHTML = "";
  const legend = [];
  let prev = 0;
  for (const [key, name, fill, dot] of SEGMENTS) {
    const x = r[key];
    if (x == null || x < prev) continue;
    const i = document.createElement("i");
    i.style.left = (prev / span * 100) + "%";
    i.style.width = Math.max(0.4, (x - prev) / span * 100) + "%";
    i.style.background = fill;
    i.title = `${name}: ${x} ms`;
    bars.appendChild(i);
    legend.push(`<span><i style="background:${dot}"></i>${name} <b>${x}</b></span>`);
    prev = x;
  }
  document.querySelector(".target").style.left = (1000 / span * 100) + "%";
  const extra = [];
  if (r.spec_kept) extra.push("started before you finished");
  if (r.hedged) extra.push("backup request won");
  if (r.retried) extra.push("retried on fallback model");
  if (r.stale_replans) extra.push(`${r.stale_replans} stale re-plan${r.stale_replans > 1 ? "s" : ""}`);
  $("legend").innerHTML = legend.join("") + (extra.length ? `<span>${extra.join(" · ")}</span>` : "");
}

// ---------------- screen card ----------------
function frame(ev) {
  screen = { w: ev.w, h: ev.h };
  $("screen").src = "data:image/jpeg;base64," + ev.jpeg;
  $("noshot").hidden = true;
}

function ping(x, y, stale) {
  const box = $("clicks");
  const p = document.createElement("span");
  p.className = "ping" + (stale ? " stale" : "");
  p.style.left = (x / screen.w * 100) + "%";
  p.style.top = (y / screen.h * 100) + "%";
  box.querySelectorAll(".ping").forEach((o) => o.remove());
  box.appendChild(p);
}

// ---------------- status, history, stats ----------------
function renderStatus(s) {
  status = s;
  $("model").textContent = s.model + (s.dry_run ? " · dry run" : "");
  document.querySelectorAll(".seg button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === s.mode)));
  const pb = $("pause");
  pb.setAttribute("aria-pressed", String(s.paused));
  pb.querySelector(".lbl").textContent = s.paused ? "Resume" : "Pause";
  if (s.paused) setState("Paused", "off");
  else if ($("state").textContent === "Paused") setState("Ready", "");
  if (!s.mic && !REPLAY) $("hint").innerHTML = "Microphone off · press <kbd>/</kbd> to type an instruction";
  $("s-n").textContent = s.commands ?? 0;
  $("s-p50").textContent = s.p50_ms == null ? "—" : (s.p50_ms < 1000 ? `${s.p50_ms} ms` : `${(s.p50_ms / 1000).toFixed(2)} s`);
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
  const fmt = (v) => v == null ? "—" : (v < 1000 ? `${v} ms` : `${(v / 1000).toFixed(2)} s`);
  tr.innerHTML = `<td class="ins"></td><td><span class="pill ${g}">${r.mode === "baseline" ? "baseline" : (PATH[g] || g)}</span></td>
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
  const rows = await api("/api/commands?limit=40");
  rows.reverse().forEach((r) => prependHistory(r, false));
}

async function loadBench() {
  const runs = REPLAY ? await (await fetch("benchmarks.json")).json() : await api("/api/bench");
  if (!runs.length) return;
  const all = runs.flatMap((r) => Object.values(r.summary).map((s) => s.p50 || 0));
  const max = Math.max(...all, 1000);
  const fmt = (v) => v == null ? "—" : (v < 1000 ? `${v} ms` : `${(v / 1000).toFixed(2)} s`);
  $("bench").className = "";
  $("bench").innerHTML = runs.slice(0, 8).map((r) => {
    const flags = JSON.parse(r.flags || "{}");
    const off = Object.entries(flags).filter(([, v]) => !v).map(([k]) => k);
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
  toast.timer = setTimeout(() => (t.hidden = true), 3500);
}

// ---------------- controls ----------------
const RECORDED = "This is a recorded session. Download Oko to give it your own commands.";
document.querySelectorAll(".seg button").forEach((b) =>
  b.addEventListener("click", async () => REPLAY ? toast(RECORDED) : renderStatus(await api("/api/mode", { mode: b.dataset.mode }))));
$("pause").addEventListener("click", async () => REPLAY ? toast(RECORDED) : renderStatus(await api(status.paused ? "/api/resume" : "/api/pause", {})));
async function submit(text) {
  if (!text) return;
  if (REPLAY) { toast(RECORDED); return; }
  resetStages(false);
  setTranscript(text, "");
  stage("heard", 0);
  const r = await api("/api/command", { text });
  if (!r.accepted) toast("Paused. Press Resume first.");
}
$("cmd").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("cmdText").value.trim();
  $("cmdText").value = "";
  submit(text);
});
document.querySelectorAll(".chip-btn").forEach((c) => c.addEventListener("click", () => submit(c.textContent)));
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && document.activeElement !== $("cmdText")) { e.preventDefault(); $("cmdText").focus(); }
});
document.querySelectorAll('[role="tab"]').forEach((t) => t.addEventListener("click", () => {
  document.querySelectorAll('[role="tab"]').forEach((x) => x.setAttribute("aria-selected", String(x === t)));
  $("tab-history").hidden = t.id !== "t-history";
  $("tab-bench").hidden = t.id !== "t-bench";
  if (t.id === "t-bench") loadBench();
}));

// ---------------- replay ----------------
function resetUI() {
  ["history", "actions", "waterfall", "legend", "clicks"].forEach((id) => ($(id).innerHTML = ""));
  $("empty-history").hidden = false;
  $("empty-actions").hidden = false;
  $("headline").textContent = "—";
  $("headline").className = "headline mono";
  $("verdict").textContent = "";
  $("badge").hidden = true;
  setTranscript("", "");
  resetStages(false);
  setState("Ready", "");
}

async function replay() {
  document.body.classList.add("replaying");
  $("replay-bar").hidden = false;
  const events = await (await fetch("demo/session.json")).json();
  const end = events.length ? events[events.length - 1].t : 0;
  let timers = [];
  const play = () => {
    timers.forEach(clearTimeout);
    resetUI();
    timers = events.map((ev) => setTimeout(() => handle(ev), ev.t * 1000));
    timers.push(setTimeout(play, (end + 5) * 1000));   // loop
  };
  $("replay-again").addEventListener("click", play);
  play();
}

if (REPLAY) replay();
else { connect(); loadHistory(); }
