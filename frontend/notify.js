/* Speech Elf — notifications and questions, for the pages behind the sign-in.

   notify(text, { kind, title, keep })   a card in the corner. kind: "info", "success",
                                         "warn" or "error". Warnings and errors stay until
                                         they are closed; the rest go after a few seconds.
   ask(text, { title, yes, no, danger }) a question; resolves to true for yes. */

const NOTIFY_ICONS = {
  info: "M12 11v6M12 7.2v.1",
  success: "M7.5 12.5l3 3 6-6.5",
  warn: "M12 7v6M12 16.8v.1",
  error: "M8.5 8.5l7 7M15.5 8.5l-7 7",
};

function notifyIcon(kind) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "note-icon");
  const ring = document.createElementNS(NS, "circle");
  for (const [k, v] of [["cx", 12], ["cy", 12], ["r", 10]]) ring.setAttribute(k, v);
  const mark = document.createElementNS(NS, "path");
  mark.setAttribute("d", NOTIFY_ICONS[kind]);
  svg.append(ring, mark);
  return svg;
}

/* The card itself, also used for a notice that sits in the page. */
function noteCard(text, { kind = "info", title = "", close = "Close", onClose } = {}) {
  const card = document.createElement("div");
  card.className = `note note-${kind}`;
  const words = document.createElement("div");
  words.className = "note-words";
  if (title) {
    const b = document.createElement("strong");
    b.textContent = title;
    words.append(b);
  }
  const p = document.createElement("p");
  p.textContent = text;
  words.append(p);
  const x = document.createElement("button");
  x.type = "button";
  x.className = "note-close";
  x.textContent = close;
  x.addEventListener("click", () => { card.remove(); if (onClose) onClose(); });
  card.append(notifyIcon(kind), words, x);
  return card;
}

// Two live regions, there from the start, so that screen readers announce what is
// added: errors at once, the rest when the reader is free.
const noteStack = document.createElement("div");
noteStack.className = "note-stack";
const noteCalm = document.createElement("div");
noteCalm.setAttribute("role", "status");
const noteUrgent = document.createElement("div");
noteUrgent.setAttribute("role", "alert");
noteStack.append(noteCalm, noteUrgent);
document.body.append(noteStack);

function notify(text, { kind = "info", title = "", keep = kind === "warn" || kind === "error" } = {}) {
  const box = kind === "error" ? noteUrgent : noteCalm;
  // The same message again replaces the first one.
  for (const old of [...box.children]) if (old.dataset.text === title + text) old.remove();
  const card = noteCard(text, { kind, title });
  card.dataset.text = title + text;
  box.append(card);
  while (box.children.length > 3) box.firstElementChild.remove();
  if (keep) return;
  // Wait while someone is reading it, or while the page is out of sight.
  let left = 7;
  const timer = setInterval(() => {
    if (!card.isConnected) { clearInterval(timer); return; }
    if (document.hidden || card.matches(":hover, :focus-within")) return;
    if (--left <= 0) { clearInterval(timer); card.remove(); }
  }, 1000);
}

function ask(text, { title, yes = "Yes", no = "Cancel", danger = false }) {
  const box = document.createElement("dialog");
  box.className = "ask";
  box.setAttribute("aria-labelledby", "ask-title");
  box.setAttribute("aria-describedby", "ask-text");
  const h = document.createElement("h2");
  h.id = "ask-title";
  h.textContent = title;
  const p = document.createElement("p");
  p.id = "ask-text";
  p.textContent = text;
  const row = document.createElement("div");
  row.className = "ask-row";
  const button = (label, cls, value) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = cls;
    b.textContent = label;
    b.addEventListener("click", () => box.close(value));
    return b;
  };
  const noBtn = button(no, "btn", "no");
  const yesBtn = button(yes, danger ? "btn danger" : "btn primary", "yes");
  (danger ? noBtn : yesBtn).autofocus = true;
  row.append(noBtn, yesBtn);
  box.append(h, p, row);
  document.body.append(box);
  return new Promise((done) => {
    box.addEventListener("close", () => { box.remove(); done(box.returnValue === "yes"); });
    box.showModal();
  });
}
