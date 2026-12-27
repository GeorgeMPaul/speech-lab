/* Speech Elf — frontend logic (no build step, no dependencies). */

const $ = (id) => document.getElementById(id);
const API = ""; // same origin

/* ---------------- Login session ---------------- */

// Who this page belongs to, and the key to their saved copies (see vault.js).
let me = null;
let vaultKey = null;

// When the session ends, cover the page rather than leave it: the transcript
// on screen isn't lost, and the next person at this computer can't read it.
function showSignedOut() {
  if ($("signed-out")) return;
  for (const open of document.querySelectorAll("dialog[open]")) open.close();
  const cover = document.createElement("div");
  cover.id = "signed-out";
  cover.setAttribute("role", "alert");
  cover.style.cssText = "position:fixed;inset:0;z-index:99999;display:flex;" +
    "flex-direction:column;align-items:center;justify-content:center;gap:12px;" +
    "padding:24px;text-align:center;background:var(--paper);color:var(--ink)";
  const text = document.createElement("p");
  text.textContent = "You have been signed out. Your work on this page is still here.";
  const link = document.createElement("a");
  link.href = "/login.html";
  link.target = "_blank";
  link.className = "btn primary";
  link.textContent = "Sign in in a new tab, then come back";
  cover.append(text, link);
  document.body.appendChild(cover);
  for (const el of document.querySelectorAll("audio, video")) el.pause();
}

// For whoever approves accounts: a link to do so, with the number waiting.
function showPeople(who) {
  const link = $("people-link");
  if (!link) return;
  link.classList.toggle("hidden", !who.admin);
  const badge = (cls, text) => {
    const b = document.createElement("span");
    b.className = "count " + cls;
    b.textContent = text;
    return b;
  };
  link.replaceChildren("People",
    ...(who.waiting ? [badge("", who.waiting)] : []),
    ...(who.warning ? [badge("bad", "!")] : []));
  link.title = [who.waiting && `${who.waiting} waiting for approval`,
    who.warning && "Many wrong sign-in tries in the last day"].filter(Boolean).join(". ") ||
    "Approve accounts and resets";
  link.setAttribute("aria-label", "People. " + link.title);
}

// "today at 6:58 PM", or the date for anything older than yesterday.
function dayAndTime(seconds) {
  const d = new Date(seconds * 1000), now = new Date();
  const ago = (n) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - n).toDateString();
  const day = d.toDateString() === ago(0) ? "today"
    : d.toDateString() === ago(1) ? "yesterday"
    : "on " + d.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
  return `${day} at ${d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`;
}

// Once per sign-in: when this name was last used, so that a stranger's use shows.
// It stays in the page until it is closed.
function showLastSignIn({ before }) {
  const box = $("last-sign-in");
  if (!box || !before) return;
  const key = "se-seen-" + before.time;
  try { if (sessionStorage.getItem(key)) return; } catch {}
  const when = dayAndTime(before.time), n = before.failed;
  const onClose = () => {
    try { sessionStorage.setItem(key, "1"); } catch {}
    box.classList.add("hidden");
  };
  box.replaceChildren(n
    ? noteCard(`They came after your last sign-in, ${when} from ${before.address}. ` +
        "If that wasn't you, tell the administrator.",
      { kind: "warn", title: `${n} wrong sign-in ${n > 1 ? "tries" : "try"} on your name`,
        close: "OK", onClose })
    : noteCard(`From ${before.address}. If that wasn't you, tell the administrator.`,
      { title: `You last signed in ${when}`, close: "OK", onClose }));
  box.classList.remove("hidden");
}

// Uncover for the same person; start afresh if someone else has signed in.
async function checkWho() {
  if (!me || (!$("signed-out") && document.hidden)) return;
  let now;
  try {
    const who = await (await _fetch("/api/me")).json();
    now = who.username;
    showPeople(who);
  } catch { return; }
  if (!now) showSignedOut();
  else if (now !== me) { leaving = true; window.location.reload(); }
  else if ($("signed-out")) { $("signed-out").remove(); lastUse = Date.now(); }
}
window.addEventListener("focus", checkWho);
document.addEventListener("visibilitychange", checkWho);

const _fetch = window.fetch.bind(window);
window.fetch = async (url, opts) => {
  const res = await _fetch(url, opts);
  if (res.status === 401 && String(url).includes("/api/")) {
    showSignedOut();
    throw new Error("Signed out. Sign in again, then retry.");
  }
  return res;
};

// Sessions end after an hour without use. Reading or editing a transcript
// makes no requests, so tell the server about it, at most every 5 minutes.
let lastPing = Date.now();
let lastUse = Date.now();
for (const type of ["pointerdown", "keydown"]) {
  document.addEventListener(type, () => {
    lastUse = Date.now();
    if (lastUse - lastPing < 5 * 60 * 1000 || $("signed-out")) return;
    lastPing = lastUse;
    fetch(API + "/api/me").catch(() => {});
  }, { passive: true });
}
setInterval(() => {
  if (!running && Date.now() - lastUse > 60 * 60 * 1000) showSignedOut();
}, 60 * 1000);

// Shown by restoreJobs(), once we know who is signed in.
const logoutBtn = $("logout-btn");
if (logoutBtn) {
  logoutBtn.addEventListener("click", async () => {
    await flushAll();
    const loss = wouldLose();
    if (loss && !await ask(`${loss} It will be lost if you sign out.`,
      { title: "Sign out anyway?", yes: "Sign out", danger: true })) return;
    leaving = true;
    try { await Vault.lock(); } catch {}
    try { await fetch(API + "/api/logout", { method: "POST" }); } catch {}
    window.location.replace("/login.html");
  });
}

/* ---------------- Model hint ---------------- */

const modelHints = {
  auto: "Auto uses the <strong>Whisper large-v3</strong> model for best accuracy in every language. Larger models are slower and need more memory.",
  small: "<strong>Whisper small</strong> — fastest, lowest memory. Good for quick English drafts.",
  medium: "<strong>Whisper medium</strong> — balanced accuracy and speed (~4 GB RAM).",
  large: "<strong>Whisper large-v3</strong> — most accurate, best for Tamil. Slower and needs ~6–8 GB RAM.",
};
const trModel = $("tr-model");
const modelHint = $("model-hint");
if (trModel && modelHint) {
  trModel.addEventListener("change", () => {
    modelHint.innerHTML = modelHints[trModel.value] || modelHints.auto;
  });
}

/* Grey out models that are not on this machine, and say why. */
if (trModel) {
  fetch(API + "/api/models")
    .then((r) => (r.ok ? r.json() : { models: [] }))
    .then(({ models, speakers }) => {
      if (speakers === false) {
        $("tr-people").disabled = true;
        $("tr-people").title = "The speaker models are not downloaded.";
      }
      for (const m of models) {
        const opt = trModel.querySelector(`option[value="${m.id}"]`);
        if (!opt || m.available) continue;
        opt.disabled = true;
        opt.textContent += ` (${m.reason})`;
      }
    })
    .catch(() => {});
}

/* ---------------- Tabs ---------------- */

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => {
      t.classList.remove("active");
      t.setAttribute("aria-selected", "false");
    });
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
    tab.classList.add("active");
    tab.setAttribute("aria-selected", "true");
    $("panel-" + tab.dataset.tab).classList.add("active");
  });
});

/* ---------------- Helpers ---------------- */

function setStatus(el, msg, isError = false) {
  el.textContent = msg;
  el.classList.toggle("error", isError);
  el.classList.toggle("working", !isError && msg.includes("…"));
}

/* Parse a response as JSON, but fall back to a readable message if the
   server returned plain text (e.g. a bare "Internal Server Error"). */
async function readJson(res) {
  const raw = await res.text();
  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    throw new Error(`Server error (HTTP ${res.status}): ${raw.slice(0, 300)}`);
  }
  if (!res.ok) throw new Error(data.detail || `Request failed (HTTP ${res.status})`);
  return data;
}

function downloadText(filename, text) {
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

async function copyText(btn, text) {
  try {
    await navigator.clipboard.writeText(text);
    const old = btn.textContent;
    btn.textContent = "Copied";
    setTimeout(() => (btn.textContent = old), 1200);
  } catch {
    /* clipboard may be blocked on http://localhost in some browsers */
  }
}

function fmtTime(s) {
  const m = Math.floor(s / 60);
  const sec = (s % 60).toFixed(1).padStart(4, "0");
  return `${String(m).padStart(2, "0")}:${sec}`;
}

const LANG_NAMES = { en: "English", ta: "Tamil" };

const VIDEO_RE = /\.(mp4|webm|mov|mkv|avi|m4v|3gp|wmv|mpeg|mpg|flv|ts)$/i;

/* ---------------- Persistence ----------------
   Transcripts (and the original audio/video, so playback survives too) are
   saved in this browser only, encrypted for the person signed in: vault.js. */

/* A number no other tab uses: the time, then a random part. Later is always larger. */
let lastId = 0;
function newId() {
  return (lastId = Math.max(lastId + 1, Date.now() * 4096 + Math.floor(Math.random() * 4096)));
}

/* job.rev: which saved copy this job has, see Vault.put. job.unsaved: its latest
   version is only on this page. */
async function saveNow(job) {
  if (!vaultKey || !jobs.includes(job)) return;
  try {
    if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
    let saved = await Vault.put(me, vaultKey, jobToRecord(job), job.rev);
    if (saved.other) {
      // Another tab saved this transcript since. Its version stays, and so does this one.
      if (saved.other === "changed") {
        job.id = newId();
        job.els.card.dataset.id = job.id;
        notify("Both versions are kept. After a refresh you will see the two of them, one below the other.",
          { kind: "warn", title: `${job.name || "A transcript"} was also changed in another tab` });
      }
      job.rev = null;
      saved = await Vault.put(me, vaultKey, jobToRecord(job), null);
      if (saved.other) throw new Error("not saved");
    }
    job.rev = saved.rev;
    if (!job._saveTimer) job.unsaved = false;
    if (!jobs.includes(job)) await dbDelete(job.id); // removed while it was being saved
  } catch (err) {
    const full = err && err.name === "QuotaExceededError";
    notify((full ? "This browser has no room left. Remove recordings you no longer need, or download this one now. "
      : "Download it now. ") + "It will be gone when you close or refresh this page.",
      { kind: "error", title: `${job.name || "A transcript"} could not be saved` });
  }
}

async function dbDelete(id) {
  try { await Vault.remove(me, id); } catch {}
}

async function dbClear() {
  try { await Vault.remove(me); } catch {}
}

function jobToRecord(job) {
  return {
    id: job.id,
    name: job.name,
    baseName: job.baseName,
    status: job.status,
    text: job.els ? job.els.ta.value : job.text || "",
    tanglish: job.els && job.els.romTa ? job.els.romTa.value : job.tanglish || "",
    segments: job.segments || [],
    pieces: job.pieces || null,
    heard: job.heard || null,
    original: job.original || null,
    lineStarts: job.lineStarts || null,
    language: job.language || "",
    duration: job.duration || 0,
    elapsed: job.elapsed || 0,
    mime: job.mime || "",
    blob: job.file || job.blob || null,
  };
}

function saveJob(job) {
  // Only persist successful transcripts; debounce so edits don't thrash.
  if (job.status !== "done") return;
  job.unsaved = true;
  clearTimeout(job._saveTimer);
  job._saveTimer = setTimeout(() => flushJob(job), 350);
}

/* Save what is waiting, one version after the other. */
function flushJob(job) {
  if (job._saveTimer) {
    clearTimeout(job._saveTimer);
    job._saveTimer = null;
    job._saved = (job._saved || Promise.resolve()).then(() => saveNow(job));
  }
  return job._saved;
}
const flushAll = () => Promise.all(jobs.map(flushJob));
document.addEventListener("visibilitychange", () => { if (document.hidden) flushAll(); });
window.addEventListener("pagehide", flushAll);

/* What would be lost by leaving now, in words, or "". ocr.js adds its own check. */
const lossChecks = [() => running ? "A recording is still being transcribed."
  : jobs.some((j) => j.unsaved) ? "A transcript isn't saved in this browser."
  : jobs.some((j) => j.status === "queued" && j.pieces) ? "A recording you cut isn't transcribed yet." : ""];
const wouldLose = () => lossChecks.map((check) => check()).find(Boolean) || "";
let leaving = false; // already asked, or someone else has signed in
window.addEventListener("beforeunload", (e) => {
  if (leaving || !wouldLose()) return;
  flushAll();
  e.preventDefault();
  e.returnValue = ""; // some browsers still need this
});

/* ---------------- Media (playback) ---------------- */

function jobBlob(job) {
  return job.file || job.blob || null;
}

function isVideo(job) {
  const mime = job.mime || (jobBlob(job) && jobBlob(job).type) || "";
  return mime.startsWith("video") || VIDEO_RE.test(job.name || "");
}

function buildMedia(job) {
  const blob = jobBlob(job);
  if (!blob) return null;
  const el = document.createElement(isVideo(job) ? "video" : "audio");
  el.preload = "metadata";
  el.className = "job-media";
  if (job._url) URL.revokeObjectURL(job._url);
  job._url = URL.createObjectURL(blob);
  el.src = job._url;
  return el;
}

/* ================= Tab 1: Bulk transcribe ================= */

const dropzone = $("dropzone");
const fileInput = $("file-input");
const btnTranscribe = $("btn-transcribe");
const btnClear = $("btn-clear");
const jobsBox = $("jobs");

let jobs = [];        // { id, file, baseName, status, text, segments, els }
let running = false;

/* ---- file selection ---- */

function addFiles(fileList) {
  const files = Array.from(fileList || []);
  for (const file of files) {
    const job = {
      id: newId(),
      file,
      name: file.name,
      mime: file.type || "",
      baseName: file.name.replace(/\.[^.]+$/, "") || "transcript",
      status: "queued",
      text: "",
      tanglish: "",
      segments: [],
      els: {},
    };
    jobs.push(job);
    renderJobCard(job);
  }
  updateControls();
}

dropzone.addEventListener("click", () => fileInput.click());
dropzone.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); }
});
fileInput.addEventListener("change", () => {
  addFiles(fileInput.files);
  fileInput.value = ""; // allow re-selecting the same file later
});

["dragover", "dragenter"].forEach((ev) =>
  dropzone.addEventListener(ev, (e) => { e.preventDefault(); dropzone.classList.add("dragover"); })
);
["dragleave", "drop"].forEach((ev) =>
  dropzone.addEventListener(ev, (e) => { e.preventDefault(); dropzone.classList.remove("dragover"); })
);
dropzone.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));

/* ---- per-job card ---- */

function renderJobCard(job) {
  const card = document.createElement("div");
  card.className = "job";
  card.dataset.id = job.id;

  const head = document.createElement("div");
  head.className = "job-head";

  const left = document.createElement("div");
  left.className = "job-title";
  const name = document.createElement("span");
  name.className = "job-name";
  name.textContent = job.name || (job.file && job.file.name) || "audio";
  const status = document.createElement("span");
  status.className = "job-status";
  status.textContent = "Queued";
  left.append(name, status);

  const actions = document.createElement("div");
  actions.className = "job-actions";
  const viewBtn = btn("Full text", "ghost hidden");
  viewBtn.title = "Switch between the lines and the whole text";
  const copyBtn = btn("Copy", "ghost");
  const dlBtn = downloadButton("Download", [
    ...transcriptGroups(() => job.original ? ""
      : job.status === "done" ? "Not kept for this earlier transcript. Transcribe again to get it."
      : "Ready once this is transcribed."),
    { what: "audio", title: "Edited audio", about: "The clips you kept, sound only", kinds: AUDIO_KINDS },
  ], (what, kind) => {
    if (what === "audio") return downloadAudio(`${job.baseName}-edited.${kind}`, job, kind);
    const original = what === "original";
    const name = `${transcriptName(job, original)}.${kind}`;
    if (kind === "txt") downloadText(name, jobText(job, original));
    else if (kind === "docx") downloadBlob(name, makeDocx([jobForDoc(job, original)]));
    else return downloadPdf(name, [jobForDoc(job, original)]);
  });
  const delBtn = btn("Remove", "ghost");
  actions.append(viewBtn, copyBtn, dlBtn, delBtn);

  head.append(left, actions);

  // Media player (audio or video) so the transcript can be checked against
  // the recording, with replay (replay.js) and a timeline to cut it (timeline.js).
  const media = buildMedia(job);
  const player = media ? Replay.build(job, media) : null;

  const ta = document.createElement("textarea");
  ta.className = "job-transcript";
  ta.spellcheck = false;
  ta.placeholder = "Transcript will appear here as it's produced. Edit freely.";
  ta.addEventListener("input", () => {
    Lines.typed(job, "text", ta.value);
    saveJob(job);
  });

  // Tanglish (romanized Tamil) — hidden until there's something to show.
  const romLabel = document.createElement("p");
  romLabel.className = "job-sublabel hidden";
  romLabel.textContent = "Tanglish · Tamil in English letters";
  const romTa = document.createElement("textarea");
  romTa.className = "job-tanglish hidden";
  romTa.spellcheck = false;
  romTa.addEventListener("input", () => {
    Lines.typed(job, "tanglish", romTa.value);
    saveJob(job);
  });

  const segBox = document.createElement("div");
  segBox.className = "job-segments hidden";

  card.append(head);
  if (player) card.append(player.box, player.timeline);
  const people = document.createElement("div");
  people.className = "job-people";
  people.hidden = true;
  const doubtNote = document.createElement("p");
  doubtNote.className = "doubt-note";
  doubtNote.hidden = true;
  card.append(people, doubtNote, ta, romLabel, romTa, segBox);
  jobsBox.appendChild(card);

  job.els = { card, status, people, ta, romLabel, romTa, segBox, media, player, viewBtn, doubtNote };

  // Restore saved content (when re-rendered from storage after a refresh).
  if (job.text) ta.value = job.text;
  if (job.tanglish) showTanglish(job, job.tanglish);
  if (job.status === "done") {
    const langLabel = LANG_NAMES[job.language] || job.language || "";
    setJobStatus(
      job,
      `Done · ${langLabel}${job.duration ? " · " + fmtTime(job.duration) : ""}` +
        (job.elapsed ? ` · ${job.elapsed}s` : "")
    );
  }
  if (player) player.connect();

  // The transcript alone: the downloads also have the Tanglish.
  copyBtn.addEventListener("click", () => copyText(copyBtn, job.els.ta.value));
  copyBtn.title = "Copy the transcript, without the Tanglish";
  delBtn.addEventListener("click", () => removeJob(job));
}

/* Remove a single job (card + stored copy). */
function removeJob(job) {
  if (running && job.status === "running") return;
  if (job.els.media) job.els.media.pause();
  if (job._url) { URL.revokeObjectURL(job._url); job._url = null; }
  clearTimeout(job._saveTimer);
  dbDelete(job.id);
  jobs = jobs.filter((j) => j.id !== job.id);
  if (job.els && job.els.card) job.els.card.remove();
  updateControls();
}

const transcriptGroups = (noOriginal) => [
  { what: "edited", title: "Edited transcript", about: "With your corrections", kinds: TEXT_KINDS },
  { what: "original", title: "Original transcript", about: "As the model wrote it", kinds: TEXT_KINDS, missing: noOriginal },
];

const transcriptName = (job, original) => `${job.baseName}-transcript${original ? "-original" : ""}`;

/* The words to give out: as corrected here, or as the model first gave them. */
function wordsOf(job, original) {
  const { text, tanglish } = original ? job.original
    : { text: job.els.ta.value, tanglish: job.els.romTa.value };
  return { text, tanglish: tanglish.trim() };
}

/* For a Word or PDF file. */
function jobForDoc(job, original) {
  // The original covers what was transcribed, whatever has been cut since.
  const cuts = original ? { pieces: job.heard && job.heard.map((p) => ({ ...p, keep: true })) } : job;
  const words = wordsOf(job, original);
  const which = original ? "Original transcript, before corrections"
    : job.original && (job.original.text !== words.text || job.original.tanglish.trim() !== words.tanglish)
      ? "Edited transcript" : "";
  const about = [which, (LANG_NAMES[job.language] || job.language || "") +
    (Cuts.note(cuts) || (job.duration ? " · " + fmtTime(job.duration) : ""))].filter(Boolean).join(" · ");
  return { title: job.name || "audio", about, ...words };
}

/* Combined text for copy/download: transcript, plus Tanglish if present. */
function jobText(job, original) {
  const { text: main, tanglish: rom } = wordsOf(job, original);
  if (!rom) return main;
  return `TAMIL\n${main}\n\nTANGLISH\n${rom}\n`;
}

function btn(label, variant) {
  const b = document.createElement("button");
  b.className = "btn " + variant;
  b.textContent = label;
  return b;
}

function setJobStatus(job, text) {
  job.els.status.textContent = text;
}

/* ---- processing queue (sequential) ---- */

btnTranscribe.addEventListener("click", () => processQueue());

/* Everything that is waiting, or only this job. */
async function processQueue(only) {
  if (running) return;
  running = true;
  updateControls();

  const pending = only ? [only] : jobs.filter((j) => j.status === "queued");
  let failedAgain = false;
  let done = jobs.filter((j) => j.status === "done").length;

  for (const job of pending) {
    if (!jobs.includes(job)) continue; // removed while it waited
    setStatus($("tr-status"), `Transcribing ${done + 1} of ${jobs.length}…`);
    try {
      await transcribeJob(job);
      job.status = "done";
      if (job.previous) job.past = [...(job.past || []), job.previous]; // Undo brings it back
    } catch (err) {
      job.status = "error";
      setJobStatus(job, `Error: ${err.message}`);
      job.els.status.classList.add("err");
      if (job.previous) { // a second try that failed: the earlier transcript stays
        Lines.restore(job, job.previous);
        job.status = "done";
        failedAgain = true;
        setJobStatus(job, `Not transcribed again: ${err.message} The earlier transcript is still here.`);
      }
    }
    job.previous = null;
    job.els.player.fresh();
    saveJob(job); // persist the finished transcript (+ audio) for refresh
    await flushJob(job); // so that "ready" is only said once it is
    done = jobs.filter((j) => j.status === "done").length;
    updateControls();
  }

  running = false;
  const errors = jobs.filter((j) => j.status === "error").length;
  setStatus($("tr-status"), "");
  if (errors) {
    notify(`${done} done, ${errors} failed. The reason is beside each recording.`,
      { kind: "error", title: "Some recordings weren't transcribed" });
  } else if (done && !failedAgain) {
    notify("Listen again and correct the text before you use it.",
      { kind: "success", title: done > 1 ? `${done} transcripts are ready` : "Your transcript is ready" });
  }
  updateControls();
}

/* Replaces a finished transcript, for example with another model's. */
async function transcribeAgain(job) {
  if (running || job.status !== "done") return;
  if (!await ask("The new transcript takes the place of this one, with your corrections. " +
    "Undo brings this one back until you close the page.",
    { title: "Transcribe this recording again?", yes: "Transcribe again" })) return;
  if (running || !jobs.includes(job)) return;
  job.previous = Lines.snapshot(job);
  processQueue(job);
}

async function transcribeJob(job) {
  const { ta, romTa, romLabel } = job.els;
  job.status = "running";
  setJobStatus(job, "Uploading…");
  ta.value = "";
  if (romTa) { romTa.value = ""; romTa.classList.add("hidden"); }
  if (romLabel) romLabel.classList.add("hidden");
  job.segments = [];
  job.lineStarts = null;
  job.text = job.tanglish = "";
  job.original = null;
  job.heard = Cuts.kept(job);
  job.els.player.refresh();

  const started = Date.now();
  let duration = 0;
  let lastEnd = 0;
  const tick = setInterval(() => {
    const elapsed = Math.round((Date.now() - started) / 1000);
    if (duration > 0) {
      const pct = Math.min(99, Math.round((Cuts.keptBefore(job, lastEnd) / duration) * 100));
      setJobStatus(job, `Transcribing… ${pct}% (${elapsed}s)`);
    } else {
      setJobStatus(job, `Transcribing… ${elapsed}s`);
    }
  }, 500);

  const form = new FormData();
  form.append("file", jobBlob(job), job.name); // a saved recording has no name of its own
  form.append("language", $("tr-language").value);
  form.append("model", $("tr-model").value);
  form.append("verbatim", $("tr-style").value === "verbatim");
  form.append("people", $("tr-people").value);
  Cuts.toForm(job, form);
  form.append("hotwords", ($("tr-hotwords") && $("tr-hotwords").value) || "");

  try {
    const res = await fetch(API + "/api/transcribe", { method: "POST", body: form });
    if (!res.ok) {
      const raw = await res.text();
      let msg;
      try { msg = JSON.parse(raw).detail; } catch { msg = raw.slice(0, 200); }
      throw new Error(msg || `HTTP ${res.status}`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    const parts = [];
    const romParts = [];

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let nl;
      while ((nl = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, nl).trim();
        buffer = buffer.slice(nl + 1);
        if (!line) continue;
        const evt = JSON.parse(line);

        if (evt.type === "meta") {
          duration = evt.duration || 0;
          job.language = evt.language;
        } else if (evt.type === "segment") {
          parts.push(evt.text);
          job.segments.push({
            start: evt.start, end: evt.end, text: evt.text, tanglish: evt.tanglish || "",
            doubt: evt.doubt || [],
          });
          lastEnd = evt.end;
          ta.value = parts.join(" ");
          ta.scrollTop = ta.scrollHeight;
          if (evt.tanglish) {
            romParts.push(evt.tanglish);
            showTanglish(job, romParts.join(" "));
          }
        } else if (evt.type === "done") {
          if (evt.text) ta.value = evt.text;
          job.text = ta.value;
          if (evt.tanglish) showTanglish(job, evt.tanglish);
          job.original = { text: job.text, tanglish: job.tanglish };
        } else if (evt.type === "error") {
          throw new Error(evt.message);
        }
      }
    }

    const secs = Math.round((Date.now() - started) / 1000);
    job.duration = duration;
    job.elapsed = secs;
    const langLabel = LANG_NAMES[job.language] || job.language || "";
    setJobStatus(job, `Done · ${langLabel} · ${fmtTime(duration)} · ${secs}s`);
    job.els.status.classList.remove("err");
  } finally {
    clearInterval(tick);
  }
}

function showTanglish(job, text) {
  const { romTa, romLabel } = job.els;
  if (!romTa) return;
  romTa.value = text;
  romTa.classList.remove("hidden");
  if (romLabel) romLabel.classList.remove("hidden");
  job.tanglish = text;
}

/* ---- top controls ---- */

function updateControls() {
  const haveJobs = jobs.length > 0;
  const pending = jobs.some((j) => j.status === "queued");
  const anyDone = jobs.some((j) => j.status === "done");

  btnTranscribe.disabled = !pending || running;
  btnTranscribe.textContent = running
    ? "Transcribing…"
    : pending && anyDone
    ? "Transcribe remaining"
    : "Transcribe all";

  downloadAll.classList.toggle("hidden", !anyDone);
  btnClear.classList.toggle("hidden", !haveJobs || running);
  for (const b of document.querySelectorAll(".again-btn")) b.disabled = running;

  const count = jobs.length;
  $("dz-file").textContent = count
    ? `${count} file${count > 1 ? "s" : ""} added`
    : "";
}

btnClear.addEventListener("click", async () => {
  if (running) return;
  if (jobs.length && !await ask(
    "This permanently deletes the saved copies on this computer and can't be undone.",
    { title: "Clear all recordings and transcripts?", yes: "Clear all", danger: true }
  )) return;
  if (running) return; // started while the question was open
  for (const j of jobs) if (j._url) URL.revokeObjectURL(j._url);
  jobs = [];
  jobsBox.innerHTML = "";
  await dbClear();
  setStatus($("tr-status"), "");
  updateControls();
});

/* ---- restore saved jobs on load ---- */

async function restoreJobs() {
  try {
    const who = await (await fetch(API + "/api/me")).json();
    me = who.username;
    showPeople(who);
    showLastSignIn(who);
  } catch { return; }
  if (logoutBtn) {
    logoutBtn.classList.remove("hidden");
    logoutBtn.title = "Sign out " + me;
  }
  let records = [], locked = 0;
  try {
    vaultKey = await Vault.keyFor(me);
    if (!vaultKey) {
      notify("Sign out and in again to have them saved in this browser.",
        { kind: "warn", title: "New transcripts won't be saved" });
      return;
    }
    ({ records, locked } = await Vault.all(me, vaultKey));
    const old = await Vault.oldCount();
    if (old && await ask(
      "They were saved before each person had their own login. If they are yours, they will be " +
      "locked to your account. If not, or if you aren't sure, leave them for their owner.",
      { title: `Are the ${old > 1 ? old + " older recordings" : "older recording"} in this browser yours?`,
        yes: old > 1 ? "They are mine" : "It is mine", no: "Not mine, or not sure" }
    )) {
      await Vault.claimOld(me, vaultKey, newId);
      ({ records, locked } = await Vault.all(me, vaultKey));
    }
  } catch { return; }
  if (locked) {
    notify(`${locked > 1 ? "They were" : "It was"} locked with an earlier key.`,
      { kind: "warn", title: `${locked} saved transcript${locked > 1 ? "s" : ""} can't be opened` });
  }
  if (!records.length) return;
  records.sort((a, b) => a.id - b.id);
  for (const r of records) {
    const job = {
      id: r.id,
      rev: r.rev,
      blob: r.blob || null,
      name: r.name,
      mime: r.mime || "",
      baseName: r.baseName || (r.name || "transcript").replace(/\.[^.]+$/, ""),
      status: r.status || "done",
      text: r.text || "",
      tanglish: r.tanglish || "",
      segments: r.segments || [],
      pieces: Cuts.fromSaved(r),
      heard: r.heard || Cuts.kept({ pieces: Cuts.fromSaved(r) }),
      lineStarts: r.lineStarts || null,
      original: r.original || Lines.firstText(r),
      language: r.language || "",
      duration: r.duration || 0,
      elapsed: r.elapsed || 0,
      els: {},
    };
    jobs.push(job);
    renderJobCard(job);
  }
  if (!locked) {
    notify(`${records.length} saved transcript${records.length > 1 ? "s are" : " is"} back on the page.`,
      { kind: "success" });
  }
  updateControls();
}

restoreJobs();

/* ---- download all ---- */

const downloadAll = downloadButton("Download all", transcriptGroups(() => jobs.some((j) => j.original)
  ? "" : "Not kept for these earlier transcripts. Transcribe again to get it."), (what, kind) => {
  const original = what === "original";
  const ready = jobs.filter((j) => j.status === "done" || (j.text && j.text.trim()));
  const done = original ? ready.filter((j) => j.original) : ready;
  if (!done.length) return;
  if (done.length < ready.length) {
    notify(`Not kept for: ${ready.filter((j) => !j.original).map((j) => j.name || "audio").join(", ")}. ` +
      "Transcribe again to get it.", { kind: "warn", title: "Some original transcripts are missing" });
  }
  const forDoc = done.map((j) => jobForDoc(j, original));
  const all = `transcripts${original ? "-original" : ""}`;
  // Word and PDF: one document, every transcript under its own heading.
  if (kind === "docx") return downloadBlob(`${all}.docx`, makeDocx(forDoc));
  if (kind === "pdf") return downloadPdf(`${all}.pdf`, forDoc);
  const used = {};
  const files = done.map((j) => {
    let nm = `${transcriptName(j, original)}.txt`;
    if (used[nm]) nm = `${transcriptName(j, original)}-${used[nm]++}.txt`;
    else used[nm] = 1;
    return { name: nm, text: jobText(j, original) };
  });
  downloadBlob(`${all}.zip`, makeZip(files));
});
downloadAll.classList.add("hidden");
btnClear.before(downloadAll);

/* Minimal, dependency-free ZIP builder (STORE method, no compression).
   Keeps the app fully offline — no external library needed. */
function crc32(bytes) {
  let table = crc32._t;
  if (!table) {
    table = crc32._t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      table[n] = c >>> 0;
    }
  }
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) crc = (crc >>> 8) ^ table[(crc ^ bytes[i]) & 0xff];
  return (crc ^ 0xffffffff) >>> 0;
}

function makeZip(fileEntries) {
  const enc = new TextEncoder();
  const chunks = [];
  let offset = 0;
  const central = [];
  const u16 = (n) => new Uint8Array([n & 255, (n >> 8) & 255]);
  const u32 = (n) =>
    new Uint8Array([n & 255, (n >> 8) & 255, (n >> 16) & 255, (n >>> 24) & 255]);
  const push = (a) => { chunks.push(a); offset += a.length; };

  for (const f of fileEntries) {
    const nameBytes = enc.encode(f.name);
    const data = enc.encode(f.text);
    const crc = crc32(data);
    const localOffset = offset;

    push(u32(0x04034b50)); push(u16(20)); push(u16(0)); push(u16(0));
    push(u16(0)); push(u16(0x21));            // time, date (1 January 1980)
    push(u32(crc)); push(u32(data.length)); push(u32(data.length));
    push(u16(nameBytes.length)); push(u16(0));
    push(nameBytes); push(data);

    const c = [];
    c.push(u32(0x02014b50)); c.push(u16(20)); c.push(u16(20));
    c.push(u16(0)); c.push(u16(0)); c.push(u16(0)); c.push(u16(0x21));
    c.push(u32(crc)); c.push(u32(data.length)); c.push(u32(data.length));
    c.push(u16(nameBytes.length)); c.push(u16(0)); c.push(u16(0));
    c.push(u16(0)); c.push(u16(0)); c.push(u32(0)); c.push(u32(localOffset));
    c.push(nameBytes);
    central.push(c);
  }

  const centralStart = offset;
  let centralSize = 0;
  for (const rec of central) for (const p of rec) { push(p); centralSize += p.length; }

  push(u32(0x06054b50)); push(u16(0)); push(u16(0));
  push(u16(central.length)); push(u16(central.length));
  push(u32(centralSize)); push(u32(centralStart)); push(u16(0));

  const total = chunks.reduce((s, a) => s + a.length, 0);
  const out = new Uint8Array(total);
  let p = 0;
  for (const a of chunks) { out.set(a, p); p += a.length; }
  return new Blob([out], { type: "application/zip" });
}

/* ---------------- Tab 2: Text → IPA ---------------- */

$("btn-ipa").addEventListener("click", async () => {
  const text = $("ipa-input").value.trim();
  const status = $("ipa-status");
  if (!text) { setStatus(status, "Enter some text first.", true); return; }

  $("btn-ipa").disabled = true;
  setStatus(status, "Converting…");

  try {
    const res = await fetch(API + "/api/ipa", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, language: $("ipa-language").value }),
    });
    const data = await readJson(res);

    $("ipa-output").textContent = data.ipa;
    $("ipa-meta").textContent = LANG_NAMES[data.language] || data.language;

    const tWrap = $("ipa-tanglish-wrap");
    if (data.tanglish) {
      $("ipa-tanglish").textContent = data.tanglish;
      tWrap.classList.remove("hidden");
    } else {
      tWrap.classList.add("hidden");
    }

    const grid = $("ipa-words");
    grid.innerHTML = "";
    data.words.forEach(({ word, ipa }) => {
      const card = document.createElement("div");
      card.className = "word-card";
      const w = document.createElement("div");
      w.className = "w";
      w.textContent = word;
      const p = document.createElement("div");
      p.className = "p";
      p.textContent = `/${ipa}/`;
      card.append(w, p);
      grid.appendChild(card);
    });

    $("ipa-result").classList.remove("hidden");
    setStatus(status, "");
  } catch (err) {
    setStatus(status, err.message, true);
  } finally {
    $("btn-ipa").disabled = false;
  }
});

/* ---------------- Tab 3: Morphology ---------------- */

const TENSE_ORDER = ["Past", "Present", "Future"];
let morphData = null; // last analysis, for copy/download

function morphEngineVisibility() {
  const lang = $("morph-language").value;
  const looksTamil = /[஀-௿]/.test($("morph-input").value);
  const show = lang === "ta" || (lang === "auto" && looksTamil);
  $("morph-engine-field").classList.toggle("hidden", !show);
}
$("morph-language").addEventListener("change", morphEngineVisibility);
$("morph-input").addEventListener("input", morphEngineVisibility);
morphEngineVisibility();

$("btn-morph").addEventListener("click", async () => {
  const text = $("morph-input").value.trim();
  const status = $("morph-status");
  if (!text) { setStatus(status, "Enter some text first.", true); return; }

  $("btn-morph").disabled = true;
  setStatus(status, "Analyzing… (the first run may download a language model)");

  try {
    const res = await fetch(API + "/api/morphology", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        language: $("morph-language").value,
        tamil_engine: $("morph-engine").value,
        leave_out: $("morph-leave-out").checked,
      }),
    });
    const data = await readJson(res);
    morphData = data;
    renderMorphology(data);
    $("morph-result").classList.remove("hidden");
    setStatus(status, "");
  } catch (err) {
    setStatus(status, err.message, true);
  } finally {
    $("btn-morph").disabled = false;
  }
});

const ENGINE_NAMES = {
  spacy: "spaCy", stanza: "Stanza", thamizhi: "ThamizhiMorph",
};

/* What is reported for one speaker, as [name, value]. */
function measures(s) {
  const tenses = TENSE_ORDER.filter((t) => s.tense_distribution[t])
    .map((t) => `${t} ${s.tense_distribution[t]}`).join(" · ");
  return [
    ["Utterances", s.utterance_count],
    ["Total words", s.total_words],
    ["Nouns", s.total_nouns],
    ["Verbs", s.total_verbs],
    ["Noun : verb", s.noun_verb_ratio ?? "—"],
    ["MLU (words)", s.mlu_words],
    ...(morphData.language === "en" ? [["MLU (morphemes)", s.mlu_morphemes ?? "—"]] : []),
    ["Type–token ratio", s.type_token_ratio],
    ["Verb tenses", tenses || "—"],
    ["Left out", s.left_out],
  ];
}

function renderMorphology(data) {
  $("morph-meta").textContent =
    `${LANG_NAMES[data.language] || data.language} · ${ENGINE_NAMES[data.engine] || data.engine}`;

  $("morph-notes").replaceChildren(...data.notes.map((text) => {
    const p = document.createElement("p");
    p.className = "notice";
    p.textContent = text;
    return p;
  }));

  /* --- summary: a column for each speaker, or cards if there is only one --- */
  const box = $("morph-summary"), several = data.speakers.length > 0;
  $("morph-speakers").parentElement.classList.toggle("hidden", !several);
  box.classList.toggle("hidden", several);
  if (several) {
    const columns = data.speakers.map((p) => measures(p.summary));
    const head = document.createElement("tr"), rows = [head];
    const cell = (tr, tag, text) => { const c = document.createElement(tag); c.textContent = text; tr.append(c); };
    cell(head, "th", "");
    for (const p of data.speakers) cell(head, "th", p.speaker || "No label");
    columns[0].forEach(([label], n) => {
      const tr = document.createElement("tr");
      cell(tr, "th", label);
      for (const column of columns) cell(tr, "td", column[n][1]);
      rows.push(tr);
    });
    $("morph-speakers").replaceChildren(...rows);
  }
  box.innerHTML = "";
  for (const [label, value] of measures(data.summary)) {
    const card = document.createElement("div");
    card.className = "stat-card";
    const v = document.createElement("div");
    v.className = "stat-value";
    v.textContent = value;
    const l = document.createElement("div");
    l.className = "stat-label";
    l.textContent = label;
    card.append(v, l);
    box.appendChild(card);
  }

  /* --- per-utterance cards --- */
  const list = $("morph-utterances");
  list.innerHTML = "";
  data.utterances.forEach((u, i) => {
    const card = document.createElement("div");
    card.className = "utt-card";

    const head = document.createElement("div");
    head.className = "utt-head";
    const title = document.createElement("div");
    title.className = "utt-text";
    title.textContent =
      `${i + 1}. ${u.speaker ? u.speaker + ": " : ""}${u.text}`;
    const counts = document.createElement("div");
    counts.className = "utt-counts";
    const tenseStr = TENSE_ORDER
      .filter((t) => u.tenses[t])
      .map((t) => `${t.toLowerCase()} ×${u.tenses[t]}`)
      .join(", ");
    counts.innerHTML =
      `<span class="chip chip-noun">nouns ${u.noun_count}</span>` +
      `<span class="chip chip-verb">verbs ${u.verb_count}</span>` +
      `<span class="chip">words ${u.word_count}</span>` +
      (tenseStr ? `<span class="chip chip-tense">${tenseStr}</span>` : "") +
      (u.left_out.length ? `<span class="chip" title="Fillers, repeats and broken-off words">left out: ` +
        `${u.left_out.map((w) => escapeHtml(w.word)).join(", ")}</span>` : "");
    head.append(title, counts);

    const table = document.createElement("table");
    table.className = "morph-table";
    const showMorphemes = u.words.some((w) => w.morphemes != null);
    table.innerHTML =
      `<thead><tr><th>Word</th><th>Lemma</th><th>Part of speech</th>` +
      `<th>Tense</th><th>Features</th>` +
      (showMorphemes ? "<th>Morphemes</th>" : "") +
      `</tr></thead>`;
    const tbody = document.createElement("tbody");
    for (const w of u.words) {
      const tr = document.createElement("tr");
      const posClass =
        w.upos === "NOUN" || w.upos === "PROPN" ? "pos-noun" :
        w.upos === "VERB" || w.upos === "AUX" ? "pos-verb" :
        w.pos === "unknown" ? "pos-unknown" : "";
      tr.innerHTML =
        `<td class="w-cell">${escapeHtml(w.word)}</td>` +
        `<td>${escapeHtml(w.lemma || "")}</td>` +
        `<td class="${posClass}">${escapeHtml(w.pos)}</td>` +
        `<td>${w.tense ? escapeHtml(w.tense) : "—"}</td>` +
        `<td class="feat-cell">${escapeHtml(w.features || w.analysis || "—")}</td>` +
        (showMorphemes ? `<td>${w.morphemes ?? "—"}</td>` : "");
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);

    card.append(head, table);
    list.appendChild(card);
  });
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function morphReport(data) {
  const lines = [];
  lines.push("MORPHOLOGICAL ANALYSIS (Speech Elf)");
  lines.push(`Language: ${LANG_NAMES[data.language] || data.language}` +
             ` · Engine: ${ENGINE_NAMES[data.engine] || data.engine}`);
  lines.push("");
  for (const { speaker, summary } of data.speakers.length ? data.speakers : [{ summary: data.summary }]) {
    lines.push(data.speakers.length ? `SUMMARY: ${speaker || "No label"}` : "SUMMARY");
    for (const [label, value] of measures(summary)) lines.push(`  ${(label + ":").padEnd(19)}${value}`);
    lines.push("");
  }
  if (data.notes.length) lines.push("CHECK", ...data.notes.map((n) => `  ${n}`), "");
  lines.push("UTTERANCES");
  data.utterances.forEach((u, i) => {
    lines.push(`${i + 1}. ${u.speaker ? u.speaker + ": " : ""}${u.text}`);
    lines.push(`   words ${u.word_count} · nouns ${u.noun_count} · verbs ${u.verb_count}` +
      (Object.keys(u.tenses).length
        ? " · tenses: " + TENSE_ORDER.filter((t) => u.tenses[t])
            .map((t) => `${t} ×${u.tenses[t]}`).join(", ")
        : "") +
      (u.left_out.length ? ` · left out: ${u.left_out.map((w) => w.word).join(", ")}` : ""));
    for (const w of u.words) {
      lines.push(`     ${w.word} — ${w.lemma || ""} · ${w.pos}` +
        (w.tense ? ` · ${w.tense}` : "") +
        (w.features || w.analysis ? ` · ${w.features || w.analysis}` : ""));
    }
    lines.push("");
  });
  return lines.join("\n");
}

$("btn-copy-morph").addEventListener("click", (e) => {
  if (morphData) copyText(e.target, morphReport(morphData));
});

$("btn-download-morph").addEventListener("click", () => {
  if (morphData) downloadText("morphology-analysis.txt", morphReport(morphData));
});

$("btn-copy-ipa").addEventListener("click", (e) =>
  copyText(e.target, $("ipa-output").textContent)
);

$("btn-download-ipa").addEventListener("click", () => {
  const original = $("ipa-input").value.trim();
  const ipa = $("ipa-output").textContent;
  const rom = $("ipa-tanglish").textContent.trim();
  let out = `TEXT\n${original}\n\nIPA\n${ipa}\n`;
  if (rom) out += `\nTANGLISH\n${rom}\n`;
  downloadText("ipa-transcription.txt", out);
});

/* ================= Live dictation =================
   Private, Whisper-based. The mic is recorded in short clips that are cut
   at natural pauses and sent to this server's /api/dictate, which runs the
   same offline Whisper models. Nothing leaves the machine the server runs
   on, and it works in every browser. */

const DICT_MIME = (() => {
  if (!window.MediaRecorder) return "";
  const candidates = [
    "audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4",
  ];
  return candidates.find((m) => MediaRecorder.isTypeSupported(m)) || "";
})();
const DICT_EXT =
  DICT_MIME.includes("ogg") ? "ogg" : DICT_MIME.includes("mp4") ? "m4a" : "webm";

let activeDictation = null; // only one tab records at a time

function friendlyMicError(err) {
  const name = err && err.name;
  if (name === "NotAllowedError" || name === "SecurityError")
    return "Microphone access was blocked — allow the mic for this site and try again.";
  if (name === "NotFoundError") return "No microphone found.";
  return (err && err.message) || "Could not start dictation.";
}

/* Dictated text is appended to a textarea, preserving what was there. */
function textareaAppendTarget(ta, onShow) {
  let base = "";
  return {
    begin() {
      if (onShow) onShow();
      base = ta.value.replace(/\s+$/, "");
      if (base) base += "\n";
    },
    update(text) {
      ta.value = base + text;
      ta.scrollTop = ta.scrollHeight;
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    },
  };
}

function setupDictation(cfg) {
  const inst = Object.assign({ active: false, cleanup: [], _pending: 0 }, cfg);

  cfg.btn.addEventListener("click", async () => {
    if (inst.active) { stopDictation(inst); return; }
    if (activeDictation) stopDictation(activeDictation);
    try {
      inst.active = true;
      activeDictation = inst;
      inst.target.begin();
      setDictButton(inst, true);
      await startWhisperDictation(inst);
    } catch (err) {
      stopDictation(inst);
      setStatus(inst.status, friendlyMicError(err), true);
    }
  });
  return inst;
}

function setDictButton(inst, recording) {
  inst.btn.classList.toggle("recording", recording);
  inst.btn.setAttribute("aria-label", recording ? "Stop dictation" : "Start dictation");
  inst.btn.title = recording ? "Stop dictation" : "Dictate";
}

function stopDictation(inst) {
  const wasActive = inst.active;
  inst.active = false;
  if (activeDictation === inst) activeDictation = null;
  if (inst._flush) { try { inst._flush(); } catch {} inst._flush = null; }
  inst.cleanup.forEach((fn) => { try { fn(); } catch {} });
  inst.cleanup = [];
  setDictButton(inst, false);
  if (wasActive)
    setStatus(inst.status, inst._pending ? "Transcribing final clip…" : "");
}

/* ---- Private Whisper via /api/dictate ----
   Records short clips, cutting at pauses (so words aren't split), and sends
   each finished clip to the server. Transcribed text accumulates live. */

async function startWhisperDictation(inst) {
  if (!DICT_MIME || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia)
    throw new Error("Microphone recording is not supported in this browser.");

  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true },
  });
  inst.cleanup.push(() => stream.getTracks().forEach((t) => t.stop()));

  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 2048;
  ctx.createMediaStreamSource(stream).connect(analyser);
  const buf = new Uint8Array(analyser.fftSize);
  inst.cleanup.push(() => ctx.close().catch(() => {}));

  const SILENCE_RMS = 0.012; // below this = silence
  const SPEECH_RMS = 0.02;   // above this = definitely speech

  let finalized = "";
  let problem = ""; // stays on screen once dictation ends
  let chain = Promise.resolve(); // clips are transcribed in order
  let recorder = null;
  let segStart = 0;
  let silentMs = 0;
  let hadSpeech = false;

  const refreshStatus = () => {
    if (inst.active) {
      setStatus(
        inst.status,
        inst._pending ? "Listening… (transcribing)" : "Listening…"
      );
    } else if (inst._pending) {
      setStatus(inst.status, "Transcribing final clip…");
    }
  };

  const sendClip = (blob) => {
    if (!blob || blob.size < 2000) return;
    inst._pending++;
    refreshStatus();
    chain = chain
      .then(async () => {
        const form = new FormData();
        form.append("file", blob, "dictation." + DICT_EXT);
        form.append("language", inst.getLanguage());
        if (inst.getHotwords) form.append("hotwords", inst.getHotwords() || "");
        const res = await fetch(API + "/api/dictate", { method: "POST", body: form });
        const data = await readJson(res);
        const text = (data.text || "").trim();
        if (text) {
          finalized = finalized ? finalized + " " + text : text;
          inst.target.update(finalized);
        }
      })
      .catch((err) => { problem = err.message; setStatus(inst.status, problem, true); })
      .finally(() => {
        inst._pending--;
        if (inst.active) refreshStatus();
        else if (!inst._pending && problem) setStatus(inst.status, problem, true);
        else if (!inst._pending)
          setStatus(inst.status, finalized ? "Done." : "No speech detected.");
      });
  };

  const startSegment = () => {
    const segChunks = [];
    const r = new MediaRecorder(stream, DICT_MIME ? { mimeType: DICT_MIME } : undefined);
    r.ondataavailable = (e) => { if (e.data && e.data.size) segChunks.push(e.data); };
    r._chunks = segChunks;
    recorder = r;
    r.start(250);
    segStart = performance.now();
    silentMs = 0;
    hadSpeech = false;
  };

  const endSegment = (restart) => {
    const r = recorder;
    if (!r) return;
    const send = hadSpeech;
    r.onstop = () => {
      if (send) sendClip(new Blob(r._chunks, { type: DICT_MIME || "audio/webm" }));
    };
    try { if (r.state !== "inactive") r.stop(); } catch {}
    recorder = null;
    if (restart && inst.active) startSegment();
  };
  inst._flush = () => endSegment(false);

  const tick = setInterval(() => {
    if (!recorder) return;
    analyser.getByteTimeDomainData(buf);
    let sum = 0;
    for (let i = 0; i < buf.length; i++) {
      const v = (buf[i] - 128) / 128;
      sum += v * v;
    }
    const rms = Math.sqrt(sum / buf.length);
    if (rms > SPEECH_RMS) hadSpeech = true;
    silentMs = rms < SILENCE_RMS ? silentMs + 150 : 0;
    const elapsed = performance.now() - segStart;
    if (
      (hadSpeech && elapsed >= 3500 && silentMs >= 500) || // pause → ship clip
      (!hadSpeech && elapsed >= 5000) ||                    // pure silence → discard
      elapsed >= 12000                                      // hard cap → keep it live
    ) {
      endSegment(true);
    }
  }, 150);
  inst.cleanup.push(() => clearInterval(tick));

  startSegment();
  refreshStatus();
}

/* ---- Wire dictation into the IPA and Morphology tabs ---- */

setupDictation({
  btn: $("dict-ipa-btn"),
  status: $("dict-ipa-status"),
  getLanguage: () => $("ipa-language").value,
  target: textareaAppendTarget($("ipa-input")),
});

setupDictation({
  btn: $("dict-morph-btn"),
  status: $("dict-morph-status"),
  getLanguage: () => $("morph-language").value,
  target: textareaAppendTarget($("morph-input")),
});
