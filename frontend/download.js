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

/* onPick(kind) may return a promise; a failure is shown. */
function downloadButton(label, onPick) {
  const wrap = document.createElement("span");
  wrap.className = "split-btn";
  const main = btn(label, "");
  main.type = "button";
  main.title = "Download as a Word document";
  const more = btn("", "");
  more.type = "button";
  more.className = "btn split-more";
  more.setAttribute("aria-label", "Choose the kind of file");
  more.setAttribute("aria-haspopup", "menu");
  more.setAttribute("aria-expanded", "false");
  const menu = document.createElement("div");
  menu.className = "split-menu hidden";
  menu.setAttribute("role", "menu");

  const outside = (e) => { if (!wrap.contains(e.target)) show(false); };
  function show(open) {
    menu.classList.toggle("hidden", !open);
    more.setAttribute("aria-expanded", String(open));
    document[open ? "addEventListener" : "removeEventListener"]("pointerdown", outside);
    if (open) menu.firstElementChild.focus();
  }
  async function pick(kind) {
    show(false);
    main.disabled = more.disabled = true;
    try { await onPick(kind); }
    catch (err) { notify(err.message, { kind: "error", title: "The file wasn't made" }); }
    finally { main.disabled = more.disabled = false; }
  }
  for (const [kind, name] of DOWNLOAD_KINDS) {
    const item = document.createElement("button");
    item.type = "button";
    item.setAttribute("role", "menuitem");
    item.tabIndex = -1;
    item.textContent = name;
    item.addEventListener("click", () => { pick(kind); more.focus(); });
    menu.append(item);
  }
  main.addEventListener("click", () => pick("docx"));
  more.addEventListener("click", () => show(menu.classList.contains("hidden")));
  wrap.addEventListener("keydown", (e) => {
    if (menu.classList.contains("hidden")) {
      if (e.key === "ArrowDown") { e.preventDefault(); show(true); }
      return;
    }
    const items = [...menu.children], at = items.indexOf(document.activeElement);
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
