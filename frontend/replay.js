/* Speech Elf — choosing the part of a recording to transcribe, and playing it
   again while correcting the text. Everything here happens in the browser. The
   recording is never cut: the server is told which part to read. */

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

  const trimNote = (job) => !job.trim ? "" :
    ` · part from ${fmtTime(job.trim.start)} to ` +
    (job.trim.end == null ? "the end" : fmtTime(job.trim.end));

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
    let part = null;   // { start, end } being played; stops or repeats at its end
    let line = 0;      // the line being corrected
    let field = "text"; // the text box used last
    let connected = false;

    const length = () => (Number.isFinite(media.duration) ? media.duration : null);
    const play = () => media.play().catch(() => {});

    function playPart(start, end) {
      part = { start: Math.max(0, start), end };
      media.currentTime = part.start;
      play();
    }

    function skip(seconds) {
      media.currentTime = clamp(media.currentTime + seconds, 0, length() ?? Infinity);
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
      playPart(s.start - PAD, s.end + PAD);
    }

    /* -- stopping or repeating at the end of a part -- */

    function atEnd() {
      if (repeat.checked) { playPart(part.start, part.end); return; }
      media.pause();
      part = null;
    }
    function watch() {
      if (media.paused) return;
      if (part && !media.seeking) {
        const now = media.currentTime;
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
    const hearPart = button("Play this part", "Play only the part that will be transcribed",
      () => playPart(trim().start, trim().end ?? length() ?? Infinity));
    const useAll = button("Use whole recording", "Undo the trim", () => setTrim(0, null));
    const needPlayer = [startHere, endHere, hearPart];

    const trimTools = make("div", "replay-bar");
    trimTools.append(startWrap, startHere, endWrap, endHere, hearPart, useAll);
    trimBox.append(summary, track, trimTools);

    const trim = () => job.trim || { start: 0, end: null };

    /* moved: the end that gives way when the two would meet */
    function setTrim(start, end, moved) {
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
      job.trim = start > 0 || end != null ? { start, end } : null;
      if (job.status === "error") { // try again with the new part
        job.status = "queued";
        job.els.status.classList.remove("err");
        setJobStatus(job, "Queued");
        updateControls();
      }
      showTrim();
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
      summary.textContent = "Trim" + (job.trim
        ? `: ${fmtTime(start)} to ${last == null ? "the end" : fmtTime(last)}` +
          (last == null ? "" : ` (${fmtTime(last - start)} long)`)
        : "");
      useAll.disabled = !job.trim;
    }

    startSlider.addEventListener("input", () => setTrim(Number(startSlider.value), trim().end, "start"));
    endSlider.addEventListener("input", () => setTrim(trim().start, Number(endSlider.value), "end"));
    // Let go of a handle: the player waits there, to check the spot by ear.
    startSlider.addEventListener("change", () => { media.currentTime = trim().start; });
    endSlider.addEventListener("change", () => { media.currentTime = Math.max(trim().start, Number(endSlider.value) - 2); });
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

  return { build, edited, refresh, trimNote };
})();
