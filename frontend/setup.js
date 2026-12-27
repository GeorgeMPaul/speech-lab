/* The first start of the installed version: the account, then the speech models. */
const el = (id) => document.getElementById(id);

// The Speech Elf window opens this page with a key after the #. It is kept for this tab only.
if (location.hash.length > 1) {
  sessionStorage.setItem("se-setup", location.hash.slice(1));
  history.replaceState(null, "", location.pathname + location.search);
}
// "Forgot password or new phone" in that window: a new login for someone who has one.
const reset = new URLSearchParams(location.search).has("reset");
const key = sessionStorage.getItem("se-setup") || "";
const SIZES = {
  large: ["Best", "Most accurate. For computers with 16 GB of memory or more."],
  medium: ["Medium", "For computers with 8 GB of memory."],
  small: ["Small", "Quickest, with more mistakes."],
};
const gb = (bytes) => (bytes / 1e9).toFixed(1) + " GB";
let draft = null;
// "Speech models" in that window: add another size later.
let adding = new URLSearchParams(location.search).has("models");

const show = (id) => {
  for (const card of document.querySelectorAll(".login-card")) card.classList.toggle("hidden", card.id !== id);
};

async function call(path, body, form) {
  const err = form && form.querySelector(".login-error"), btn = form && form.querySelector(".btn");
  if (form) { err.textContent = ""; btn.disabled = true; }
  try {
    const res = await fetch("/api/setup" + path, {
      method: body ? "POST" : "GET",
      headers: { "X-Setup-Key": key, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body && JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) return data;
    if (res.status === 403) show("closed");
    if (form) err.textContent = typeof data.detail === "string" ? data.detail : "Please check what you typed.";
  } catch {
    if (form) err.textContent = "Speech Elf doesn't answer. Is its window still open?";
  } finally {
    if (form) btn.disabled = false;
  }
  return null;
}

function drawQR(rows) {
  const c = el("qr"), size = 6;
  if (!rows.length) { c.classList.add("hidden"); return; }
  c.width = rows[0].length * size;
  c.height = rows.length * size;
  const g = c.getContext("2d");
  g.fillStyle = "#fff";
  g.fillRect(0, 0, c.width, c.height);
  g.fillStyle = "#000";
  rows.forEach((row, y) => [...row].forEach((v, x) => {
    if (v === "1") g.fillRect(x * size, y * size, size, size);
  }));
}

el("step1").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (el("password").value !== el("again").value) {
    el("step1").querySelector(".login-error").textContent = "The passwords do not match.";
    return;
  }
  draft = await call("/account", { username: el("username").value.trim(), password: el("password").value, reset }, el("step1"));
  if (!draft) return;
  drawQR(draft.qr);
  el("key").textContent = draft.key.match(/.{1,4}/g).join(" ");
  show("step2");
  el("code").focus();
});

el("step2").addEventListener("submit", async (e) => {
  e.preventDefault();
  const done = await call("/account/confirm", { id: draft.id, code: el("code").value, reset }, el("step2"));
  el("code").value = "";
  if (!done) return;
  el("step1").reset();
  el("key").textContent = "";
  drawQR(["0"]);
  if (reset) show("ready"); else next();
});

function offer(state) {
  // After a problem, the size that is here already is chosen, so only the rest is fetched.
  const have = Object.keys(SIZES).find((size) => state.whisper[size].here);
  el("sizes").replaceChildren(...Object.entries(SIZES).map(([size, [name, about]]) => {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "radio";
    input.name = "whisper";
    input.value = size;
    input.checked = size === (have || state.advised);
    const text = document.createElement("span");
    const title = document.createElement("b");
    title.textContent = `${name} · ${state.whisper[size].here ? "on this computer" : gb(state.whisper[size].bytes)}`;
    if (size === state.advised) title.textContent += " · suits this computer";
    text.append(title, document.createElement("br"), about);
    label.append(input, text);
    return label;
  }));
  el("skip").classList.toggle("hidden", !have);
}

function progress(d) {
  el("sizes").classList.toggle("hidden", d.running);
  el("download").classList.toggle("hidden", d.running);
  el("progress").classList.toggle("hidden", !d.running);
  el("bar").value = d.total ? d.done / d.total : 0;
  el("now").textContent = `${gb(d.done)} of ${gb(d.total)}` + (d.now ? ` · ${d.now}` : "");
}

async function watch() {
  for (;;) {
    const state = await call("");
    if (state) {
      progress(state.download);
      if (!state.download.running) return next(state);
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
}

el("step3").addEventListener("submit", async (e) => {
  e.preventDefault();
  const size = el("step3").querySelector("input:checked").value;
  if (await call("/download", { whisper: size }, el("step3"))) { adding = false; watch(); }
});

async function next(state) {
  state = state || await call("");
  if (!state) { if (!key) show("closed"); return; }
  if (reset && state.names.length) {
    if (state.names.length === 1) el("username").value = state.names[0];
    show("step1");
    el(state.names.length === 1 ? "password" : "username").focus();
    return;
  }
  if (!state.account) { show("step1"); el("username").focus(); return; }
  if (state.download.running) { show("step3"); watch(); return; }
  const whisper = Object.values(state.whisper).some((w) => w.here);
  if (adding && whisper) el("step3").querySelector(".step").textContent = "Speech models";
  if (whisper && !adding && !state.download.problems.length) { show("ready"); return; }
  offer(state);
  progress(state.download);
  show("step3");
  el("step3").querySelector(".login-error").textContent = state.download.problems.join(" ");
}

if (reset) {
  el("step1").querySelector(".step").textContent = "Step 1 of 2";
  el("step2").querySelector(".step").textContent = "Step 2 of 2";
  el("hello").textContent = "Set a new password";
  el("about").textContent = "Type your username and a new password. You will link your phone again "
    + "in the next step. To open what you saved before, you then need your recovery key.";
  el("after").textContent = "Sign in with your new password and the code from your phone. Then use "
    + "your recovery key to open what you saved before.";
}
el("disk").textContent = /Mac/.test(navigator.platform) ? "FileVault"
  : /Win/.test(navigator.platform) ? "BitLocker or device encryption" : "disk encryption";
next();
