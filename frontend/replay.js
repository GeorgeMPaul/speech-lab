/* Speech Elf — choosing what to transcribe of a recording, and playing it again
   while correcting the text. Everything here happens in the browser. The recording
   is never cut: the server is told which parts to read. However it is trimmed and
   split, it stays one recording with one transcript, and what was left out is
   skipped when it is played. Times are those of the whole recording. */

const Replay = (() => {
  "use strict";
  const SKIP = 3;         // seconds for back and forward
  const PAD = 0.15;       // played around a line, so its edges aren't clipped
  const MIN_PART = 0.5;   // shortest part that can be chosen, in seconds
  const WAVE_MAX_MB = 60; // drawing the sound needs all of it in memory
  const WAVE_MAX_S = 30 * 60;
  const WAVE_BARS = 500;

  const clamp = (n, lo, hi) => Math.min(Math.max(n, lo), hi);

  function make(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text) el.textContent = text;
    return el;
  }

  function button(label, title, onClick) {
    const b = btn(label, "ghost");
    b.type = "button";
    b.title = title;
    // Keep the cursor in the transcript.
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", onClick);
    return b;
  }

  /* "83", "1:23.4" or "1:02:03" → seconds, or null */
  function parseTime(typed) {
    const text = typed.trim();
    if (!/^(\d+:){0,2}\d+(\.\d*)?$/.test(text)) return null;
    return text.split(":").reduce((total, n) => total * 60 + Number(n), 0);
  }

  /* ---- what is kept ---- */

  // job.pieces: [{ start, end, keep }], each starting where the last one ended.
  // An end of null is the end of the recording. No pieces: all of it.
  const piecesOf = (job) => job.pieces || [{ start: 0, end: null, keep: true }];
  const endOf = (p) => p.end ?? Infinity;
  const span = (p) => `${fmtTime(p.start)} to ${p.end == null ? "the end" : fmtTime(p.end)}`;

  /* The parts to transcribe; neighbours that are both kept count as one. */
  function kept(job) {
    const parts = [];
    for (const { start, end, keep } of piecesOf(job)) {
      const last = parts[parts.length - 1];
      if (!keep) continue;
      if (last && last.end === start) last.end = end;
      else parts.push({ start, end });
    }
    return parts;
  }

  /* Seconds kept before this time of the recording, and the way back. */
  const keptBefore = (job, time) => kept(job).reduce(
    (sum, p) => sum + clamp(time - p.start, 0, endOf(p) - p.start), 0);
  function timeAt(job, seconds) {
    const parts = kept(job);
    for (const p of parts) {
      if (seconds < endOf(p) - p.start) return p.start + Math.max(0, seconds);
      seconds -= endOf(p) - p.start;
    }
    return endOf(parts[parts.length - 1]);
  }

  const trimNote = (job) => (job.pieces ? ` · kept ${kept(job).map(span).join(", ")}` : "");

  /* ---- where each line starts in the text, kept right while it is edited ---- */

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

  /* Call before job[field] takes the new text. */
  function edited(job, field, text) {
    if (job.status !== "done" || !job.segments.length) return;
    job.lineStarts = { ...job.lineStarts, [field]: shift(startsOf(job, field), job[field] || "", text) };
  }

  /* ---- the player ---- */

  function build(job, media) {
    const box = make("div", "job-player");
    const bar = make("div", "replay-bar");
    const trimBox = make("details", "trim");
    let part = null;   // { start, end, skip } being played; stops or repeats at its end
    let line = 0;      // the line being corrected
    let field = "text"; // the text box used last
    let connected = false;

    const length = () => (Number.isFinite(media.duration) ? media.duration : null);
    const play = () => media.play().catch(() => {});

    // skip: jump over what is left out
    function playPart(start, end, skip = false) {
      part = { start: Math.max(0, start), end, skip };
      media.currentTime = part.start;
      play();
    }

    function skip(seconds) {
      const now = media.currentTime;
      const to = skipping() ? timeAt(job, keptBefore(job, now) + seconds) : now + seconds;
      media.currentTime = clamp(to, 0, length() ?? now);
    }

    const toggle = () => { if (media.paused) play(); else media.pause(); };

    /* -- lines -- */

    const hasLines = () => job.status === "done" && job.segments.length > 0;
    const boxOf = () => (field === "text" ? job.els.ta : job.els.romTa);

    function setLine(i) {
      line = clamp(i, 0, job.segments.length - 1);
      const s = job.segments[line];
      where.textContent = `Line ${line + 1} of ${job.segments.length} · ` +
        `${fmtTime(s.start)}–${fmtTime(s.end)}`;
      [...job.els.segBox.children].forEach((row, n) => row.classList.toggle("current", n === line));
    }

    function lineFromCursor() {
      if (!hasLines()) return;
      const at = boxOf().selectionStart;
      setLine(startsOf(job, field).findLastIndex((start) => start <= at));
    }

    function playLine(i) {
      if (!hasLines()) return;
      if (i === undefined) lineFromCursor();
      else if (i !== line) {
        setLine(i);
        const text = boxOf();
        const at = startsOf(job, field)[line];
        text.setSelectionRange(at, at);
        if (document.activeElement === text) { text.blur(); text.focus(); } // scrolls to it
      }
      const s = job.segments[line];
      playPart(s.start - PAD, s.end + PAD, true);
    }

    /* -- stopping or repeating at the end of a part, and jumping over what is left out -- */

    // While trimming, everything can be heard. Afterwards only what was kept.
    const skipping = () => !!job.pieces && (part ? part.skip : job.status === "done");

    function atEnd() {
      if (part && repeat.checked) { playPart(part.start, part.end, part.skip); return; }
      media.pause();
      part = null;
    }
    function watch() {
      if (media.paused) return;
      const now = media.currentTime;
      const next = skipping() && !media.seeking
        ? kept(job).find((p) => now < endOf(p)) || { start: Infinity } : null;
      if (next && now < next.start - 0.03) {
        if (next.start >= (part ? part.end : Infinity)) atEnd();
        else media.currentTime = next.start;
      } else if (part && !media.seeking) {
        // Moved elsewhere by hand: carry on from there.
        if (now < part.start - 0.5 || now > part.end + 1) part = null;
        else if (now >= part.end) atEnd();
      }
      requestAnimationFrame(watch);
    }
    media.addEventListener("play", () => {
      for (const other of document.querySelectorAll("audio, video")) {
        if (other !== media) other.pause();
      }
      playBtn.textContent = "Pause";
      // At the end of what is kept: start over, as at the end of a recording.
      if (skipping() && media.currentTime >= endOf(kept(job).at(-1)) - 0.05) {
        media.currentTime = kept(job)[0].start;
      }
      requestAnimationFrame(watch);
    });
    media.addEventListener("pause", () => { playBtn.textContent = "Play"; });
    media.addEventListener("ended", () => { if (part) atEnd(); });

    /* -- controls -- */

    const playBtn = button("Play", "Play or pause (Alt+K)", toggle);
    playBtn.classList.add("replay-play");
    const backBtn = button(`−${SKIP} s`, `Back ${SKIP} seconds (Alt+J)`, () => skip(-SKIP));
    const forwardBtn = button(`+${SKIP} s`, `Forward ${SKIP} seconds (Alt+L)`, () => skip(SKIP));
    backBtn.setAttribute("aria-label", `Back ${SKIP} seconds`);
    forwardBtn.setAttribute("aria-label", `Forward ${SKIP} seconds`);
    const replayBtn = button("Replay line", "Play the line your cursor is in (Alt+R)", () => playLine());
    const prevBtn = button("Previous line", "Play the line before", () => playLine(Math.max(0, line - 1)));
    const nextBtn = button("Next line", "Play the line after",
      () => playLine(Math.min(job.segments.length - 1, line + 1)));

    const repeatLabel = make("label", "replay-option");
    const repeat = make("input");
    repeat.type = "checkbox";
    repeatLabel.title = "Keep playing the same line until you stop it";
    repeatLabel.append(repeat, " Repeat");

    const speedLabel = make("label", "replay-option", "Speed ");
    const speed = make("select");
    for (const rate of [0.5, 0.6, 0.75, 0.9, 1, 1.25, 1.5]) speed.add(new Option(`${rate}×`, rate));
    speed.value = "1";
    speed.addEventListener("change", () => { media.playbackRate = Number(speed.value); });
    speedLabel.append(speed);

    const where = make("span", "replay-where");
    where.setAttribute("role", "status");

    const lineTools = [prevBtn, replayBtn, nextBtn, where];
    bar.append(backBtn, playBtn, forwardBtn, prevBtn, replayBtn, nextBtn, repeatLabel, speedLabel, where);
    const cannotPlay = make("p", "replay-problem hidden",
      "This browser can’t play this type of file. It can still be transcribed. " +
      "To listen here, convert it to MP3 or MP4 first.");
    box.append(media, bar, cannotPlay);

    media.addEventListener("error", () => {
      cannotPlay.classList.remove("hidden");
      box.classList.add("unplayable");
      media.classList.add("hidden");
      bar.classList.add("hidden");
      for (const b of needPlayer) b.disabled = true;
    });

    /* -- trimming -- */

    const summary = make("summary");
    const wave = make("div", "trim-wave");
    const outsideLeft = make("div", "trim-outside");
    const outsideRight = make("div", "trim-outside right");
    const playhead = make("div", "trim-playhead");
    wave.append(outsideLeft, outsideRight, playhead);
    const slider = (label) => {
      const r = make("input");
      r.type = "range";
      r.min = 0;
      r.step = 0.1;
      r.setAttribute("aria-label", label);
      return r;
    };
    const startSlider = slider("Start of the part to transcribe");
    const endSlider = slider("End of the part to transcribe");
    const track = make("div", "trim-track");
    track.append(wave, startSlider, endSlider);

    const timeBox = (label) => {
      const wrap = make("label", "replay-option", label + " ");
      const input = make("input", "trim-time");
      input.type = "text";
      input.spellcheck = false;
      input.title = "Minutes and seconds, such as 1:23.4";
      wrap.append(input);
      return [wrap, input];
    };
    const [startWrap, startTime] = timeBox("Start");
    const [endWrap, endTime] = timeBox("End");
    endTime.placeholder = "end";

    const startHere = button("Start here", "Start at the point the player has reached",
      () => setTrim(media.currentTime, trim().end, "start"));
    const endHere = button("End here", "End at the point the player has reached",
      () => setTrim(trim().start, media.currentTime, "end"));
    const splitHere = button("Split here", "Divide the recording at the point the player has reached", split);
    const hearKept = button("Play what’s kept", "Play what will be transcribed, without the rest",
      () => playPart(kept(job)[0].start, kept(job).at(-1).end ?? length() ?? Infinity, true));
    const useAll = button("Use whole recording", "Undo all trimming and splitting",
      () => setPieces([{ start: 0, end: null, keep: true }]));
    const needPlayer = [startHere, endHere, splitHere, hearKept];
    const splitProblem = make("p", "replay-problem hidden",
      "To split, first play or click to a point between the two handles.");
    splitProblem.setAttribute("role", "status");
    const pieceList = make("ol", "trim-pieces");
    const pieceMarks = make("div");
    wave.prepend(pieceMarks);

    const trimTools = make("div", "replay-bar");
    trimTools.append(startWrap, startHere, endWrap, endHere, splitHere, hearKept, useAll);
    trimBox.append(summary, track, trimTools, splitProblem, pieceList);

    const trim = () => ({ start: piecesOf(job)[0].start, end: piecesOf(job).at(-1).end });
    let beforeDrag = null; // so that dragging a handle over a split and back keeps it

    function setPieces(pieces) {
      if (!pieces.some((p) => p.keep)) pieces[0].keep = true;
      const [first] = pieces;
      job.pieces = pieces.length === 1 && first.start === 0 && first.end == null ? null : pieces;
      splitProblem.classList.add("hidden");
      if (job.status === "error") { // try again with the new parts
        job.status = "queued";
        job.els.status.classList.remove("err");
        setJobStatus(job, "Queued");
        updateControls();
      }
      showTrim();
    }

    function split() {
      const at = Math.round(media.currentTime * 10) / 10;
      const pieces = piecesOf(job).map((p) => ({ ...p }));
      const i = pieces.findIndex((p) =>
        at - p.start >= MIN_PART && (p.end ?? length() ?? Infinity) - at >= MIN_PART);
      if (i < 0) { splitProblem.classList.remove("hidden"); return; }
      pieces.splice(i + 1, 0, { ...pieces[i], start: at });
      pieces[i].end = at;
      setPieces(pieces);
    }

    function showPieces() {
      const pieces = piecesOf(job);
      const most = length();
      const only = pieces.filter((p) => p.keep).length === 1;
      pieceMarks.replaceChildren(...(most == null ? [] : pieces.map((p, i) => {
        const mark = make("div", "trim-piece" + (p.keep ? "" : " out") + (i ? " split" : ""));
        mark.style.left = `${(p.start / most) * 100}%`;
        mark.style.width = `${((p.end ?? most) - p.start) / most * 100}%`;
        return mark;
      })));
      pieceList.replaceChildren(...(pieces.length < 2 ? [] : pieces.map((p, i) => {
        const row = make("li", p.keep ? "" : "out");
        const keep = make("label", "replay-option");
        const tick = make("input");
        tick.type = "checkbox";
        tick.checked = p.keep;
        tick.disabled = p.keep && only;
        tick.addEventListener("change", () => {
          setPieces(piecesOf(job).map((q, n) => (n === i ? { ...q, keep: tick.checked } : q)));
          pieceList.children[i].querySelector("input").focus();
        });
        keep.append(tick, ` Keep part ${i + 1}: ${span({ ...p, end: p.end ?? most })}`);
        const hear = button("Play", "Play only this part", () => playPart(p.start, p.end ?? length() ?? Infinity));
        hear.disabled = !!media.error;
        row.append(keep, hear);
        if (i) {
          row.append(button("Undo split", "Put this part and the one before back together", () => {
            const joined = piecesOf(job).map((q) => ({ ...q }));
            joined[i - 1].end = joined[i].end;
            joined[i - 1].keep = joined[i - 1].keep || joined[i].keep;
            joined.splice(i, 1);
            setPieces(joined);
          }));
        }
        return row;
      })));
    }

    /* moved: the end that gives way when the two would meet */
    function setTrim(start, end, moved, dragging = false) {
      const from = beforeDrag || piecesOf(job);
      beforeDrag = dragging ? from : null;
      const most = length();
      const tenth = (n) => Math.round(n * 10) / 10;
      if (most != null) {
        start = clamp(start, 0, Math.max(0, most - MIN_PART));
        if (end != null && end >= most - 0.05) end = null;
      }
      start = Math.max(0, tenth(start));
      if (end != null) {
        end = tenth(end);
        if (end - start < MIN_PART) {
          if (moved === "start") start = Math.max(0, tenth(end - MIN_PART));
          end = Math.max(end, tenth(start + MIN_PART));
        }
      }
      let pieces = from.filter((p) => endOf(p) > start && p.start < (end ?? Infinity)).map((p) => ({ ...p }));
      if (!pieces.length) pieces = [{ keep: true }];
      pieces[0].start = start;
      pieces.at(-1).end = end;
      setPieces(pieces);
    }

    function showTrim() {
      const { start, end } = trim();
      const most = length();
      const last = end ?? most;
      startTime.value = fmtTime(start);
      endTime.value = last == null ? "" : fmtTime(last);
      track.classList.toggle("hidden", most == null);
      if (most != null) {
        startSlider.max = endSlider.max = most;
        startSlider.value = start;
        endSlider.value = last;
        startSlider.setAttribute("aria-valuetext", fmtTime(start));
        endSlider.setAttribute("aria-valuetext", fmtTime(last));
        outsideLeft.style.width = `${(start / most) * 100}%`;
        outsideRight.style.width = `${(1 - last / most) * 100}%`;
        // Both at the far right: keep the start in reach.
        startSlider.style.zIndex = start > most / 2 ? 3 : "";
      }
      summary.textContent = "Trim and split" + (!job.pieces ? ""
        : most == null ? `: keeping ${kept(job).map(span).join(", ")}`
        : `: keeping ${fmtTime(keptBefore(job, most))} of ${fmtTime(most)}`);
      useAll.disabled = !job.pieces;
      showPieces();
    }

    startSlider.addEventListener("input", () => setTrim(Number(startSlider.value), trim().end, "start", true));
    endSlider.addEventListener("input", () => setTrim(trim().start, Number(endSlider.value), "end", true));
    // Let go of a handle: the player waits there, to check the spot by ear.
    startSlider.addEventListener("change", () => { beforeDrag = null; media.currentTime = trim().start; });
    endSlider.addEventListener("change", () => { beforeDrag = null; media.currentTime = Math.max(trim().start, Number(endSlider.value) - 2); });
    startTime.addEventListener("change", () => {
      const t = parseTime(startTime.value);
      if (t == null) showTrim(); else setTrim(t, trim().end, "start");
    });
    endTime.addEventListener("change", () => {
      const t = parseTime(endTime.value);
      if (t == null && endTime.value.trim()) showTrim(); else setTrim(trim().start, t, "end");
    });
    media.addEventListener("timeupdate", () => {
      if (length()) playhead.style.left = `${(media.currentTime / length()) * 100}%`;
    });

    wave.addEventListener("click", (e) => {
      const { left, width } = wave.getBoundingClientRect();
      if (length()) media.currentTime = clamp((e.clientX - left) / width, 0, 1) * length();
    });

    let waveAsked = false;
    async function drawWave() {
      const blob = jobBlob(job);
      if (waveAsked || !trimBox.open || !length() ||
          length() > WAVE_MAX_S || blob.size > WAVE_MAX_MB * 1024 * 1024) return;
      waveAsked = true;
      try {
        // Low sample rate: enough to see speech and silence, and light on memory.
        const sound = (await new OfflineAudioContext(1, 1, 8000)
          .decodeAudioData(await blob.arrayBuffer())).getChannelData(0);
        const step = sound.length / WAVE_BARS;
        const peaks = Array.from({ length: WAVE_BARS }, (_, i) => {
          let top = 0;
          for (let n = Math.floor(i * step); n < (i + 1) * step; n++) top = Math.max(top, Math.abs(sound[n] || 0));
          return top;
        });
        const loudest = Math.max(...peaks) || 1;
        const NS = "http://www.w3.org/2000/svg";
        const svg = document.createElementNS(NS, "svg");
        svg.setAttribute("viewBox", `0 0 ${WAVE_BARS} 100`);
        svg.setAttribute("preserveAspectRatio", "none");
        svg.setAttribute("aria-hidden", "true");
        const path = document.createElementNS(NS, "path");
        path.setAttribute("d", peaks.map((p, i) => {
          const h = Math.max(2, (p / loudest) * 92);
          return `M${i} ${50 - h / 2}h.7v${h}h-.7z`;
        }).join(""));
        svg.append(path);
        wave.prepend(svg);
      } catch { /* this browser can't read the sound: the plain bar still works */ }
    }
    trimBox.addEventListener("toggle", drawWave);

    /* -- length known -- */

    function ready() {
      if (media.duration === Infinity) { // recorded in a browser: ask for the end to learn it
        media.currentTime = 1e7;
        media.addEventListener("durationchange", () => { media.currentTime = trim().start; }, { once: true });
        return;
      }
      showTrim();
      drawWave();
    }
    media.addEventListener("loadedmetadata", () => {
      if (trim().start) media.currentTime = trim().start;
      ready();
    });
    media.addEventListener("durationchange", () => { if (length()) ready(); });

    /* -- keys, by position, so they also work with a Tamil keyboard -- */

    const KEYS = { KeyK: toggle, KeyJ: () => skip(-SKIP), KeyL: () => skip(SKIP), KeyR: () => playLine() };

    function refresh() {
      const lines = hasLines();
      for (const el of lineTools) el.classList.toggle("hidden", !lines);
      trimBox.classList.toggle("hidden", job.status !== "queued" && job.status !== "error");
      if (lines) { // begin at the top, not where the text stopped growing
        job.els.ta.setSelectionRange(0, 0);
        field = "text";
        setLine(0);
      }
      showTrim();
    }

    /* Once job.els is filled in. */
    function connect() {
      if (connected) return;
      connected = true;
      for (const [name, el] of [["text", job.els.ta], ["tanglish", job.els.romTa]]) {
        for (const type of ["focus", "click", "keyup", "input"]) {
          el.addEventListener(type, () => { field = name; lineFromCursor(); });
        }
      }
      job.els.card.addEventListener("keydown", (e) => {
        const act = KEYS[e.code];
        if (!act || !e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        if (!media.error) act();
      });
      refresh();
    }

    return { box, trimBox, connect, refresh, playLine };
  }

  const refresh = (job) => { if (job.els.player) job.els.player.refresh(); };

  return { build, edited, refresh, trimNote, kept, keptBefore };
})();
