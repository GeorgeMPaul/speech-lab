const form = document.getElementById("login-form");
const errEl = document.getElementById("login-error");
const btn = document.getElementById("login-btn");

// Whoever used this browser last: their saved copies stay locked from here on.
try { Vault.lock().catch(() => {}); } catch {}

const show = (id) => {
  for (const f of document.querySelectorAll(".login-card")) {
    f.classList.toggle("hidden", f.id !== id);
  }
  return document.getElementById(id);
};

async function saveVault(vault) {
  const res = await fetch("/api/vault", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(vault),
  });
  if (!res.ok) throw new Error("The key could not be saved.");
}

// Unlock this person's saved copies, asking for what is needed first.
async function openVault(username, password, vault) {
  if (vault === undefined) return; // an older server
  if (vault && await Vault.unlock(username, password, vault)) return;
  if (vault && await askForKey(username, password, vault)) return;
  const made = await Vault.create(username, password);
  document.getElementById("recovery-key").textContent = made.recoveryKey;
  const page = show("key-new");
  await new Promise((done) => page.addEventListener("submit", (e) => {
    e.preventDefault();
    done();
  }, { once: true }));
  await saveVault(made.vault);
  await made.hold();
}

// true once opened; false if the person gives up their earlier copies.
function askForKey(username, password, vault) {
  const page = show("key-ask");
  const err = document.getElementById("recovery-error");
  return new Promise((done, fail) => {
    page.addEventListener("submit", async (e) => {
      e.preventDefault();
      err.classList.add("working");
      err.textContent = "Checking…";
      try {
        const updated = await Vault.recover(
          username, document.getElementById("recovery-typed").value, password, vault);
        err.classList.remove("working");
        if (!updated) {
          err.textContent = "That key doesn't fit. Check each letter and number.";
          return;
        }
        await saveVault(updated);
        done(true);
      } catch (x) { fail(x); }
    });
    const sure = document.getElementById("lose-key");
    document.getElementById("recovery-lost").addEventListener("click", () => {
      sure.returnValue = "";
      sure.showModal();
    });
    sure.addEventListener("close", () => { if (sure.returnValue === "yes") done(false); });
  });
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  errEl.textContent = "";
  btn.disabled = true;
  btn.textContent = "Signing in…";
  try {
    const res = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: document.getElementById("login-username").value.trim(),
        password: document.getElementById("login-password").value,
        code: document.getElementById("login-code").value,
      }),
    });
    if (res.ok) {
      const { username, vault } = await res.json();
      const password = document.getElementById("login-password").value;
      form.reset();
      // Without its key the app still works, but doesn't keep copies.
      try { await openVault(username, password, vault); } catch {}
      window.location.href = "/";
      return;
    }
    const data = await res.json().catch(() => ({}));
    errEl.textContent = typeof data.detail === "string"
      ? data.detail : "Wrong username, password or code.";
    document.getElementById("login-code").value = "";
  } catch {
    errEl.textContent = "Could not reach the server. Is it running?";
  }
  btn.disabled = false;
  btn.textContent = "Sign in";
});
