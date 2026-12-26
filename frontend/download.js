/* Speech Elf — the Download button: Word when pressed, other kinds from its menu.
   Word and text files are made in the browser. For a PDF the text goes to Speech
   Elf's own computer, which joins Tamil letters correctly and keeps no copy. */

const DOWNLOAD_KINDS = [["docx", "Word (.docx)"], ["pdf", "PDF (.pdf)"], ["txt", "Text (.txt)"]];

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

/* The transcript with the corrections made here, or as the model first gave it.
   onPick(kind, original) may return a promise; a failure is shown.
   noOriginal() says why the original can't be had, or "". */
function downloadButton(label, onPick, noOriginal) {
  const wrap = document.createElement("span");
  wrap.className = "split-btn";
  const main = btn(label, "");
  main.type = "button";
  main.title = "Download the edited transcript as a Word document";
  const more = btn("", "");
  more.type = "button";
  more.className = "btn split-more";
  more.setAttribute("aria-label", "Choose the transcript and the kind of file");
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
    const why = noOriginal();
    reason.textContent = why;
    reason.classList.toggle("hidden", !why);
    for (const item of menu.querySelectorAll(".is-original")) item.disabled = !!why;
    choices()[0].focus();
  }
  async function pick(kind, original) {
    show(false);
    main.disabled = more.disabled = true;
    try { await onPick(kind, original); }
    catch (err) { notify(err.message, { kind: "error", title: "The file wasn't made" }); }
    finally { main.disabled = more.disabled = false; }
  }
  const reason = document.createElement("p");
  reason.className = "split-note hidden";
  for (const [title, about, original] of [
    ["Edited transcript", "With your corrections", false],
    ["Original transcript", "As the model wrote it", true],
  ]) {
    const group = document.createElement("div");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", `${title}. ${about}`);
    const head = document.createElement("p");
    head.className = "split-head";
    const small = document.createElement("small");
    small.textContent = about;
    head.append(title, small);
    group.append(head);
    if (original) group.append(reason);
    for (const [kind, name] of DOWNLOAD_KINDS) {
      const item = document.createElement("button");
      item.type = "button";
      item.className = original ? "is-original" : "";
      item.setAttribute("role", "menuitem");
      item.tabIndex = -1;
      item.textContent = name;
      item.addEventListener("click", () => { pick(kind, original); more.focus(); });
      group.append(item);
    }
    menu.append(group);
  }
  main.addEventListener("click", () => pick("docx", false));
  more.addEventListener("click", () => show(menu.classList.contains("hidden")));
  wrap.addEventListener("keydown", (e) => {
    if (menu.classList.contains("hidden")) {
      if (e.key === "ArrowDown") { e.preventDefault(); show(true); }
      return;
    }
    const items = choices(), at = items.indexOf(document.activeElement);
    if (e.key === "Escape") { show(false); more.focus(); }
    else if (e.key === "Tab") show(false);
    else if (e.key === "ArrowDown") items[(at + 1) % items.length].focus();
    else if (e.key === "ArrowUp") items[(at - 1 + items.length) % items.length].focus();
    else return;
    if (e.key !== "Tab") e.preventDefault();
  });
  wrap.append(main, more, menu);
  return wrap;
}
