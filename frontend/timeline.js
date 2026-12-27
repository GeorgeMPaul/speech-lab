/* Speech Elf — cutting a recording, as in an audio or video editor.

   The recording itself is never changed. job.pieces lists its stretches from the
   beginning to the end, [{ start, end, keep }], each starting where the last one
   ended; an end of null is the end of the recording. A stretch that is kept is a
   clip. However it is cut, it stays one recording with one transcript, and times
   are those of the whole recording. */

const Cuts = (() => {
  "use strict";
  const MIN_CLIP = 0.5; // seconds
  const WHOLE = [{ start: 0, end: null, keep: true }];

  const clamp = (n, lo, hi) => Math.min(Math.max(n, lo), hi);
  const tenth = (n) => Math.round(n * 10) / 10;
  const endOf = (p) => p.end ?? Infinity;
  const of = (job) => job.pieces || WHOLE;
  const copy = (pieces) => pieces.map((p) => ({ ...p }));
  const span = (p) => `${fmtTime(p.start)} to ${p.end == null ? "the end" : fmtTime(p.end)}`;

  /* No empty stretches, and removed ones that touch become one. */
  function tidy(pieces) {
    const out = [];
    for (const p of pieces) {
      const last = out[out.length - 1];
      if (endOf(p) - p.start < 0.05) continue;
      if (last && !last.keep && !p.keep) last.end = p.end;
      else out.push({ ...p, start: last ? last.end : 0 });
    }
    if (out.length) out[out.length - 1].end = null;
    return out.length === 1 && out[0].keep ? null : out;
  }

  /* Saved by the first version, where the ends that were trimmed off were not listed. */
  function fromSaved(record) {
    const pieces = record.pieces || (record.trim ? [{ ...record.trim, keep: true }] : null);
    if (!pieces) return null;
    const last = pieces[pieces.length - 1];
    return tidy([
      ...(pieces[0].start > 0 ? [{ start: 0, end: pieces[0].start, keep: false }] : []),
      ...pieces,
      ...(last.end != null ? [{ start: last.end, end: null, keep: false }] : []),
    ]);
  }

  /* What is transcribed and played; clips that touch count as one. */
  function kept(job) {
    const parts = [];
    for (const { start, end, keep } of of(job)) {
      const last = parts[parts.length - 1];
      if (!keep) continue;
      if (last && last.end === start) last.end = end;
      else parts.push({ start, end });
    }
    return parts;
  }

  /* Seconds of this line or clip that lie in these parts. */
  const within = (parts, { start, end }) => parts.reduce(
    (sum, p) => sum + Math.max(0, Math.min(end, endOf(p)) - Math.max(start, p.start)), 0);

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

  const note = (job) => {
    const parts = kept(job);
    return parts.length === 1 && !parts[0].start && parts[0].end == null
      ? "" : ` · kept ${parts.map(span).join(", ")}`;
  };

  /* Several parts are read as one recording. */
  function toForm(job, form) {
    if (!job.pieces) return;
    const parts = kept(job);
    form.append("start", parts.map((p) => p.start).join(","));
    form.append("end", parts.map((p) => p.end ?? "").join(","));
  }

  const indexAt = (pieces, time) => Math.max(0, pieces.findLastIndex((p) => p.start <= time));

  function split(pieces, time, length) {
    const at = tenth(time), i = indexAt(pieces, at), p = pieces[i];
    if (!p.keep || at - p.start < MIN_CLIP || (p.end ?? length ?? Infinity) - at < MIN_CLIP) return null;
    return [...pieces.slice(0, i), { ...p, end: at }, { ...p, start: at }, ...pieces.slice(i + 1)];
  }

  /* Move one edge of clip i. It can grow into what was removed beside it, but not
     into another clip. */
  function moveEdge(pieces, i, side, time, length) {
    const out = copy(pieces), clip = out[i];
    if (side === "start") {
      const beside = out[i - 1] && !out[i - 1].keep ? out[i - 1] : null;
      const to = tenth(clamp(time, beside ? beside.start : clip.start,
        Math.max(clip.start, (clip.end ?? length ?? Infinity) - MIN_CLIP)));
      if (beside) beside.end = to;
      else out.splice(i, 0, { start: clip.start, end: to, keep: false });
      clip.start = to;
    } else {
      const beside = out[i + 1] && !out[i + 1].keep ? out[i + 1] : null;
      const most = beside ? beside.end : clip.end;
      const to = time == null || time >= (most ?? length ?? Infinity) - 0.05 ? most
        : tenth(Math.max(time, clip.start + MIN_CLIP));
      if (beside) beside.start = to ?? Infinity;
      else out.splice(i + 1, 0, { start: to ?? Infinity, end: clip.end, keep: false });
      clip.end = to;
      if (to === most) out.splice(i + 1, 1);
    }
    return out;
  }

  /* Is something kept that the transcript was not made from? */
  const unheard = (job) => !!job.heard && kept(job).some((p) => !job.heard.some((h) =>
    p.start >= h.start - 0.05 && endOf(p) <= endOf(h) + 0.05));

  return { WHOLE, of, tidy, within, fromSaved, kept, keptBefore, timeAt, note, toForm, indexAt, split, moveEdge, unheard, endOf, clamp, span };
})();

const Timeline = (() => {
  "use strict";
  const WAVE_MAX_MB = 60; // drawing the sound needs all of it in memory
  const WAVE_MAX_S = 30 * 60;
  const PEAKS = 50;       // per second
  const RULER = 20;       // px
  const MOST_PX = 120;    // per second, at the closest zoom
  const STEPS = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600];

  /* "83", "1:23.4" or "1:02:03" → seconds, or null */
  function parseTime(typed) {
    const text = typed.trim();
    if (!/^(\d+:){0,2}\d+(\.\d*)?$/.test(text)) return null;
    return text.split(":").reduce((total, n) => total * 60 + Number(n), 0);
  }

  async function readPeaks(blob) {
    // Low sample rate: enough to see speech and silence, and light on memory.
    const rate = 8000, step = rate / PEAKS;
    const sound = (await new OfflineAudioContext(1, 1, rate)
      .decodeAudioData(await blob.arrayBuffer())).getChannelData(0);
    const peaks = new Float32Array(Math.ceil(sound.length / step));
    let loudest = 0.0001;
    for (let n = 0; n < sound.length; n++) {
      const size = Math.abs(sound[n]), i = Math.floor(n / step);
      if (size > peaks[i]) peaks[i] = size;
      if (size > loudest) loudest = size;
    }
    return peaks.map((p) => p / loudest);
  }

  /* player: from replay.js, { media, length(), playPart(), make(), button(), redrawn() } */
  function build(job, player) {
    const { media, length, make, button } = player;
    const box = make("div", "timeline");
    const scroll = make("div", "tl-scroll");
    scroll.tabIndex = 0;
    scroll.setAttribute("role", "group");
    scroll.setAttribute("aria-label", "Timeline. Space plays, S splits, Delete removes a clip, arrow keys move.");
    const inner = make("div", "tl-inner");
    const canvas = make("canvas", "tl-canvas");
    canvas.setAttribute("aria-hidden", "true");
    const clips = make("div", "tl-clips");
    const playhead = make("div", "tl-playhead");
    inner.append(canvas, clips, playhead);
    scroll.append(inner);

    let zoom = 1, peaks = null, selected = null, drag = null;
    const pieces = () => Cuts.of(job);
    const editable = () => job.status !== "running";

    /* A time inside the chosen clip, so that it stays chosen while others change. */
    const chosen = () => {
      if (selected != null) return Cuts.indexAt(pieces(), selected);
      return pieces().findIndex((p) => p.keep);
    };
    const inside = (p) => p.start + Math.min(0.02, (Cuts.endOf(p) - p.start) / 2);
    const nearest = (step) => { // the clip under the playhead, or the next one that way
      let i = Cuts.indexAt(pieces(), media.currentTime);
      while (pieces()[i] && !pieces()[i].keep) i += step;
      return pieces()[i] ? i : -1;
    };

    /* ---- changes ---- */

    function apply(next, { remember = true } = {}) {
      if (!next || !editable()) return;
      const tidy = Cuts.tidy(next);
      if (JSON.stringify(tidy) === JSON.stringify(job.pieces || null)) { refresh(); return; }
      if (remember) Lines.remember(job);
      job.pieces = tidy;
      changed();
    }
    function changed() {
      Lines.followCuts(job);
      if (job.status === "error") { // try again with the new clips
        job.status = "queued";
        job.els.status.classList.remove("err");
        setJobStatus(job, "Queued");
        updateControls();
      }
      player.redrawn();
      saveJob(job);
    }

    function split() {
      const next = Cuts.split(pieces(), media.currentTime, length());
      tell(next ? "" : "To split, first move the playhead inside a clip, away from its edges.");
      if (!next) return;
      selected = Math.round(media.currentTime * 10) / 10 + 0.02;
      apply(next);
    }
    function removeOrRestore() {
      const i = chosen();
      const next = pieces().map((p, n) => (n === i ? { ...p, keep: !p.keep } : p));
      if (!next.some((p) => p.keep)) { tell("At least one clip has to stay."); return; }
      tell("");
      apply(next);
    }
    function edgeHere(side) {
      const i = nearest(side === "start" ? 1 : -1);
      if (i < 0) { tell("There is no clip there to trim."); return; }
      tell("");
      const next = Cuts.moveEdge(pieces(), i, side, media.currentTime, length());
      selected = media.currentTime + (side === "start" ? 0.1 : -0.1);
      apply(next);
    }
    function history(step) {
      if (!editable() || !step(job)) return;
      tell("");
      changed();
    }

    /* ---- buttons ---- */

    const splitBtn = button("Split", "Split the clip at the playhead (Alt+S, or S on the timeline)", split);
    const removeBtn = button("Remove clip", "Leave the chosen clip out (Delete on the timeline)", removeOrRestore);
    const startBtn = button("Trim start", "Start the clip at the playhead", () => edgeHere("start"));
    const endBtn = button("Trim end", "End the clip at the playhead", () => edgeHere("end"));
    const undoBtn = button("Undo", "Undo (Ctrl+Z)", () => history(Lines.undo));
    const redoBtn = button("Redo", "Redo (Ctrl+Y)", () => history(Lines.redo));
    const wholeBtn = button("Use whole recording", "Bring back everything that was cut", () => apply([{ start: 0, end: null, keep: true }]));
    const againBtn = button("Transcribe again", "Make a new transcript with the model chosen above", () => transcribeAgain(job));
    againBtn.classList.add("again-btn");
    const outBtn = button("−", "Zoom out", () => setZoom(zoom / 2));
    const inBtn = button("+", "Zoom in", () => setZoom(zoom * 2));
    const fitBtn = button("Fit", "Show the whole recording", () => setZoom(1));
    outBtn.setAttribute("aria-label", "Zoom out");
    inBtn.setAttribute("aria-label", "Zoom in");
    const zoomBox = make("span", "tl-zoom");
    zoomBox.append(make("span", "", "Zoom"), outBtn, inBtn, fitBtn);
    const tools = make("div", "replay-bar");
    tools.append(splitBtn, startBtn, endBtn, removeBtn, undoBtn, redoBtn, wholeBtn, againBtn, zoomBox);

    const timeBox = (label, side) => {
      const wrap = make("label", "replay-option", label + " ");
      const input = make("input", "trim-time");
      input.type = "text";
      input.spellcheck = false;
      input.title = "Minutes and seconds, such as 1:23.4";
      input.addEventListener("change", () => {
        const t = parseTime(input.value), i = chosen();
        const toEnd = side === "end" && !input.value.trim();
        if ((t == null && !toEnd) || !pieces()[i].keep) { refresh(); return; }
        const next = Cuts.moveEdge(pieces(), i, side, toEnd ? null : t, length());
        selected = null;
        const clip = next.filter((p) => p.keep)[pieces().slice(0, i).filter((p) => p.keep).length];
        selected = inside(clip);
        apply(next);
      });
      wrap.append(input);
      return [wrap, input];
    };
    const [startWrap, startTime] = timeBox("Start", "start");
    const [endWrap, endTime] = timeBox("End", "end");
    endTime.placeholder = "end";
    const hearBtn = button("Play clip", "Play only the chosen clip", () => {
      const p = pieces()[chosen()];
      player.playPart(p.start, p.end ?? length() ?? Infinity, p.keep);
    });
    const which = make("span", "tl-which");
    const total = make("span", "tl-total");
    const info = make("div", "replay-bar tl-info");
    info.append(which, startWrap, endWrap, hearBtn, total);
    const message = make("p", "tl-message hidden");
    message.setAttribute("role", "status");
    const tell = (text) => { message.textContent = text; message.classList.toggle("hidden", !text); };
    const again = make("p", "tl-message hidden",
      "You brought back sound that this transcript doesn’t cover. Press Transcribe again to include it.");
    box.append(tools, scroll, info, message, again);

    /* ---- drawing ---- */

    const width = () => scroll.clientWidth * zoom;
    const x = (time) => `${(time / length()) * 100}%`;
    const timeOf = (e) => {
      const { left, width: w } = inner.getBoundingClientRect();
      return Cuts.clamp((e.clientX - left) / w, 0, 1) * length();
    };

    function setZoom(to) {
      if (!length()) return;
      const most = Math.max(1, (length() * MOST_PX) / Math.max(1, scroll.clientWidth));
      zoom = Cuts.clamp(to, 1, most);
      inner.style.width = `${zoom * 100}%`;
      scroll.scrollLeft = (media.currentTime / length()) * width() - scroll.clientWidth / 2;
      outBtn.disabled = fitBtn.disabled = zoom <= 1;
      inBtn.disabled = zoom >= most;
      draw();
    }

    let drawing = false;
    function draw() {
      if (drawing) return;
      drawing = true;
      requestAnimationFrame(() => { drawing = false; paint(); });
    }
    function paint() {
      const most = length(), w = scroll.clientWidth, h = scroll.clientHeight;
      if (!most || !w) return;
      const dense = window.devicePixelRatio || 1;
      canvas.width = w * dense;
      canvas.height = h * dense;
      canvas.style.width = w + "px";
      canvas.style.height = h + "px";
      const c = canvas.getContext("2d");
      c.scale(dense, dense);
      const look = getComputedStyle(box);
      const perSecond = width() / most, left = scroll.scrollLeft;
      // The ruler
      c.fillStyle = c.strokeStyle = look.getPropertyValue("--muted");
      c.font = "11px " + look.fontFamily;
      const step = STEPS.find((s) => s * perSecond >= 64) || STEPS[STEPS.length - 1];
      for (let t = Math.floor(left / perSecond / step) * step; t * perSecond - left < w && t <= most; t += step) {
        const px = Math.round(t * perSecond - left);
        c.fillRect(px, RULER - 6, 1, 6);
        c.fillText(step < 1 ? fmtTime(t) : fmtTime(t).slice(0, -2), px + 4, RULER - 7);
      }
      // The sound
      if (!peaks) return;
      c.fillStyle = look.getPropertyValue("--teal");
      const middle = RULER + (h - RULER) / 2, tall = (h - RULER) * 0.86;
      for (let px = 0; px < w; px += 3) {
        const from = Math.floor(((left + px) / perSecond) * PEAKS);
        const to = Math.max(from + 1, Math.floor(((left + px + 3) / perSecond) * PEAKS));
        let top = 0;
        for (let i = from; i < to && i < peaks.length; i++) top = Math.max(top, peaks[i]);
        const size = Math.max(1.5, top * tall);
        c.fillRect(px, middle - size / 2, 2, size);
      }
    }

    function refresh() {
      const most = length(), all = pieces(), mine = chosen(), can = editable();
      const clipCount = all.filter((p) => p.keep).length;
      scroll.classList.toggle("hidden", !most);
      zoomBox.classList.toggle("hidden", !most);
      clips.replaceChildren(...(!most ? [] : all.map((p, i) => {
        const el = make("div", "tl-clip" + (p.keep ? "" : " out") + (i === mine ? " chosen" : ""));
        el.style.left = x(p.start);
        el.style.width = x((p.end ?? most) - p.start);
        el.dataset.i = i;
        if (p.keep && can) {
          for (const side of ["start", "end"]) {
            const edge = make("div", `tl-edge ${side}`);
            edge.dataset.side = side;
            el.append(edge);
          }
        }
        return el;
      })));
      const p = all[mine];
      const number = all.slice(0, mine + 1).filter((q) => q.keep).length;
      which.textContent = p.keep ? `Clip ${number} of ${clipCount}` : "Removed clip";
      startTime.value = fmtTime(p.start);
      endTime.value = p.end == null ? (most ? fmtTime(most) : "") : fmtTime(p.end);
      startTime.disabled = endTime.disabled = !can || !p.keep;
      hearBtn.textContent = p.keep ? "Play clip" : "Play removed clip";
      removeBtn.textContent = p.keep ? "Remove clip" : "Restore clip";
      removeBtn.disabled = !can || (p.keep && clipCount === 1);
      for (const b of [splitBtn, startBtn, endBtn]) b.disabled = !can || !!media.error;
      hearBtn.disabled = !!media.error;
      undoBtn.disabled = !can || !(job.past && job.past.length);
      redoBtn.disabled = !can || !(job.future && job.future.length);
      wholeBtn.classList.toggle("hidden", !job.pieces);
      wholeBtn.disabled = !can;
      againBtn.classList.toggle("hidden", job.status !== "done");
      againBtn.disabled = running;
      again.classList.toggle("hidden", job.status !== "done" || !Cuts.unheard(job));
      total.textContent = !job.pieces ? "" : most
        ? `Keeping ${fmtTime(Cuts.keptBefore(job, most))} of ${fmtTime(most)}`
        : `Keeping ${Cuts.kept(job).map(Cuts.span).join(", ")}`;
      moved();
      draw();
    }

    function moved(follow = false) {
      const most = length();
      if (!most) return;
      playhead.style.left = x(Math.min(media.currentTime, most));
      if (!follow || zoom <= 1 || drag) return;
      const px = (media.currentTime / most) * width() - scroll.scrollLeft;
      if (px < 0 || px > scroll.clientWidth - 24) scroll.scrollLeft += px - 40;
    }

    /* ---- pointer and keys ---- */

    function seek(time) { media.currentTime = time; moved(); }

    inner.addEventListener("pointerdown", (e) => {
      if (e.button || !length()) return;
      const clip = e.target.closest(".tl-clip"), side = e.target.dataset.side;
      const ruler = e.clientY - inner.getBoundingClientRect().top < RULER;
      if (clip && !ruler) {
        const i = Number(clip.dataset.i);
        selected = inside(pieces()[i]);
        if (side) {
          media.pause();
          const order = pieces().slice(0, i).filter((p) => p.keep).length;
          drag = { side, i, order, from: pieces(), moved: false };
          // The edge stays under the pointer where it was picked up.
          drag.offset = (side === "start" ? pieces()[i].start : pieces()[i].end ?? length()) - timeOf(e);
        }
      }
      if (!side || ruler) { drag = { scrub: ruler || e.pointerType === "mouse" }; seek(timeOf(e)); }
      tell("");
      if (drag.scrub || drag.side) inner.setPointerCapture(e.pointerId);
      scroll.focus({ preventScroll: true });
      refresh();
    });
    inner.addEventListener("pointermove", (e) => {
      if (!drag) return;
      if (drag.scrub) { seek(timeOf(e)); return; }
      if (!drag.side) return;
      const next = Cuts.moveEdge(drag.from, drag.i, drag.side, timeOf(e) + drag.offset, length());
      if (!drag.moved) { Lines.remember(job); drag.moved = true; }
      job.pieces = Cuts.tidy(next);
      const clip = Cuts.of(job).filter((p) => p.keep)[drag.order];
      selected = inside(clip);
      refresh();
      seek(drag.side === "start" ? clip.start : clip.end ?? length());
    });
    const drop = () => {
      const was = drag;
      drag = null;
      if (was && was.moved) changed();
    };
    inner.addEventListener("pointerup", drop);
    inner.addEventListener("pointercancel", drop);

    scroll.addEventListener("scroll", draw, { passive: true });
    scroll.addEventListener("wheel", (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      setZoom(zoom * (e.deltaY < 0 ? 1.3 : 1 / 1.3));
    }, { passive: false });
    scroll.addEventListener("keydown", (e) => {
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      const act = {
        Space: player.toggle, KeyS: split, Delete: removeOrRestore, Backspace: removeOrRestore,
        ArrowLeft: () => seek(Math.max(0, media.currentTime - (e.shiftKey ? 0.1 : 1))),
        ArrowRight: () => seek(Math.min(length(), media.currentTime + (e.shiftKey ? 0.1 : 1))),
        Home: () => seek(0), End: () => seek(length()),
      }[e.code];
      if (!act) return;
      e.preventDefault();
      act();
    });

    /* ---- the sound, read once the card is in sight ---- */

    let seen = false, asked = false;
    async function readSound() {
      const blob = jobBlob(job);
      if (!seen || asked || !length() || length() > WAVE_MAX_S || blob.size > WAVE_MAX_MB * 1024 * 1024) return;
      asked = true;
      try { peaks = await readPeaks(blob); draw(); } catch { /* the plain timeline still works */ }
    }
    new IntersectionObserver((entries, watcher) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      watcher.disconnect();
      seen = true;
      readSound();
    }).observe(box);
    new ResizeObserver(draw).observe(scroll);
    new MutationObserver(draw).observe(document.documentElement, { attributeFilter: ["data-theme"] });

    return { box, refresh, moved, split, history, ready: () => { refresh(); setZoom(zoom); readSound(); } };
  }

  return { build };
})();
