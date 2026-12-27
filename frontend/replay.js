/* Speech Elf — playing a recording again while correcting its transcript. What was
   cut out (timeline.js) is skipped. Everything here happens in the browser. */

const Replay = (() => {
  "use strict";
  const SKIP = 3;   // seconds for back and forward
  const PAD = 0.15; // played around a line, so its edges aren't clipped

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

  /* Drawn on a 24 × 24 grid; the ones listed in SOLID are filled, the rest are lines. */
  const ICONS = {
    play: "M8 5.2v13.6a.6.6 0 0 0 .92.5l10.6-6.8a.6.6 0 0 0 0-1L8.92 4.7a.6.6 0 0 0-.92.5z",
    pause: "M7 5h3.4v14H7zM13.6 5H17v14h-3.4z",
    previous: "M7 6v12M18 6.5v11L10 12z",
    next: "M17 6v12M6 6.5v11l8-5.5z",
    back: "M4.5 5v4.5H9M4.9 9.3A8 8 0 1 1 4 13",
    forward: "M19.5 5v4.5H15M19.1 9.3A8 8 0 1 0 20 13",
    repeat: "M17 3l3 3-3 3M4 11V9a3 3 0 0 1 3-3h13M7 21l-3-3 3-3M20 13v2a3 3 0 0 1-3 3H4",
    sound: "M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM15.5 9a4 4 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11",
    muted: "M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM16 9.5l5 5M21 9.5l-5 5",
    full: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5",
  };
  const SOLID = ["play", "pause"];

  function setIcon(b, name) {
    const path = b.querySelector("path");
    path.setAttribute("d", ICONS[name]);
    path.setAttribute("class", SOLID.includes(name) ? "solid" : "");
  }
  function icon(name, title, onClick, number) {
    const b = button("", title, onClick);
    b.className = "player-btn";
    b.setAttribute("aria-label", title.replace(/ \(.*|:.*/, ""));
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.append(document.createElementNS(NS, "path"));
    if (number) {
      const t = document.createElementNS(NS, "text");
      for (const [k, v] of [["x", 12], ["y", 16.2], ["text-anchor", "middle"]]) t.setAttribute(k, v);
      t.textContent = number;
      svg.append(t);
    }
    b.append(svg);
    setIcon(b, name);
    return b;
  }

  // The part before the handle is coloured, by the style sheet.
  const fill = (r) => r.style.setProperty("--done", `${r.max > 0 ? (r.value / r.max) * 100 : 0}%`);
  function slider(label, max, step) {
    const r = make("input", "player-slider");
    r.type = "range";
    r.min = 0;
    r.max = max;
    r.step = step;
    r.setAttribute("aria-label", label);
    r.addEventListener("input", () => fill(r));
    return r;
  }

  // 0:07, 12:34 or 1:02:03
  function short(seconds) {
    const s = Math.floor(seconds), two = (n) => String(n).padStart(2, "0");
    return s < 3600 ? `${Math.floor(s / 60)}:${two(s % 60)}`
      : `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}`;
  }

  function build(job, media) {
    const box = make("div", "job-player");
    const bar = make("div", "player-bar");
    let repeating = false;
    let part = null;    // { start, end, skip } being played; stops or repeats at its end
    let line = 0;       // the line being corrected
    let field = "text"; // the full-text box used last
    let view = "lines"; // or "text", the full text

    const length = () => (Number.isFinite(media.duration) ? media.duration : null);
    const play = () => { settle(); media.play().catch(() => {}); };
    const toggle = () => { if (media.paused) play(); else media.pause(); };

    // skip: jump over what is cut out
    function playPart(start, end, skip = false) {
      part = { start: Math.max(0, start), end, skip };
      media.currentTime = part.start;
      play();
    }

    function skip(seconds) {
      const now = media.currentTime;
      const to = skipping() ? Cuts.timeAt(job, Cuts.keptBefore(job, now) + seconds) : now + seconds;
      media.currentTime = Cuts.clamp(to, 0, length() ?? now);
    }

    /* -- lines -- */

    const inLines = () => view === "lines" && Lines.has(job);
    const boxOf = () => (field === "text" ? job.els.ta : job.els.romTa);
    const rows = () => [...job.els.segBox.children];

    function setLine(i) {
      if (!job.segments[i]) return;
      line = i;
      const s = job.segments[i];
      const shown = job.segments.filter((q) => !q.cut);
      where.textContent = `Line ${shown.indexOf(s) + 1} of ${shown.length} · ${fmtTime(s.start)}–${fmtTime(s.end)}`;
      rows().forEach((row, n) => row.classList.toggle("current", n === i));
    }

    function lineFromCursor() {
      if (Lines.has(job)) setLine(Lines.at(job, field, boxOf().selectionStart));
    }

    // Keep a line in sight inside the list, without moving the page.
    function showRow(i) {
      const row = rows()[i], list = job.els.segBox;
      if (!row) return;
      const top = row.offsetTop - list.offsetTop;
      if (top < list.scrollTop || top + row.offsetHeight > list.scrollTop + list.clientHeight) {
        list.scrollTop = top - list.clientHeight / 3;
      }
    }

    function playLine(i) {
      if (!Lines.has(job)) return;
      if (i === undefined) {
        if (!inLines()) lineFromCursor();
      } else if (i !== line) {
        const typing = job.els.card.contains(document.activeElement) && document.activeElement.matches("textarea");
        setLine(i);
        if (inLines()) {
          showRow(i);
          if (typing) rows()[i].querySelector("textarea").focus({ preventScroll: true });
        } else {
          const text = boxOf(), at = Lines.startsOf(job, field)[i];
          text.setSelectionRange(at, at);
          if (typing) { text.blur(); text.focus(); } // scrolls to it
        }
      }
      const s = job.segments[line];
      playPart(s.start - PAD, s.end + PAD, true);
    }

    function step(by) {
      let i = line + by;
      while (job.segments[i] && job.segments[i].cut) i += by;
      playLine(job.segments[i] ? i : line);
    }

    /* -- stopping or repeating at the end of a part, and jumping over what is cut out -- */

    // Only what was kept is heard, except with Play removed clip.
    const skipping = () => !!job.pieces && (part ? part.skip : true);

    // Before playing: never start inside something that was cut out.
    function settle() {
      if (!skipping()) return;
      const parts = Cuts.kept(job), now = media.currentTime;
      // At the end of what is kept: start over, as at the end of a recording.
      const next = (!media.ended && parts.find((p) => now < Cuts.endOf(p) - 0.05)) || parts[0];
      if (media.ended || now < next.start || now >= Cuts.endOf(next)) media.currentTime = next.start;
    }

    function atEnd() {
      if (part && repeating) { playPart(part.start, part.end, part.skip); return; }
      media.pause();
      part = null;
    }
    function skipCuts() {
      if (media.paused) return;
      const now = media.currentTime;
      const next = skipping() && !media.seeking
        ? Cuts.kept(job).find((p) => now < Cuts.endOf(p)) || { start: Infinity } : null;
      if (next && now < next.start - 0.03) {
        if (next.start >= (part ? part.end : Infinity)) atEnd();
        else media.currentTime = next.start;
      } else if (part && !media.seeking) {
        // Moved elsewhere by hand: carry on from there.
        if (now < part.start - 0.5 || now > part.end + 1) part = null;
        else if (now >= part.end) atEnd();
      }
    }
    function watch() {
      if (media.paused) return;
      skipCuts();
      timeline.moved(true);
      showTime();
      requestAnimationFrame(watch);
    }

    let playing = -1;
    function followText() {
      if (!inLines()) return;
      const now = media.currentTime;
      const i = media.paused ? -1 : job.segments.findLastIndex((s) => !s.cut && s.start <= now + 0.05);
      if (i === playing) return;
      playing = i;
      rows().forEach((row, n) => row.classList.toggle("playing", n === i));
      if (i >= 0 && !job.els.segBox.contains(document.activeElement)) showRow(i);
    }

    media.addEventListener("play", () => {
      for (const other of document.querySelectorAll("audio, video")) {
        if (other !== media) other.pause();
      }
      setIcon(playBtn, "pause");
      settle(); // also when started by a keyboard's play key
      requestAnimationFrame(watch);
    });
    media.addEventListener("pause", () => { setIcon(playBtn, "play"); followText(); });
    media.addEventListener("ended", () => { if (part) atEnd(); });
    // skipCuts here too: a page in the background draws no frames, but still plays.
    media.addEventListener("timeupdate", () => { skipCuts(); timeline.moved(); showTime(); followText(); });

    /* -- controls: all in the one player -- */

    const playBtn = icon("play", "Play or pause (Alt+K)", toggle);
    playBtn.classList.add("player-play");
    const backBtn = icon("back", `Back ${SKIP} seconds (Alt+J)`, () => skip(-SKIP), SKIP);
    const forwardBtn = icon("forward", `Forward ${SKIP} seconds (Alt+L)`, () => skip(SKIP), SKIP);
    const prevBtn = icon("previous", "Previous line", () => step(-1));
    const nextBtn = icon("next", "Next line", () => step(1));
    const buttons = make("span", "player-buttons");
    buttons.append(prevBtn, backBtn, playBtn, forwardBtn, nextBtn);

    const seekBar = slider("Position", length() || 0, 0.1);
    seekBar.addEventListener("input", () => { media.currentTime = Number(seekBar.value); });
    const clock = make("span", "player-clock", "0:00");
    const track = make("span", "player-track");
    track.append(seekBar, clock);

    const repeat = icon("repeat", "Repeat: keep playing the same line or clip until you stop it", () => {
      repeating = !repeating;
      repeat.setAttribute("aria-pressed", String(repeating));
    });
    repeat.setAttribute("aria-pressed", "false");

    const speed = make("select", "player-speed");
    speed.title = "Speed";
    speed.setAttribute("aria-label", "Speed");
    for (const rate of [0.5, 0.6, 0.75, 0.9, 1, 1.25, 1.5, 1.75, 2]) speed.add(new Option(`${rate}×`, rate));
    speed.value = "1";
    speed.addEventListener("change", () => { media.playbackRate = Number(speed.value); });

    const muteBtn = icon("sound", "Sound on or off", () => { media.muted = !media.muted; });
    const volume = slider("Volume", 1, 0.05);
    volume.value = 1;
    volume.classList.add("player-volume");
    volume.addEventListener("input", () => { media.volume = Number(volume.value); media.muted = media.volume === 0; });
    media.addEventListener("volumechange", () => {
      const off = media.muted || !media.volume;
      setIcon(muteBtn, off ? "muted" : "sound");
      volume.value = off ? 0 : media.volume;
      fill(volume);
    });
    const fullBtn = icon("full", "Full screen", () => {
      if (document.fullscreenElement) document.exitFullscreen(); else box.requestFullscreen().catch(() => {});
    });
    fullBtn.classList.add("hidden");
    const options = make("span", "player-options");
    options.append(repeat, speed, muteBtn, volume, fullBtn);
    bar.append(buttons, track, options);

    const replayBtn = button("Replay line", "Play the line you are correcting (Alt+R)", () => playLine());
    const where = make("span", "replay-where");
    const lineTools = [prevBtn, replayBtn, nextBtn, where];
    const below = make("div", "replay-bar");
    below.append(replayBtn, where);

    const cannotPlay = make("p", "replay-problem hidden",
      "This browser can’t play this type of file. It can still be transcribed. " +
      "To listen here, convert it to MP3 or MP4 first.");
    box.append(media, bar, below, cannotPlay);
    media.controls = false;
    media.addEventListener("click", toggle);

    function showTime() {
      const most = length();
      seekBar.max = most || 0;
      seekBar.value = media.currentTime;
      seekBar.setAttribute("aria-valuetext", fmtTime(media.currentTime));
      fill(seekBar);
      clock.textContent = short(media.currentTime) + (most ? ` / ${short(most)}` : "");
    }

    media.addEventListener("error", () => {
      cannotPlay.classList.remove("hidden");
      box.classList.add("unplayable");
      for (const el of [media, bar, below]) el.classList.add("hidden");
      timeline.refresh();
    });

    const timeline = Timeline.build(job, { media, length, make, button, toggle, playPart, redrawn: refresh });

    /* -- length known -- */

    function ready() {
      if (media.duration === Infinity) { // recorded in a browser: ask for the end to learn it
        media.currentTime = 1e7;
        media.addEventListener("durationchange",
          () => { media.currentTime = Cuts.kept(job)[0].start; }, { once: true });
        return;
      }
      showTime();
      timeline.ready();
    }
    media.addEventListener("loadedmetadata", () => {
      // Some video files hold only sound: no empty screen for those.
      const picture = media.videoWidth > 0;
      media.classList.toggle("hidden", !picture);
      fullBtn.classList.toggle("hidden", !picture || !document.fullscreenEnabled);
      const from = Cuts.kept(job)[0].start;
      if (from) media.currentTime = from;
      ready();
    });
    media.addEventListener("durationchange", () => { if (length()) ready(); });

    /* -- what is on the page -- */

    // The full text, the lines and the timeline, after anything changed them.
    function refresh() {
      const { ta, romTa, romLabel, segBox, viewBtn } = job.els;
      const lines = Lines.has(job), showLines = inLines();
      if (job.status === "done") {
        if (ta.value !== job.text) ta.value = job.text;
        if (romTa.value !== job.tanglish) romTa.value = job.tanglish;
      }
      ta.classList.toggle("hidden", showLines);
      for (const el of [romTa, romLabel]) el.classList.toggle("hidden", showLines || !job.tanglish);
      segBox.classList.toggle("hidden", !showLines);
      Lines.renderPeople(job, job.els.people, () => { typed(); refresh(); });
      viewBtn.classList.toggle("hidden", !lines);
      viewBtn.textContent = showLines ? "Full text" : "Lines";
      noteDoubts();
      for (const el of lineTools) el.classList.toggle("hidden", !lines);
      playing = -1;
      if (showLines) {
        const top = segBox.scrollTop;
        Lines.render(job, segBox, { play: playLine, choose: setLine, changed: typed, now: () => media.currentTime });
        segBox.scrollTop = top;
      }
      if (lines) {
        const near = Math.min(line, job.segments.length - 1);
        setLine(job.segments[near].cut ? Math.max(0, job.segments.findIndex((s) => !s.cut)) : near);
      }
      timeline.refresh();
    }

    function noteDoubts() {
      const note = job.els.doubtNote, count = inLines() ? Lines.doubts(job) : 0;
      note.hidden = !count;
      note.textContent = count === 1 ? "The model was unsure of the underlined word. Listen to it first."
        : `The model was unsure of the ${count} underlined words. Listen to those first.`;
    }

    // Something was typed in a line: the full text follows.
    function typed() {
      noteDoubts();
      job.els.ta.value = job.text;
      job.els.romTa.value = job.tanglish;
      Lines.renderPeople(job, job.els.people, () => { typed(); refresh(); });
      timeline.refresh();
      saveJob(job);
    }

    function switchView() {
      view = view === "lines" ? "text" : "lines";
      refresh();
      if (inLines()) { showRow(line); return; }
      const at = Lines.startsOf(job, "text")[line];
      field = "text";
      job.els.ta.setSelectionRange(at, at);
    }

    /* -- keys, by position, so they also work with a Tamil keyboard -- */

    const KEYS = {
      KeyK: toggle, KeyJ: () => skip(-SKIP), KeyL: () => skip(SKIP), KeyR: () => playLine(),
      KeyS: () => timeline.split(),
    };

    /* Once job.els is filled in. */
    function connect() {
      for (const [name, el] of [["text", job.els.ta], ["tanglish", job.els.romTa]]) {
        for (const type of ["focus", "click", "keyup", "input"]) {
          el.addEventListener(type, () => { field = name; lineFromCursor(); });
        }
        el.addEventListener("input", () => timeline.refresh());
      }
      job.els.viewBtn.addEventListener("click", switchView);
      job.els.card.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.code === "KeyZ" || e.code === "KeyY")) {
          if (e.target.matches("input[type=text]") || job.status !== "done" && e.target.matches("textarea")) return;
          e.preventDefault();
          const active = rows().findIndex((row) => row.contains(document.activeElement));
          timeline.history(e.code === "KeyY" || e.shiftKey ? Lines.redo : Lines.undo);
          // The lines were drawn again: put the cursor back.
          if (active >= 0 && inLines()) {
            const row = rows()[Math.min(active, rows().length - 1)];
            if (!row.hidden) row.querySelector("textarea").focus({ preventScroll: true });
          }
          return;
        }
        const act = KEYS[e.code];
        if (!act || !e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        if (!media.error) act();
      });
      refresh();
    }

    /* A new transcript: begin at its first line. */
    function fresh() { line = 0; field = "text"; view = "lines"; refresh(); job.els.segBox.scrollTop = 0; }

    return { box, timeline: timeline.box, connect, refresh, fresh, playLine };
  }

  return { build };
})();
