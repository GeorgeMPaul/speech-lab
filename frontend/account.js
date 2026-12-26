const el = (id) => document.getElementById(id);
let draft = null;

if (new URLSearchParams(location.search).has("reset")) {
  el("title").textContent = "Reset your login";
  el("intro").textContent = "Enter your username and choose a new password. You will also " +
    "link your authenticator app again. The person who runs Speech Elf has to approve the " +
    "reset. Until then, your old login keeps working.";
}

async function send(form, url, body) {
  const err = form.querySelector(".login-error"), btn = form.querySelector(".btn");
  err.textContent = "";
  btn.disabled = true;
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) return data;
    err.textContent = typeof data.detail === "string" ? data.detail : "Please check what you typed.";
  } catch {
    err.textContent = "Could not reach the server. Is it running?";
  } finally {
    btn.disabled = false;
  }
  return null;
}

const show = (id) => {
  for (const s of ["step1", "step2", "step3"]) el(s).classList.toggle("hidden", s !== id);
};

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
  draft = await send(el("step1"), "/api/request",
    { username: el("username").value.trim(), password: el("password").value });
  if (!draft) return;
  drawQR(draft.qr);
  el("key").textContent = draft.key.match(/.{1,4}/g).join(" ");
  show("step2");
  el("code").focus();
});

el("step2").addEventListener("submit", async (e) => {
  e.preventDefault();
  const done = await send(el("step2"), "/api/request/confirm",
    { id: draft.id, code: el("code").value });
  el("code").value = "";
  if (!done) return;
  el("approval").textContent = done.approval_code;
  el("step1").reset();
  el("key").textContent = "";
  drawQR(["0"]);
  show("step3");
});
