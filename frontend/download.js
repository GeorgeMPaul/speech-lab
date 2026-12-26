/* Speech Elf — the Download button: the edited transcript in Word when pressed, the rest
   from its menu. Word and text files are made in the browser. For a PDF the text goes to Speech
   Elf's own computer, which joins Tamil letters correctly and keeps no copy. */

const TEXT_KINDS = [["docx", "Word"], ["pdf", "PDF"], ["txt", "Text"]];
const AUDIO_KINDS = [["mp3", "MP3"], ["wav", "WAV"]];

function downloadBlob(filename, blob) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  // Not at once: some browsers are still reading it.
  setTimeout(() => URL.revokeObjectURL(a.href), 60 * 1000);
}

/* items: [{ title, about, text, tanglish }] */
async function downloadPdf(filename, items) {
  const res = await fetch(API + "/api/transcript/pdf", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items }),
  });
  if (!res.ok) await readJson(res); // throws, with the reason
  downloadBlob(filename, await res.blob());
}

/* What the kept clips sound like, joined. Speech Elf's own computer makes the file,
   as it can read every kind of recording, and deletes both when it is sent. */
async function downloadAudio(filename, job, kind) {
  const form = new FormData();
  form.append("kind", kind);
  Cuts.toForm(job, form);
  form.append("file", jobBlob(job), job.name);
  const res = await fetch(API + "/api/audio", { method: "POST", body: form });
  if (!res.ok) await readJson(res); // throws, with the reason
  downloadBlob(filename, await res.blob());
}

/* groups: [{ what, title, about, kinds, missing() }], where missing says why this
   can't be had now, or "". onPick(what, kind) may return a promise; a failure is
   shown. The button itself gives the first kind of the first group. */
function downloadButton(label, groups, onPick) {
  const wrap = document.createElement("span");
  wrap.className = "split-btn";
  const main = btn(label, "");
  main.type = "button";
  main.title = "Download the edited transcript as a Word document";
  const more = btn("", "");
  more.type = "button";
  more.className = "btn split-more";
  more.setAttribute("aria-label", "Choose what to download");
  more.setAttribute("aria-haspopup", "menu");
  more.setAttribute("aria-expanded", "false");
  const menu = document.createElement("div");
  menu.className = "split-menu hidden";
  menu.setAttribute("role", "menu");

  const choices = () => [...menu.querySelectorAll("button:not(:disabled)")];
  const outside = (e) => { if (!wrap.contains(e.target)) show(false); };
  function show(open) {
    menu.classList.toggle("hidden", !open);
    more.setAttribute("aria-expanded", String(open));
    document[open ? "addEventListener" : "removeEventListener"]("pointerdown", outside);
    if (!open) return;
    menu.classList.remove("from-left");
    menu.classList.toggle("from-left", menu.getBoundingClientRect().left < 8); // narrow screens
    for (const check of checks) check();
    choices()[0].focus();
  }
  async function pick(what, kind) {
    show(false);
    main.disabled = more.disabled = true;
    const slow = setTimeout(() => { main.textContent = "Making the file…"; }, 500);
    try { await onPick(what, kind); }
    catch (err) { notify(err.message, { kind: "error", title: "The file wasn't made" }); }
    finally {
      clearTimeout(slow);
      main.textContent = label;
      main.disabled = more.disabled = false;
    }
  }
  const checks = [];
  for (const { what, title, about, kinds, missing } of groups) {
    const group = document.createElement("div");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", title);
    const head = document.createElement("p");
    head.className = "split-head";
    const note = document.createElement("small");
    head.append(title, note);
    const row = document.createElement("div");
    row.className = "split-kinds";
    for (const [kind, name] of kinds) {
      const item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "menuitem");
      item.setAttribute("aria-label", `${title}, ${name}`);
      item.tabIndex = -1;
      item.textContent = name;
      item.addEventListener("click", () => { pick(what, kind); more.focus(); });
      row.append(item);
    }
    checks.push(() => {
      const why = missing ? missing() : "";
      note.textContent = why || about;
      for (const item of row.children) item.disabled = !!why;
    });
    group.append(head, row);
    menu.append(group);
  }
  main.addEventListener("click", () => pick(groups[0].what, groups[0].kinds[0][0]));
  more.addEventListener("click", () => show(menu.classList.contains("hidden")));
  wrap.addEventListener("keydown", (e) => {
    if (menu.classList.contains("hidden")) {
      if (e.key === "ArrowDown") { e.preventDefault(); show(true); }
      return;
    }
    const items = choices(), at = items.indexOf(document.activeElement);
    if (e.key === "Escape") { show(false); more.focus(); }
    else if (e.key === "Tab") show(false);
    else if (e.key === "ArrowDown" || e.key === "ArrowRight") items[(at + 1) % items.length].focus();
    else if (e.key === "ArrowUp" || e.key === "ArrowLeft") items[(at - 1 + items.length) % items.length].focus();
    else return;
    if (e.key !== "Tab") e.preventDefault();
  });
  wrap.append(main, more, menu);
  return wrap;
}
