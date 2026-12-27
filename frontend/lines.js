/* Speech Elf — the transcript as lines that can be corrected one by one, and undo.

   job.text and job.tanglish are always the transcript itself. A line is a stretch
   of them: job.lineStarts says where each of job.segments begins in the text. So
   the lines and the full text can both be edited, and never differ. */

const Lines = (() => {
  "use strict";
  const FIELDS = ["text", "tanglish"];
  const PAST_MAX = 200;
  const LABEL = /^([A-Za-z][A-Za-z0-9]{0,11}): /; // a line can start with its speaker: "S1: "

  /* ---- where each line starts, kept right while the text is edited ---- */

  function freshStarts(job, field) {
    let at = 0;
    return job.segments.map((s) => {
      const here = at;
      const part = s[field] || "";
      // The server leaves lines without Tanglish out of the Tanglish text.
      if (part || field === "text") at += part.length + 1;
      return here;
    });
  }

  const joined = (job, field) => job.segments.map((s) => s[field] || "")
    .filter((part) => part || field === "text").join(" ");

  function shift(starts, before, after) {
    if (before === after) return starts;
    const most = Math.min(before.length, after.length);
    let head = 0, tail = 0;
    while (head < most && before[head] === after[head]) head++;
    while (tail < most - head &&
           before[before.length - 1 - tail] === after[after.length - 1 - tail]) tail++;
    const oldMid = before.length - tail - head;
    const newMid = after.length - tail - head;
    return starts.map((at) =>
      at <= head ? at
      : at >= head + oldMid ? at + newMid - oldMid
      : head + Math.round((at - head) * newMid / oldMid));
  }

  function startsOf(job, field) {
    job.lineStarts = job.lineStarts || {};
    if (!job.lineStarts[field]) {
      // Also for transcripts corrected before this existed: a good estimate.
      job.lineStarts[field] = shift(freshStarts(job, field), joined(job, field), job[field] || "");
    }
    return job.lineStarts[field];
  }

  /* What the model first gave, for transcripts saved before it was kept apart.
     Only where no line can have been split or joined since: null if unsure. */
  function firstText(record) {
    if (record.lineStarts || !(record.segments || []).length) return null;
    return Object.fromEntries(FIELDS.map((field) => [field, joined(record, field)]));
  }

  const has = (job) => job.status === "done" && job.segments.length > 0;

  /* ---- one line ---- */

  function bounds(job, field, i) {
    const starts = startsOf(job, field), size = (job[field] || "").length;
    const from = Math.min(starts[i], size);
    return [from, Math.max(from, Math.min(starts[i + 1] ?? size, size))];
  }

  // Without the space or line break that parts it from the next line.
  const get = (job, field, i) => (job[field] || "").slice(...bounds(job, field, i)).replace(/\s$/, "");

  function set(job, field, i, value) {
    const all = job[field] || "";
    const [from, to] = bounds(job, field, i);
    let before = all.slice(0, from);
    const after = all.slice(to);
    let part = value;
    if (value) {
      if (before && !/\s$/.test(before)) before += " ";
      if (after) part += (all.slice(from, to).match(/\s$/) || [LABEL.test(after) ? "\n" : " "])[0];
    }
    const now = before + part + after;
    job.lineStarts[field] = startsOf(job, field).map((at, n) =>
      n < i ? at : n === i ? before.length : Math.min(at, all.length) + now.length - all.length);
    job[field] = now;
  }

  /* ---- who speaks ---- */

  const labelOf = (job, i) => (get(job, "text", i).match(LABEL) || [])[1];

  /* The labels in use, in the order they first appear. */
  const labels = (job) => [...new Set(job.segments.map((s, i) => s.cut ? null : labelOf(job, i)).filter(Boolean))];

  function relabel(job, from, to) {
    remember(job);
    job.segments.forEach((_, i) => {
      if (labelOf(job, i) !== from) return;
      for (const field of FIELDS) {
        const line = get(job, field, i);
        if (line.startsWith(from + ": ")) set(job, field, i, to + line.slice(from.length));
      }
    });
  }

  /* A name for each speaker, to change on all their lines at once. */
  function renderPeople(job, box, changed) {
    const found = has(job) ? labels(job) : [];
    box.hidden = !found.length;
    if (box.contains(document.activeElement) && box.dataset.of === found.join()) return;
    box.dataset.of = found.join();
    box.replaceChildren(...found.map((name) => {
      const label = document.createElement("label");
      label.textContent = "Speaker ";
      const input = document.createElement("input");
      input.type = "text";
      input.value = name;
      input.maxLength = 12;
      input.pattern = "[A-Za-z][A-Za-z0-9]{0,11}";
      input.title = "One word in English letters, such as Patient";
      input.addEventListener("change", () => {
        const to = input.value.trim();
        if (to === name) return;
        if (!LABEL.test(to + ": ")) { input.value = name; input.reportValidity(); return; }
        relabel(job, name, to);
        input.blur();
        changed();
      });
      label.append(input);
      return label;
    }));
  }

  /* The line a place in the text belongs to. */
  function at(job, field, place) {
    const i = startsOf(job, field).findLastIndex((from, n) => from <= place && !job.segments[n].cut);
    return i < 0 ? Math.max(0, job.segments.findIndex((s) => !s.cut)) : i;
  }

  /* Two lines from one, at this place in its text. `now` is where the player is:
     if that is inside the line, the sound is divided there too. */
  function split(job, i, place, now) {
    const whole = get(job, "text", i);
    const left = whole.slice(0, place).trimEnd(), right = whole.slice(place).trimStart();
    if (!left || !right) return false;
    const s = job.segments[i];
    const time = now > s.start + 0.1 && now < s.end - 0.1 ? now
      : s.start + (s.end - s.start) * (left.length / whole.length);
    const middle = Math.round(time * 100) / 100;

    const roman = get(job, "tanglish", i).split(/\s+/).filter(Boolean);
    const share = left.split(/\s+/).length / whole.trim().split(/\s+/).length;
    const cutAt = Math.round(roman.length * share);
    const halves = { text: [left, right], tanglish: [roman.slice(0, cutAt).join(" "), roman.slice(cutAt).join(" ")] };

    job.segments.splice(i, 1, { ...s, end: middle }, { ...s, start: middle });
    for (const field of FIELDS) {
      const [, to] = bounds(job, field, i);
      job.lineStarts[field].splice(i + 1, 0, to);
      set(job, field, i, halves[field][0]);
      set(job, field, i + 1, halves[field][1]);
    }
    // As pressing Enter in the full text would: a new line there.
    const next = job.lineStarts.text[i + 1];
    job.text = job.text.slice(0, next - 1) + "\n" + job.text.slice(next);
    return true;
  }

  /* Joins a line to the one before. Returns where the two meet, or -1. */
  function merge(job, i) {
    const before = i - 1;
    if (before < 0 || job.segments[before].cut) return -1;
    let meet = 0;
    for (const field of FIELDS) {
      const a = get(job, field, before), all = job[field] || "";
      const b = get(job, field, i).replace(LABEL, ""); // the joined line has the first one's speaker
      const both = [a, b].filter(Boolean).join(" ");
      if (field === "text") meet = a.length;
      // What parted the second line from the next one stays.
      const [from] = bounds(job, field, before), [, to] = bounds(job, field, i);
      const gap = both ? (all.slice(from, to).match(/\s$/) || [""])[0] : "";
      job[field] = all.slice(0, from) + both + gap + all.slice(to);
      job.lineStarts[field] = startsOf(job, field)
        .map((at, n) => (n > i ? Math.min(at, all.length) + job[field].length - all.length : at));
      job.lineStarts[field].splice(i, 1);
    }
    job.segments.splice(before, 2,
      { ...job.segments[before], doubt: [...doubtIn(job, before), ...doubtIn(job, i)],
        end: Math.max(job.segments[before].end, job.segments[i].end) });
    return meet;
  }

  /* After the recording is cut: lines leave the transcript when most of what they
     were heard from has been removed. Their words, corrections included, come back with the clip. */
  function followCuts(job) {
    if (!has(job)) return;
    job.segments.forEach((s, i) => {
      const out = Cuts.within(Cuts.kept(job), s) < Cuts.within(job.heard || Cuts.WHOLE, s) / 2;
      if (out && !s.cut) {
        s.cut = {};
        for (const field of FIELDS) { s.cut[field] = get(job, field, i); set(job, field, i, ""); }
      } else if (!out && s.cut) {
        for (const field of FIELDS) set(job, field, i, s.cut[field]);
        delete s.cut;
      }
    });
  }

  /* ---- undo ---- */

  const KEEP = ["pieces", "heard", "segments", "lineStarts", "text", "tanglish", "language", "duration", "elapsed", "original"];
  const snapshot = (job) => structuredClone(Object.fromEntries(KEEP.map((k) => [k, job[k] ?? null])));
  const restore = (job, was) => { Object.assign(job, structuredClone(was)); job.segments = job.segments || []; };

  /* Call before a change. Typing in one place counts as one step until a pause. */
  function remember(job, typing = "") {
    const now = Date.now();
    const same = typing && job.typing && job.typing.what === typing && now - job.typing.when < 1500;
    job.typing = typing ? { what: typing, when: now } : null;
    if (same) return;
    job.past = [...(job.past || []), snapshot(job)].slice(-PAST_MAX);
    job.future = [];
  }

  function step(job, from, to) {
    if (!job[from] || !job[from].length) return false;
    job[to] = [...(job[to] || []), snapshot(job)];
    restore(job, job[from].pop());
    job.typing = null;
    return true;
  }
  const undo = (job) => step(job, "past", "future");
  const redo = (job) => step(job, "future", "past");

  /* The full text was typed in. */
  function typed(job, field, value) {
    remember(job, "all-" + field);
    if (has(job)) job.lineStarts = { ...job.lineStarts, [field]: shift(startsOf(job, field), job[field] || "", value) };
    job[field] = value;
  }

  /* ---- the words the model was unsure of ---- */

  const doubtIn = (job, i) => job.segments[i].doubt || [];

  /* The line in pieces, as [text, whether it is in doubt]. A word stops being in
     doubt when it is corrected, since it is then no longer the word the model wrote. */
  function inDoubt(line, doubt) {
    const left = [...doubt];
    return line.split(/(\s+)/).map((word) => {
      const n = left.indexOf(word);
      if (n >= 0) left.splice(n, 1);
      return [word, n >= 0];
    });
  }

  /* A text box can't shade words, so the same words lie under it. */
  function shade(under, line, doubt) {
    under.replaceChildren(...inDoubt(line, doubt).map(([word, unsure]) => {
      if (!unsure) return word;
      const mark = document.createElement("mark");
      mark.textContent = word;
      return mark;
    }));
  }

  const doubts = (job) => !has(job) ? 0 : job.segments.reduce((sum, s, i) =>
    sum + (s.cut ? 0 : inDoubt(get(job, "text", i), doubtIn(job, i)).filter(([, unsure]) => unsure).length), 0);

  /* ---- the lines on the page ---- */

  function fit(boxes) { // for browsers where a text box can't grow by itself
    if (CSS.supports("field-sizing", "content")) return;
    for (const b of boxes) b.style.height = "auto";
    const heights = boxes.map((b) => b.scrollHeight);
    boxes.forEach((b, n) => { if (heights[n]) b.style.height = heights[n] + 2 + "px"; });
  }

  /* hooks: { play(i), choose(i), changed(), now() } */
  function render(job, box, hooks) {
    const rows = job.segments.map((s, i) => {
      const row = document.createElement("div");
      row.className = "segment";
      row.hidden = !!s.cut;
      const time = document.createElement("button");
      time.type = "button";
      time.className = "seg-time";
      time.textContent = `${fmtTime(s.start)}–${fmtTime(s.end)}`;
      time.title = "Play this line";
      time.addEventListener("click", () => hooks.play(i));
      const words = document.createElement("div");
      words.className = "seg-words";
      for (const field of FIELDS) {
        const value = get(job, field, i);
        if (field === "tanglish" && !value) continue;
        const edit = document.createElement("textarea");
        edit.rows = 1;
        edit.spellcheck = false;
        edit.className = field === "text" ? "seg-text" : "seg-rom";
        edit.setAttribute("aria-label", `${field === "text" ? "Line" : "Tanglish of line"} ${i + 1}`);
        edit.value = value;
        const under = field === "text" && doubtIn(job, i).length ? document.createElement("div") : null;
        if (under) {
          under.className = "seg-doubt";
          under.setAttribute("aria-hidden", "true");
          shade(under, value, doubtIn(job, i));
        }
        edit.addEventListener("focus", () => hooks.choose(i));
        edit.addEventListener("input", () => {
          remember(job, field + i);
          set(job, field, i, edit.value.replace(/\s*\n\s*/g, " "));
          if (under) shade(under, edit.value, doubtIn(job, i));
          fit([edit]);
          hooks.changed();
        });
        edit.addEventListener("keydown", (e) => keys(e, edit, field, i));
        if (under) {
          const both = document.createElement("div");
          both.className = "seg-shaded";
          both.append(under, edit);
          words.append(both);
        } else words.append(edit);
      }
      row.append(time, words);
      return row;
    });

    function focusLine(i, place) {
      const edit = box.children[i] && box.children[i].querySelector(".seg-text");
      if (!edit) return;
      edit.focus();
      edit.setSelectionRange(place, place);
    }
    function redraw(i, place) {
      hooks.changed();
      render(job, box, hooks);
      focusLine(i, place);
    }
    function keys(e, edit, field, i) {
      if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey) return;
      const alone = edit.selectionStart === edit.selectionEnd;
      const first = alone && edit.selectionStart === 0;
      const last = alone && edit.selectionStart === edit.value.length;
      if (e.key === "Enter") {
        e.preventDefault();
        if (field !== "text" || !edit.value.slice(0, edit.selectionStart).trim() ||
            !edit.value.slice(edit.selectionStart).trim()) return;
        remember(job);
        split(job, i, edit.selectionStart, hooks.now());
        redraw(i + 1, 0);
      } else if (e.key === "Backspace" && first && field === "text" && i > 0 && !job.segments[i - 1].cut) {
        e.preventDefault();
        remember(job);
        redraw(i - 1, merge(job, i));
      } else if ((e.key === "ArrowUp" && first) || (e.key === "ArrowDown" && last)) {
        const step = e.key === "ArrowUp" ? -1 : 1;
        let n = i + step;
        while (job.segments[n] && job.segments[n].cut) n += step;
        if (!job.segments[n]) return;
        e.preventDefault();
        focusLine(n, step < 0 ? get(job, "text", n).length : 0);
      }
    }

    box.replaceChildren(...rows);
    fit([...box.querySelectorAll("textarea")]);
  }

  return { has, doubts, firstText, at, startsOf, followCuts, snapshot, restore, remember, undo, redo, typed, render, renderPeople, fit };
})();
