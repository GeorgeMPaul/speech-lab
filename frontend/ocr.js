/* Speech Elf — Text extraction tab.
   Loaded after app.js, so the shared helpers ($, setStatus, readJson,
   downloadText, copyText, escapeHtml, btn, makeZip) are already defined. */

(function () {
  "use strict";

  const panel = $("panel-ocr");
  if (!panel) return;

  /* ---------------- state ---------------- */

  let caps = null;        // /api/ocr/capabilities
  let jobs = [];          // { id, file, name, baseName, status, meta, pages, doc, els }
  let nextId = 1;
  let running = false;
  let activePreset = "";
  const SETTINGS_KEY = "se-ocr-settings";

  /* ---------------- capability probe ---------------- */

  fetch(API + "/api/ocr/capabilities")
    .then(readJson)
    .then((data) => {
      caps = data;
      buildLanguageChips();
      buildPresetChips();
      buildAdvancedSelects();
      applyEngineAvailability();
      restoreSettings();
    })
    .catch((err) => {
      showWarning(
        "Couldn't reach the text extraction service: " + escapeHtml(err.message) +
        " — restart the app and try again."
      );
    });

  function showWarning(html) {
    const box = $("ocr-engine-warning");
    box.innerHTML = html;
    box.classList.remove("hidden");
  }

  /* Grey out an engine that isn't installed, and say how to install it. */
  function applyEngineAvailability() {
    const sel = $("ocr-engine");
    const eng = caps.engines || {};
    const notes = [];

    [["tesseract", "Tesseract"], ["easyocr", "EasyOCR"]].forEach(([key, label]) => {
      const opt = sel.querySelector(`option[value="${key}"]`);
      if (!opt) return;
      if (eng[key] && eng[key].ok) {
        const v = eng[key].version ? " " + eng[key].version : "";
        opt.textContent = opt.textContent.replace(/ · unavailable$/, "") ;
        opt.disabled = false;
        opt.title = label + v;
      } else {
        opt.disabled = true;
        opt.textContent = opt.textContent.replace(/ · unavailable$/, "") + " · unavailable";
        notes.push(
          `<strong>${label} is not available.</strong> ` +
          escapeHtml((eng[key] && eng[key].reason) || "Not installed.")
        );
      }
    });

    if (!caps.pdf || !caps.pdf.ok) {
      notes.push(
        "<strong>PDF support is off.</strong> PyMuPDF isn't installed — " +
        "run <code>pip install pymupdf</code>. Images still work."
      );
    }

    if (!caps.ok) {
      notes.unshift(
        "<strong>No text extraction engine is installed, so this tab can't run yet.</strong>"
      );
      $("btn-ocr").disabled = true;
    }
    if (notes.length) showWarning(notes.map((n) => `<p>${n}</p>`).join(""));

    // Default to whichever engine actually exists.
    if (!eng.tesseract?.ok && eng.easyocr?.ok) sel.value = "easyocr";
    else if (eng.tesseract?.ok && !eng.easyocr?.ok) sel.value = "tesseract";
  }

  function buildLanguageChips() {
    const box = $("ocr-languages");
    box.innerHTML = "";
    const order = ["en", "ta", "hi", "ml", "te", "kn", "fr", "de", "es", "ar"];
    const codes = order.filter((c) => caps.languages[c]);
    for (const code of codes) {
      const id = "ocr-lang-" + code;
      const label = document.createElement("label");
      label.className = "chip";
      label.innerHTML =
        `<input type="checkbox" id="${id}" value="${code}"` +
        (code === "en" ? " checked" : "") + `>` +
        `<span>${escapeHtml(caps.languages[code].name)}</span>`;
      label.querySelector("input").addEventListener("change", () => {
        // Never let the selection go empty — OCR needs at least one language.
        if (!selectedLanguages().length) {
          label.querySelector("input").checked = true;
        }
        clearPreset();
        saveSettings();
      });
      box.appendChild(label);
    }
  }

  function selectedLanguages() {
    return Array.from($("ocr-languages").querySelectorAll("input:checked"))
      .map((i) => i.value);
  }

  function buildPresetChips() {
    const box = $("ocr-presets");
    box.innerHTML = "";
    Object.entries(caps.presets || {}).forEach(([key, preset]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "preset-chip";
      b.dataset.preset = key;
      b.textContent = preset.label;
      b.title = preset.hint;
      b.addEventListener("click", () => applyPreset(key));
      box.appendChild(b);
    });
  }

  function applyPreset(key) {
    const preset = caps.presets[key];
    if (!preset) return;
    const s = preset.settings;
    activePreset = key;

    const engineOpt = $("ocr-engine").querySelector(`option[value="${s.engine}"]`);
    if (engineOpt && !engineOpt.disabled) $("ocr-engine").value = s.engine;
    $("ocr-dpi").value = String(s.dpi);
    $("ocr-psm").value = String(s.psm);
    $("ocr-oem").value = String(s.oem);
    $("ocr-grayscale").checked = !!s.grayscale;
    $("ocr-deskew").checked = !!s.deskew;
    $("ocr-denoise").checked = !!s.denoise;
    $("ocr-binarize").checked = !!s.binarize;
    $("ocr-sharpen").checked = !!s.sharpen;
    $("ocr-contrast").value = String(s.contrast);
    $("ocr-minconf").value = String(s.min_confidence);
    syncSliderLabels();

    document.querySelectorAll(".preset-chip").forEach((c) =>
      c.classList.toggle("active", c.dataset.preset === key)
    );
    $("ocr-preset-hint").textContent = preset.hint;
    saveSettings();
  }

  /* Any manual tweak means the settings no longer match a preset. */
  function clearPreset() {
    if (!activePreset) return;
    activePreset = "";
    document.querySelectorAll(".preset-chip").forEach((c) => c.classList.remove("active"));
    $("ocr-preset-hint").textContent = "Custom settings";
  }

  function buildAdvancedSelects() {
    const psm = $("ocr-psm");
    psm.innerHTML = "";
    (caps.psm_modes || []).forEach((m) => {
      const o = document.createElement("option");
      o.value = String(m.value);
      o.textContent = `${m.value} — ${m.label}`;
      psm.appendChild(o);
    });
    psm.value = "3";

    const oem = $("ocr-oem");
    oem.innerHTML = "";
    (caps.oem_modes || []).forEach((m) => {
      const o = document.createElement("option");
      o.value = String(m.value);
      o.textContent = `${m.value} — ${m.label}`;
      oem.appendChild(o);
    });
    oem.value = "3";
  }

  /* ---------------- settings <-> UI ---------------- */

  function currentSettings() {
    return {
      engine: $("ocr-engine").value,
      mode: $("ocr-mode").value,
      languages: selectedLanguages(),
      dpi: parseInt($("ocr-dpi").value, 10),
      pages: $("ocr-pages").value.trim(),
      grayscale: $("ocr-grayscale").checked,
      deskew: $("ocr-deskew").checked,
      denoise: $("ocr-denoise").checked,
      binarize: $("ocr-binarize").checked,
      sharpen: $("ocr-sharpen").checked,
      invert: $("ocr-invert").checked,
      contrast: parseFloat($("ocr-contrast").value),
      psm: parseInt($("ocr-psm").value, 10),
      oem: parseInt($("ocr-oem").value, 10),
      whitelist: $("ocr-whitelist").value.trim(),
      min_confidence: parseFloat($("ocr-minconf").value),
      include_images: $("ocr-images").checked,
      include_hocr: $("ocr-hocr").checked,
    };
  }

  function saveSettings() {
    try {
      localStorage.setItem(
        SETTINGS_KEY,
        // Not the pages, which belong to one document.
        JSON.stringify({ ...currentSettings(), pages: undefined, _preset: activePreset })
      );
    } catch {}
  }

  function restoreSettings() {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || "null"); } catch {}
    if (!saved) { applyPreset("clean-scan"); return; }

    const set = (id, val) => { const el = $(id); if (el && val != null) el.value = String(val); };
    const check = (id, val) => { const el = $(id); if (el && val != null) el.checked = !!val; };

    const engineOpt = $("ocr-engine").querySelector(`option[value="${saved.engine}"]`);
    if (engineOpt && !engineOpt.disabled) $("ocr-engine").value = saved.engine;
    set("ocr-mode", saved.mode);
    set("ocr-dpi", saved.dpi);
    set("ocr-psm", saved.psm);
    set("ocr-oem", saved.oem);
    set("ocr-whitelist", saved.whitelist);
    set("ocr-contrast", saved.contrast);
    set("ocr-minconf", saved.min_confidence);
    check("ocr-grayscale", saved.grayscale);
    check("ocr-deskew", saved.deskew);
    check("ocr-denoise", saved.denoise);
    check("ocr-binarize", saved.binarize);
    check("ocr-sharpen", saved.sharpen);
    check("ocr-invert", saved.invert);
    check("ocr-images", saved.include_images);
    check("ocr-hocr", saved.include_hocr);

    if (Array.isArray(saved.languages) && saved.languages.length) {
      $("ocr-languages").querySelectorAll("input").forEach((i) => {
        i.checked = saved.languages.includes(i.value);
      });
    }
    if (saved._preset && caps.presets[saved._preset]) {
      activePreset = saved._preset;
      document.querySelectorAll(".preset-chip").forEach((c) =>
        c.classList.toggle("active", c.dataset.preset === saved._preset)
      );
      $("ocr-preset-hint").textContent = caps.presets[saved._preset].hint;
    } else {
      $("ocr-preset-hint").textContent = "Custom settings";
    }
    syncSliderLabels();
  }

  function syncSliderLabels() {
    $("ocr-contrast-val").textContent =
      parseFloat($("ocr-contrast").value).toFixed(1) + "×";
    $("ocr-minconf-val").textContent = $("ocr-minconf").value + "%";
  }

  // Every control saves, and un-sets the preset badge when touched by hand.
  panel.querySelectorAll("select, input").forEach((el) => {
    if (el.closest("#ocr-presets")) return;
    if (el.id === "ocr-file-input") return;
    el.addEventListener("input", () => {
      syncSliderLabels();
      if (!el.closest("#ocr-languages")) clearPreset();
      saveSettings();
    });
  });

  /* ---------------- file queue ---------------- */

  const dz = $("ocr-dropzone");
  const fileInput = $("ocr-file-input");
  const jobsBox = $("ocr-jobs");

  dz.addEventListener("click", () => fileInput.click());
  dz.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); }
  });
  fileInput.addEventListener("change", () => {
    addFiles(fileInput.files);
    fileInput.value = "";
  });
  ["dragover", "dragenter"].forEach((ev) =>
    dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("dragover"); })
  );
  ["dragleave", "drop"].forEach((ev) =>
    dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("dragover"); })
  );
  dz.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));

  const OCR_RE = /\.(pdf|png|jpe?g|tiff?|bmp|gif|webp|ppm|pgm)$/i;

  function addFiles(list) {
    const files = Array.from(list || []);
    const rejected = [];
    for (const file of files) {
      if (!OCR_RE.test(file.name)) { rejected.push(file.name); continue; }
      const job = {
        id: nextId++,
        file,
        name: file.name,
        baseName: file.name.replace(/\.[^.]+$/, "") || "document",
        status: "queued",
        meta: null,
        pages: [],
        doc: null,
        text: "",
        els: {},
      };
      jobs.push(job);
      renderJobCard(job);
    }
    if (rejected.length) {
      setStatus($("ocr-status"),
        `Skipped ${rejected.length} unsupported file(s): ${rejected.join(", ")}`, true);
    }
    updateControls();
  }

  function updateControls() {
    const pending = jobs.filter((j) => j.status === "queued").length;
    const engineOk = caps && caps.ok;
    $("btn-ocr").disabled = running || !pending || !engineOk;
    $("btn-ocr").textContent = pending > 1 ? `Extract text from ${pending} files` : "Extract text";
    $("btn-ocr-clear").classList.toggle("hidden", jobs.length === 0 || running);
    $("ocr-dz-file").textContent = jobs.length
      ? `${jobs.length} document${jobs.length > 1 ? "s" : ""} ready`
      : "";
  }

  // Results are not saved in the browser, so say so before they go.
  const atRisk = () => running ? "A document is still being read."
    : jobs.some((j) => j.status === "done" && !j.taken) ? "Extracted text isn't kept when you leave." : "";
  lossChecks.push(atRisk);

  $("btn-ocr-clear").addEventListener("click", async () => {
    if (running) return;
    if (atRisk() && !await ask("Text you haven't copied or downloaded will be lost.",
      { title: "Clear all documents?", yes: "Clear all", danger: true })) return;
    if (running) return; // started while the question was open
    jobs = [];
    jobsBox.innerHTML = "";
    setStatus($("ocr-status"), "");
    updateControls();
  });

  /* ---------------- job card ---------------- */

  const VIEWS = [
    ["text", "Text"],
    ["pages", "Pages"],
    ["words", "Words"],
    ["overlay", "Overlay"],
    ["json", "JSON"],
  ];

  function renderJobCard(job) {
    const card = document.createElement("div");
    card.className = "job ocr-job";

    const head = document.createElement("div");
    head.className = "job-head";
    const left = document.createElement("div");
    left.className = "job-title";
    const name = document.createElement("span");
    name.className = "job-name";
    name.textContent = job.name;
    const status = document.createElement("span");
    status.className = "job-status";
    status.textContent = "Queued";
    left.append(name, status);

    const actions = document.createElement("div");
    actions.className = "job-actions";
    const copyBtn = btn("Copy text", "ghost");
    const txtBtn = btn(".txt", "ghost");
    const jsonBtn = btn(".json", "ghost");
    const pdfBtn = btn("Searchable PDF", "ghost");
    const delBtn = btn("Remove", "ghost");
    [copyBtn, txtBtn, jsonBtn, pdfBtn].forEach((b) => (b.disabled = true));
    actions.append(copyBtn, txtBtn, jsonBtn, pdfBtn, delBtn);
    head.append(left, actions);

    // Progress bar — one page at a time.
    const bar = document.createElement("div");
    bar.className = "ocr-progress hidden";
    const fill = document.createElement("div");
    fill.className = "ocr-progress-fill";
    bar.appendChild(fill);

    const summary = document.createElement("div");
    summary.className = "ocr-summary hidden";

    const tabs = document.createElement("div");
    tabs.className = "subtabs hidden";
    const body = document.createElement("div");
    body.className = "ocr-body hidden";
    const views = {};
    VIEWS.forEach(([key, label], i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "subtab" + (i === 0 ? " active" : "");
      b.textContent = label;
      b.addEventListener("click", () => {
        tabs.querySelectorAll(".subtab").forEach((t) => t.classList.remove("active"));
        b.classList.add("active");
        Object.values(views).forEach((v) => v.classList.add("hidden"));
        views[key].classList.remove("hidden");
        if (key === "json" && !views.json.dataset.filled) fillJson(job);
        if (key === "overlay" && !views.overlay.dataset.filled) fillOverlay(job);
        if (key === "words" && !views.words.dataset.filled) fillWords(job);
      });
      tabs.appendChild(b);
      const v = document.createElement("div");
      v.className = "ocr-view" + (i === 0 ? "" : " hidden");
      views[key] = v;
      body.appendChild(v);
    });

    card.append(head, bar, summary, tabs, body);
    jobsBox.appendChild(card);

    job.els = { card, status, bar, fill, summary, tabs, body, views,
                copyBtn, txtBtn, jsonBtn, pdfBtn };

    copyBtn.addEventListener("click", () => { copyText(copyBtn, job.text); job.taken = true; });
    txtBtn.addEventListener("click", () => {
      downloadText(`${job.baseName}-ocr.txt`, job.text);
      job.taken = true;
    });
    jsonBtn.addEventListener("click", () =>
      downloadText(`${job.baseName}-ocr.json`, JSON.stringify(fullResult(job), null, 2)));
    pdfBtn.addEventListener("click", () => downloadSearchablePdf(job, pdfBtn));
    delBtn.addEventListener("click", () => {
      if (running && job.status === "running") return;
      jobs = jobs.filter((j) => j.id !== job.id);
      card.remove();
      updateControls();
    });
  }

  function fullResult(job) {
    return {
      file: job.name,
      meta: job.meta,
      document: job.doc,
      text: job.text,
      pages: job.pages,
    };
  }

  /* ---------------- run ---------------- */

  $("btn-ocr").addEventListener("click", () => runQueue());

  async function runQueue() {
    if (running) return;
    running = true;
    updateControls();

    const pending = jobs.filter((j) => j.status === "queued");
    let done = 0;
    for (const job of pending) {
      setStatus($("ocr-status"),
        `Reading ${job.name} (${done + 1} of ${pending.length})…`);
      try {
        await runJob(job);
        job.status = "done";
      } catch (err) {
        job.status = "error";
        job.els.status.textContent = "Error: " + err.message;
        job.els.status.classList.add("err");
        job.els.bar.classList.add("hidden");
      }
      done++;
      updateControls();
    }

    running = false;
    // The next document has other pages.
    const range = $("ocr-pages").value.trim();
    $("ocr-pages").value = "";
    const errors = jobs.filter((j) => j.status === "error").length;
    setStatus($("ocr-status"), "");
    if (errors) {
      notify(`${jobs.length - errors} done, ${errors} failed. The reason is beside each document.`,
        { kind: "error", title: "Some documents weren't read" });
    } else {
      notify((range ? `Only pages ${range} were read. ` : "") +
        "Check the words marked as low confidence before you use it.",
        { kind: "success", title: done > 1 ? `${done} documents are read` : "Your document is read" });
    }
    updateControls();
  }

  async function runJob(job) {
    job.status = "running";
    job.pages = [];
    job.meta = null;
    job.doc = null;
    job.text = "";
    const { status, bar, fill, summary, tabs, body, views } = job.els;
    status.classList.remove("err");
    status.textContent = "Uploading…";
    bar.classList.remove("hidden");
    fill.style.width = "2%";
    summary.classList.add("hidden");
    Object.values(views).forEach((v) => { v.innerHTML = ""; delete v.dataset.filled; });

    const settings = job.settings = currentSettings();
    const form = new FormData();
    form.append("file", job.file);
    form.append("settings", JSON.stringify(settings));

    const res = await fetch(API + "/api/ocr", { method: "POST", body: form });
    if (!res.ok) {
      const raw = await res.text();
      let msg = raw.slice(0, 300);
      try { msg = JSON.parse(raw).detail || msg; } catch {}
      throw new Error(msg);
    }

    // NDJSON: one JSON object per line, arriving as each page completes.
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let streamError = null;

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        let evt;
        try { evt = JSON.parse(line); } catch { continue; }
        if (evt.type === "start") {
          status.textContent = "Opening document…";
        } else if (evt.type === "meta") {
          job.meta = evt;
          status.textContent =
            `${evt.total_pages} page${evt.total_pages > 1 ? "s" : ""} · ` +
            `${evt.selected_pages.length} selected · ` +
            `${evt.engine || "text layer"}`;
        } else if (evt.type === "page") {
          job.pages.push(evt.page);
          const p = evt.page.progress || { current: job.pages.length, total: 1 };
          fill.style.width = Math.round((p.current / p.total) * 100) + "%";
          status.textContent =
            `Page ${p.current} of ${p.total} · ` +
            (evt.page.source === "digital" ? "text layer" : "scan") +
            (evt.page.mean_confidence
              ? ` · ${evt.page.mean_confidence}% confidence` : "");
          appendPageToText(job, evt.page);
        } else if (evt.type === "done") {
          job.doc = evt.document;
          job.text = evt.text;
        } else if (evt.type === "error") {
          streamError = evt.message;
        }
      }
    }
    if (streamError) throw new Error(streamError);
    if (!job.doc) throw new Error("The document finished without a result.");

    // Every page failed for the same reason (a missing language pack, say).
    // Surface it on the status line instead of burying it in the Pages tab.
    if (job.doc.pages_failed && job.doc.pages_failed === job.pages.length) {
      const first = job.pages.find((p) => p.error);
      throw new Error(first ? first.error : "Every page failed.");
    }

    fill.style.width = "100%";
    setTimeout(() => bar.classList.add("hidden"), 400);
    renderSummary(job);
    fillPages(job);
    tabs.classList.remove("hidden");
    body.classList.remove("hidden");
    [job.els.copyBtn, job.els.txtBtn, job.els.jsonBtn, job.els.pdfBtn]
      .forEach((b) => (b.disabled = false));

    const d = job.doc;
    status.textContent =
      `Done · ${d.source} · ${d.pages_processed} page(s) · ${d.word_count} words` +
      (d.mean_confidence != null ? ` · ${d.mean_confidence}% mean confidence` : "") +
      ` · ${(d.duration_ms / 1000).toFixed(1)}s`;
  }

  /* Text view grows live as pages arrive. */
  function appendPageToText(job, page) {
    const view = job.els.views.text;
    if (!view.dataset.init) {
      view.dataset.init = "1";
      view.innerHTML = `<textarea class="ocr-text" spellcheck="false"
        placeholder="Extracted text appears here as each page finishes. Edit freely."></textarea>`;
      view.querySelector("textarea").addEventListener("input", (e) => {
        job.text = e.target.value;
        job.taken = false;
      });
    }
    const ta = view.querySelector("textarea");
    const header = `───── Page ${page.index} ─────\n`;
    ta.value += (ta.value ? "\n\n" : "") + header + (page.text || "(no text found)");
    ta.scrollTop = ta.scrollHeight;
    job.text = ta.value;
  }

  /* ---------------- result rendering ---------------- */

  function renderSummary(job) {
    const d = job.doc;
    const box = job.els.summary;
    const hist = d.confidence_histogram || {};
    const notes = new Map();
    for (const p of job.pages) {
      for (const n of p.notes || []) notes.set(n, [...(notes.get(n) || []), p.index]);
    }
    const total = Object.values(hist).reduce((a, b) => a + b, 0) || 1;

    const stat = (label, value, hint) =>
      `<div class="ocr-stat"><span class="ocr-stat-value">${value}</span>` +
      `<span class="ocr-stat-label">${label}</span>` +
      (hint ? `<span class="ocr-stat-hint">${hint}</span>` : "") + `</div>`;

    const sourceLabel = {
      digital: "Digital · real text layer",
      scanned: "Scanned",
      mixed: "Mixed · part text, part scanned",
    }[d.source] || d.source;

    box.innerHTML =
      [...notes].map(([n, pages]) => `<p class="notice">${job.pages.length > 1
        ? `Page ${pages.join(", ")}: ` : ""}${escapeHtml(n)}</p>`).join("") +
      `<div class="ocr-stats">` +
        stat("Document", escapeHtml(sourceLabel), "") +
        stat("Engine", escapeHtml(d.engine || "text layer"),
             `${d.digital_pages} digital · ${d.ocr_pages} scanned`) +
        stat("Pages", d.pages_processed,
             d.pages_failed ? `${d.pages_failed} failed` : "") +
        stat("Words", d.word_count, `${d.line_count} lines · ${d.block_count} blocks`) +
        stat("Characters", d.character_count, "") +
        stat("Mean confidence",
             d.mean_confidence != null ? d.mean_confidence + "%" : "—",
             d.low_confidence_ratio != null
               ? `${Math.round(d.low_confidence_ratio * 100)}% below 70%` : "") +
        stat("Languages", d.languages.map((l) =>
             escapeHtml(caps.languages[l]?.name || l)).join(", "), "") +
        stat("Time", (d.duration_ms / 1000).toFixed(1) + "s", "") +
      `</div>` +
      `<div class="conf-bar" title="Distribution of per-word confidence">` +
        Object.entries(hist).map(([range, n]) =>
          n ? `<span class="conf-seg conf-${range.split("-")[0]}"
                 style="width:${(n / total) * 100}%"
                 title="${range}%: ${n} words"></span>` : ""
        ).join("") +
      `</div>` +
      `<p class="conf-legend"><span class="key conf-0"></span>0–49
        <span class="key conf-50"></span>50–69
        <span class="key conf-70"></span>70–84
        <span class="key conf-85"></span>85–94
        <span class="key conf-95"></span>95–100</p>`;
    box.classList.remove("hidden");
  }

  function fillPages(job) {
    const view = job.els.views.pages;
    view.innerHTML = job.pages.map((p) => {
      if (p.error) {
        return `<div class="ocr-page err"><h4>Page ${p.index}</h4>
                <p class="status error">${escapeHtml(p.error)}</p></div>`;
      }
      const pre = p.preprocessing || {};
      const rows = [
        ["Source", p.source === "digital" ? "Embedded text layer" : "Scanned page"],
        ["Engine", p.engine_detail || p.engine || "—"],
        ["Size", `${Math.round(p.width)} × ${Math.round(p.height)} ${p.coordinate_units}`],
        ["Resolution", p.dpi + " DPI"],
        ["Rotation", (p.rotation || 0) + "°"],
        ["Skew corrected", (pre.skew_angle || 0).toFixed(2) + "°"],
        ["Cleanup", (pre.steps || []).join(", ") || "none"],
        ["Blocks / lines / words",
         `${p.counts.blocks} / ${p.counts.lines} / ${p.counts.words}`],
        ["Characters", p.counts.characters],
        ["Mean confidence", p.mean_confidence != null ? p.mean_confidence + "%" : "—"],
        ["Lowest word confidence",
         p.min_confidence_seen != null ? p.min_confidence_seen + "%" : "—"],
        ["Dropped below cutoff", p.dropped_low_confidence || 0],
        ["Time", ((p.duration_ms || 0) / 1000).toFixed(2) + "s"],
      ];
      if (p.orientation) {
        rows.push(["Detected orientation",
          `${p.orientation.rotate}° (${p.orientation.orientation_confidence})`]);
        rows.push(["Detected script",
          `${p.orientation.script} (${p.orientation.script_confidence})`]);
      }
      if (p.images_embedded != null) rows.push(["Embedded images", p.images_embedded]);

      const flagged = (p.low_confidence_words || []).length
        ? `<details class="flagged"><summary>${p.low_confidence_words.length}
             word(s) below 70% confidence</summary><div class="flag-list">` +
          p.low_confidence_words.map((w) =>
            `<span class="flag-word" title="${w.confidence}%">
               ${escapeHtml(w.text)} <em>${w.confidence}%</em></span>`).join("") +
          `</div></details>`
        : "";

      return `<div class="ocr-page">
        <h4>Page ${p.index}
          <span class="badge badge-${p.source}">${p.source === "digital" ? "text layer" : "scan"}</span>
        </h4>
        <table class="kv">${rows.map(([k, v]) =>
          `<tr><th>${escapeHtml(k)}</th><td>${escapeHtml(String(v))}</td></tr>`).join("")}
        </table>
        ${flagged}
        <pre class="ocr-page-text">${escapeHtml(p.text || "(no text found)")}</pre>
      </div>`;
    }).join("");
  }

  function fillWords(job) {
    const view = job.els.views.words;
    const rows = [];
    for (const p of job.pages) {
      for (const b of p.blocks || []) {
        for (const l of b.lines || []) {
          for (const w of l.words || []) {
            rows.push({ page: p.index, block: b.id, line: l.id, ...w });
          }
        }
      }
    }
    const units = (job.pages.find((p) => p.coordinate_units) || {}).coordinate_units
      || "pixels";
    if (!rows.length) { view.innerHTML = `<p class="status">No words detected.</p>`; }
    else {
      view.innerHTML =
        `<p class="meta">${rows.length} words · x, y, width, height in
          ${escapeHtml(units)} of the processed page</p>
        <div class="table-scroll"><table class="word-table">
        <thead><tr><th>Page</th><th>Block</th><th>Line</th><th>Word</th>
          <th>x</th><th>y</th><th>w</th><th>h</th><th>Conf.</th></tr></thead>
        <tbody>` +
        rows.map((r) =>
          `<tr class="${r.confidence < 70 ? "low" : ""}">
             <td>${r.page}</td><td>${escapeHtml(r.block)}</td>
             <td>${escapeHtml(r.line)}</td>
             <td class="w-text">${escapeHtml(r.text)}</td>
             <td>${Math.round(r.bbox[0])}</td><td>${Math.round(r.bbox[1])}</td>
             <td>${Math.round(r.bbox[2])}</td><td>${Math.round(r.bbox[3])}</td>
             <td>${r.confidence}%</td>
           </tr>`).join("") +
        `</tbody></table></div>`;
    }
    view.dataset.filled = "1";
  }

  /* Draw every word box over the page image the engine actually saw, colour-
     coded by confidence. This is the fastest way to spot a misread region. */
  function fillOverlay(job) {
    const view = job.els.views.overlay;
    const withPreview = job.pages.filter((p) => p.preview);
    if (!withPreview.length) {
      view.innerHTML =
        `<p class="status">No page previews. Digital pages have no rendered image;
          for scanned pages, tick “Page previews” under Advanced and run again.</p>`;
      view.dataset.filled = "1";
      return;
    }
    view.innerHTML =
      `<p class="meta">Boxes are coloured by confidence — hover for the word.
        Red boxes are the ones worth checking.</p>` +
      withPreview.map((p) => {
        const boxes = [];
        for (const b of p.blocks || []) {
          for (const l of b.lines || []) {
            for (const w of l.words || []) {
              const [x, y, bw, bh] = w.bbox;
              const cls = w.confidence < 50 ? "c0"
                : w.confidence < 70 ? "c50"
                : w.confidence < 85 ? "c70"
                : w.confidence < 95 ? "c85" : "c95";
              boxes.push(
                `<div class="obox ${cls}" style="left:${(x / p.width) * 100}%;
                   top:${(y / p.height) * 100}%;width:${(bw / p.width) * 100}%;
                   height:${(bh / p.height) * 100}%"
                   title="${escapeHtml(w.text)} — ${w.confidence}%"></div>`
              );
            }
          }
        }
        return `<div class="overlay-page">
            <h4>Page ${p.index} <span class="meta">${boxes.length} boxes</span></h4>
            <div class="overlay-wrap">
              <img src="${p.preview}" alt="Page ${p.index}">
              ${boxes.join("")}
            </div>
          </div>`;
      }).join("");
    view.dataset.filled = "1";
  }

  function fillJson(job) {
    const view = job.els.views.json;
    // Previews are huge base64 blobs — strip them from the on-screen copy but
    // keep them in the downloaded file.
    const shown = JSON.parse(JSON.stringify(fullResult(job)));
    shown.pages.forEach((p) => {
      if (p.preview) p.preview = "<base64 page image omitted from this view>";
    });
    view.innerHTML =
      `<p class="meta">The complete result. The .json download includes the
        page images too.</p>
       <pre class="json-block">${escapeHtml(JSON.stringify(shown, null, 2))}</pre>`;
    view.dataset.filled = "1";
  }

  /* ---------------- searchable PDF ---------------- */

  async function downloadSearchablePdf(job, button) {
    const old = button.textContent;
    button.disabled = true;
    button.textContent = "Building…";
    try {
      const form = new FormData();
      form.append("file", job.file);
      form.append("settings", JSON.stringify(job.settings));
      const res = await fetch(API + "/api/ocr/pdf", { method: "POST", body: form });
      if (!res.ok) {
        const raw = await res.text();
        let msg = raw.slice(0, 300);
        try { msg = JSON.parse(raw).detail || msg; } catch {}
        throw new Error(msg);
      }
      const blob = await res.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${job.baseName}-searchable.pdf`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (err) {
      setStatus($("ocr-status"), "Searchable PDF failed: " + err.message, true);
    } finally {
      button.disabled = false;
      button.textContent = old;
    }
  }
})();
