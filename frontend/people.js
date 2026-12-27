const el = (id) => document.getElementById(id);
const make = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text) n.textContent = text;
  return n;
};

async function api(url, body) {
  const res = await fetch(url, body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (res.status === 401) { location.replace("/login.html"); throw new Error("Signed out."); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That did not work.");
  return data;
}

function card(r, isPublic) {
  const form = make("form", "login-card");
  const what = make("p");
  if (r.web) {
    what.append(make("strong", "", r.name), " · ", make("strong", "", r.email),
      ` asks for a new account with the username ${r.username}.`);
  } else {
    what.append(make("strong", "", r.username), r.reset
      ? " asks to reset their login. Approving replaces their password and phone."
      : " asks for a new account.");
  }
  const when = make("p", "status",
    `${new Date(r.created * 1000).toLocaleString()} · ${r.web ? "asked on the website" : `from ${r.address}`}`);
  const row = make("div", "people-row");
  const code = make("input");
  code.placeholder = "Approval code";
  code.setAttribute("aria-label", `Approval code from ${r.username}`);
  code.autocomplete = "off";
  code.required = !r.web;
  const yes = make("button", "btn primary", "Approve");
  const no = make("button", "btn", "Refuse");
  no.type = "button";
  const err = make("p", "login-error");
  err.setAttribute("role", "alert");
  row.append(...(r.web ? [] : [code]), yes, no);
  form.append(what, when);
  if (r.web) {
    yes.disabled = r.taken;
    form.append(make("p", "", r.taken
      ? "This username is already in use. Refuse, and ask them to choose another one."
      : "Do you recognise this person and this exact email address? Anyone can type any name " +
        "on the website. If you are unsure, refuse or ask them first."));
    if (r.twice) form.append(make("p", "login-error",
      "There is another request with this email address or username. Ask the person which " +
      "one is theirs before you approve."));
  }
  form.append(row, err);
  const decide = async (approve) => {
    try {
      await api("/api/people/decide", { id: r.id, approve, code: code.value });
      el("next").classList.toggle("hidden", !(approve && r.web));
      if (approve && r.web && isPublic) {
        el("next").replaceChildren(`${r.username} is approved. Tell them at `,
          make("strong", "", r.email), ` that they can sign in at ${location.origin}.`);
      } else if (approve && r.web) {
        const link = make("a", "link", "Tailscale machines");
        link.href = "https://console.tailscale.com/admin/machines";
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        el("next").replaceChildren(`${r.username} is approved. Now let them in: open `, link,
          ", click the menu beside this computer, choose Share and enter exactly ",
          make("strong", "", r.email), ".");
      }
      if (!(approve && r.web)) {
        notify(approve
          ? `Tell them they can sign in now${r.reset ? " with their new password" : ""}.`
          : "They haven't been told. There are no emails.",
        { kind: approve ? "success" : "info", title: `${r.username} is ${approve ? "approved" : "refused"}` });
      }
      await load();
    } catch (e) { err.textContent = e.message; }
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); decide(true); });
  no.addEventListener("click", async () => {
    if (await ask("They can ask again later.", { title: `Refuse the request for "${r.username}"?`,
      yes: "Refuse", danger: true })) decide(false);
  });
  return form;
}

async function act(url, body, done) {
  try {
    notify(done(await api(url, body)), { kind: "success" });
    await load();
  } catch (e) { notify(e.message, { kind: "error" }); }
}

function showSecurity(open, w, isPublic, backup) {
  el("backup").textContent = backup.problem || (backup.last
    ? `The accounts file was last backed up on ${new Date(backup.last + "T12:00").toLocaleDateString()}, ` +
      (backup.second ? "also to the second folder." : "on this disk only. See BACKUP_DIR in the README for a second copy.")
    : "The accounts file has not been backed up yet.");
  el("backup").classList.toggle("error", !!backup.problem || !backup.last);
  el("public").textContent = isPublic
    ? "Public access is on: anyone on the internet can open the sign-in page."
    : "Public access is off: only this computer and your private network can open Speech Elf.";
  const tries = (n) => `${n} wrong ${n === 1 ? "try" : "tries"}`;
  const lines = w.accounts.map((a) =>
    `${a.who}: ${tries(a.tries)}${a.blocked ? ", and blocked for a while" : ""}`);
  if (w.unknown.tries) {
    lines.push(`Names that don't exist: ${tries(w.unknown.tries)} from ` +
      `${w.unknown.addresses} address${w.unknown.addresses === 1 ? "" : "es"}`);
  }
  for (const p of w.new_places) {
    lines.push(`${p.who} signed in from a new address, ${p.address}, on ` +
      new Date(p.time * 1000).toLocaleString());
  }
  el("warnings").replaceChildren(...(lines.length ? lines : ["Nothing unusual in the last 7 days."])
    .map((t) => make("li", "", t)));
  el("warnings").classList.toggle("notice", lines.length > 0);
  const btn = el("toggle-requests");
  btn.textContent = open ? "Stop new requests" : "Allow new requests";
  btn.onclick = () => act("/api/people/requests", { open: !open }, (r) => r.open
    ? "People can ask for accounts and resets again."
    : "Nobody can ask for an account or a reset until you allow it again.");
}

el("sign-out-all").addEventListener("click", async () => {
  if (await ask("That includes you. Transcriptions in progress may be lost.",
    { title: "Sign everyone out?", yes: "Sign everyone out", danger: true })) {
    api("/api/people/sign-out-all", {}).then(() => location.replace("/login.html"),
      (e) => notify(e.message, { kind: "error" }));
  }
});

async function load() {
  try {
    const { waiting, users, open, warnings, public: isPublic, backup } = await api("/api/people");
    showSecurity(open, warnings, isPublic, backup);
    el("waiting").replaceChildren(...(waiting.length
      ? waiting.map((r) => card(r, isPublic)) : [make("p", "status", "No requests.")]));
    el("users").replaceChildren(...users.map((u) => {
      const li = make("li", "", u.username + (u.email ? ` · ${u.name}, ${u.email}` : "") +
        (u.admin ? " (approves others)" : "") + (u.ready ? "" : " (not set up yet)") + " ");
      if (!u.admin) {
        const btn = make("button", "link", "Remove");
        btn.type = "button";
        btn.addEventListener("click", async () => {
          if (await ask("They are signed out at once and can't sign in again unless you approve " +
            "a new account.", { title: `Remove "${u.username}"?`, yes: "Remove", danger: true })) {
            act("/api/people/remove", { username: u.username }, () => `${u.username} is removed.`);
          }
        });
        li.append(btn);
      }
      return li;
    }));
  } catch (e) {
    el("waiting").replaceChildren(make("p", "status error", e.message));
  }
}

async function checkWebsite() {
  const line = el("website");
  line.textContent = "Checking the website for requests…";
  line.classList.add("working");
  try {
    const { on, problem, new: found } = await api("/api/people/check", {});
    line.textContent = !on ? "" : problem || "Checked the website for requests just now.";
    line.classList.toggle("error", !!problem);
    if (found) await load();
  } catch (e) { line.textContent = ""; }
  line.classList.remove("working");
}
load().then(checkWebsite);
