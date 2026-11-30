import * as api from "./api.js";
import { MicRecorder, VoicePlayer } from "./audio.js";

const BUSY_PHASES = new Set(["loading_sample", "listening", "transcribing", "thinking", "speaking"]);
const CANCELLABLE_PHASES = new Set(["loading_sample", "transcribing", "thinking", "speaking"]);
const MIC_LOCKED_PHASES = new Set(["loading_sample", "transcribing", "thinking"]);

const state = {
  view: "overview",
  health: null,
  books: [],
  samples: [],
  selectedBookId: null,
  manifest: null,
  cursorChunkIndex: null,
  highlightedChunkIds: [],
  lore: [],
  showTimings: false,
  voicePhase: "idle",
  voiceAbort: null,
  bookAbort: null,
  bookReqSeq: 0,
  ttsAbort: null,
  lastReply: "",
};

const el = (id) => document.getElementById(id);

const STATUS_TEXT = {
  idle: "Hold Space or press mic to speak",
  loading_sample: "Loading sample clip…",
  listening: "Listening — release when done",
  transcribing: "Transcribing speech…",
  thinking: "Searching document…",
  speaking: "Speaking reply…",
  done: "Answer ready",
  error: "Request failed",
};

// Lightweight Web Audio bar visualizer tied to active mic or playback stream.
const wave = (() => {
  let rafId = null;
  let analyser = null;
  let micCtx = null;
  let micSource = null;
  let bins = null;
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function drawStatic(level = 0.08, color = "#8c8378") {
    const canvas = el("voice-wave");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const { width, height } = canvas;
    ctx.clearRect(0, 0, width, height);
    const count = 24;
    const step = width / count;
    const mid = height / 2;
    ctx.fillStyle = color;
    for (let i = 0; i < count; i += 1) {
      const h = Math.max(2, Math.round(height * level));
      ctx.fillRect(Math.round(i * step + 2), Math.round(mid - h / 2), 3, h);
    }
  }

  function tick(color) {
    const canvas = el("voice-wave");
    if (!canvas || !analyser) {
      stop();
      return;
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    analyser.getByteFrequencyData(bins);
    const { width, height } = canvas;
    ctx.clearRect(0, 0, width, height);
    const count = Math.min(24, bins.length);
    const step = width / count;
    const mid = height / 2;
    ctx.fillStyle = color;
    for (let i = 0; i < count; i += 1) {
      const ratio = reducedMotion ? 0.25 : Math.max(0.1, bins[i] / 255);
      const h = Math.max(3, Math.round(height * ratio));
      ctx.fillRect(Math.round(i * step + 2), Math.round(mid - h / 2), 3, h);
    }
    rafId = window.requestAnimationFrame(() => tick(color));
  }

  function attachAnalyser(node, color) {
    if (!node) {
      drawStatic(0.28, color);
      return;
    }
    analyser = node;
    bins = new Uint8Array(analyser.frequencyBinCount);
    tick(color);
  }

  function startFromAnalyser(node, color = "#b84a1b") {
    stop();
    attachAnalyser(node, color);
  }

  function startFromStream(stream) {
    stop();
    try {
      micCtx = new AudioContext();
      micSource = micCtx.createMediaStreamSource(stream);
      const node = micCtx.createAnalyser();
      node.fftSize = 64;
      node.smoothingTimeConstant = 0.72;
      micSource.connect(node);
      // Skip calling startFromAnalyser() here because its stop() would close micCtx.
      attachAnalyser(node, "#9e2a1f");
    } catch {
      drawStatic(0.4, "#9e2a1f");
    }
  }

  function stop() {
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
    try {
      micSource?.disconnect();
    } catch {
      // Ignore disconnect errors.
    }
    micSource = null;
    if (micCtx) {
      void micCtx.close().catch(() => undefined);
      micCtx = null;
    }
    analyser = null;
    bins = null;
    drawStatic(0.08, "#8c8378");
  }

  return { startFromAnalyser, startFromStream, stop, drawStatic };
})();

const player = new VoicePlayer({
  onPlayStart: (node) => wave.startFromAnalyser(node, "#1f633e"),
  onPlayEnd: () => {
    if (state.voicePhase !== "listening") wave.stop();
  },
});

function setActiveView(view, updateHash = true) {
  state.view = view === "workspace" ? "workspace" : "overview";
  const inWorkspace = state.view === "workspace";
  el("overview-view").hidden = inWorkspace;
  el("workspace-view").hidden = !inWorkspace;
  el("nav-overview-btn").setAttribute("aria-current", inWorkspace ? "false" : "page");
  el("nav-workspace-btn").setAttribute("aria-current", inWorkspace ? "page" : "false");
  if (updateHash) {
    const nextHash = inWorkspace ? "#workspace" : "#overview";
    if (window.location.hash !== nextHash) {
      history.replaceState(null, "", nextHash);
    }
  }
  if (inWorkspace) {
    wave.drawStatic(0.08, "#8c8378");
  }
}

function recentHistory() {
  return state.lore
    .slice(0, 2)
    .reverse()
    .map(({ question, answer }) => ({ question, answer }));
}

function setAlert(id, message) {
  const box = el(id);
  if (!message) {
    box.hidden = true;
    box.textContent = "";
    return;
  }
  box.textContent = message;
  box.hidden = false;
}

function showTurnContainer(hasResult) {
  el("turn-empty").hidden = hasResult;
  el("turn-result").hidden = !hasResult;
}

function updateStatusPill(errorMsg = "") {
  const pill = el("status-pill");
  const label = el("status-pill-text");
  if (errorMsg) {
    pill.className = "pill pill-danger";
    label.textContent = "Backend offline";
    return;
  }
  if (!state.health) {
    pill.className = "pill pill-warn";
    label.textContent = "Connecting…";
    return;
  }
  const live = state.health.mode === "live";
  pill.className = `pill ${live ? "pill-safe" : "pill-warn"}`;
  label.textContent = live ? "Sarvam AI Live" : "Offline Local AI";
  el("voice-provider-label").textContent = live
    ? "Sarvam STT · LLM · TTS"
    : "Offline Shruti STT · Tiny ONNX TTS";
}

function updateVoiceUI() {
  const micBtn = el("mic-btn");
  const ready = Boolean(state.health?.ready && state.manifest);
  const phase = state.voicePhase;
  micBtn.disabled = !ready || MIC_LOCKED_PHASES.has(phase);

  micBtn.dataset.phase =
    phase === "listening" ? "listening" : phase === "speaking" ? "speaking" : "idle";
  el("mic-icon-mic").hidden = phase === "listening" || phase === "speaking";
  el("mic-icon-stop").hidden = phase !== "listening";
  el("mic-icon-speaker").hidden = phase !== "speaking";
  el("voice-heading").textContent = STATUS_TEXT[phase] || STATUS_TEXT.idle;

  el("voice-cancel-btn").hidden = !CANCELLABLE_PHASES.has(phase);
  const disableSamples = !ready || BUSY_PHASES.has(phase);
  for (const btn of document.querySelectorAll(".sample-btn")) {
    btn.disabled = disableSamples;
  }
}

function updateGateUI() {
  const pill = el("gate-pill");
  const resetBtn = el("gate-reset-btn");
  const controls = el("gate-controls");
  const slider = el("gate-slider");
  const sliderLabel = el("gate-slider-label");
  const chapterSelect = el("gate-chapter-select");
  const chunks = state.manifest?.chunks || [];
  const total = chunks.length;

  controls.hidden = total <= 1;
  if (total === 0) {
    pill.className = "pill pill-safe";
    pill.textContent = "Context gate: Full document";
    resetBtn.hidden = true;
    return;
  }

  const unlocked =
    state.cursorChunkIndex === null
      ? total
      : chunks.filter((c) => (c.chunk_index ?? 0) <= state.cursorChunkIndex).length;
  const blocked = Math.max(0, total - unlocked);

  slider.min = "1";
  slider.max = String(total);
  slider.value = String(Math.max(1, unlocked));
  sliderLabel.textContent = `${unlocked} / ${total}`;

  if (state.cursorChunkIndex === null) {
    pill.className = "pill pill-safe";
    pill.textContent = "Context gate: Full document";
    resetBtn.hidden = true;
    chapterSelect.value = "";
    return;
  }

  pill.className = "pill pill-gate";
  pill.textContent = `Temporal Gate: Sections 1–${unlocked} (${blocked} locked)`;
  resetBtn.hidden = false;

  if (!chapterSelect.hidden) {
    const matchOpt = Array.from(chapterSelect.options).find(
      (opt) => opt.value !== "" && Number(opt.value) === state.cursorChunkIndex,
    );
    chapterSelect.value = matchOpt ? matchOpt.value : "";
  }
}

function renderChapterGateOptions() {
  const chapterSelect = el("gate-chapter-select");
  chapterSelect.replaceChildren();
  const chapters = state.manifest?.chapters || [];
  const chunks = state.manifest?.chunks || [];
  if (chapters.length <= 1 || chunks.length <= 1) {
    chapterSelect.hidden = true;
    return;
  }

  const lastChunkByChapter = new Map();
  chunks.forEach((chunk, index) => {
    if (chunk.chapter != null) {
      lastChunkByChapter.set(chunk.chapter, chunk.chunk_index ?? index);
    }
  });

  const allOpt = document.createElement("option");
  allOpt.value = "";
  chapterSelect.appendChild(allOpt);

  for (const ch of chapters) {
    const lastIdx = lastChunkByChapter.get(ch.id);
    if (lastIdx == null) continue;
    const opt = document.createElement("option");
    opt.value = String(lastIdx);
    opt.textContent = `Gate after: ${ch.title}`;
    chapterSelect.appendChild(opt);
  }
  const sectionCount = chapterSelect.options.length - 1;
  allOpt.textContent = `All ${sectionCount} sections (Full Doc)`;
  chapterSelect.hidden = sectionCount <= 1;
}

function chunkStatusLabel(isGated, isMatch, isCursor) {
  if (isGated) return "Locked ahead";
  if (isMatch) return isCursor ? "Cursor · Grounded" : "Grounded";
  if (isCursor) return "Gate cursor";
  return "Set gate";
}

function syncGateStylesInPlace(scrollToCursor = false) {
  updateGateUI();
  const list = el("notes-list");
  const matched = new Set(state.highlightedChunkIds);
  let cursorEl = null;

  for (const article of list.children) {
    const chunkIdx = Number(article.dataset.chunkIndex);
    const chunkId = article.dataset.chunkId;
    const isGated = state.cursorChunkIndex !== null && chunkIdx > state.cursorChunkIndex;
    const isCursor = state.cursorChunkIndex !== null && chunkIdx === state.cursorChunkIndex;
    const isMatch = !isGated && matched.has(chunkId);

    article.classList.toggle("gated", isGated);
    article.classList.toggle("cursor", isCursor);
    article.classList.toggle("matched", isMatch);

    const statusSpan = article.firstElementChild?.lastElementChild;
    if (statusSpan) {
      statusSpan.textContent = chunkStatusLabel(isGated, isMatch, isCursor);
    }
    if (isCursor) cursorEl = article;
  }
  if (scrollToCursor && cursorEl) {
    cursorEl.scrollIntoView({ block: "nearest" });
  }
}

function renderNotes() {
  const list = el("notes-list");
  const badge = el("match-badge");
  list.replaceChildren();
  renderChapterGateOptions();
  updateGateUI();

  if (!state.manifest) {
    el("notes-heading").textContent = "Loading document…";
    el("notes-meta").textContent = "Active document";
    badge.hidden = true;
    return;
  }

  el("notes-heading").textContent = state.manifest.title;
  el("notes-meta").textContent = `Active document · ${state.manifest.chunks.length} sections`;

  const matched = new Set(state.highlightedChunkIds);
  if (matched.size > 0) {
    badge.textContent = `${matched.size} matched excerpt${matched.size > 1 ? "s" : ""}`;
    badge.hidden = false;
  } else {
    badge.hidden = true;
  }

  const chapters = new Map((state.manifest.chapters || []).map((c) => [c.id, c.title]));
  state.manifest.chunks.forEach((chunk, index) => {
    const chunkIdx = chunk.chunk_index ?? index;
    const isGated = state.cursorChunkIndex !== null && chunkIdx > state.cursorChunkIndex;
    const isCursor = state.cursorChunkIndex !== null && chunkIdx === state.cursorChunkIndex;
    const isMatch = !isGated && matched.has(chunk.id);

    const article = document.createElement("article");
    article.dataset.chunkIndex = String(chunkIdx);
    article.dataset.chunkId = chunk.id;
    article.className = [
      "note-chunk",
      isGated ? "gated" : "",
      isCursor ? "cursor" : "",
      isMatch ? "matched" : "",
    ]
      .filter(Boolean)
      .join(" ");
    article.tabIndex = 0;
    article.setAttribute("role", "button");
    article.setAttribute(
      "aria-label",
      isCursor
        ? `Section ${index + 1}: active context gate cursor, click to unlock all`
        : `Set temporal context gate at section ${index + 1}`,
    );

    const setCursorHere = () => {
      state.cursorChunkIndex = state.cursorChunkIndex === chunkIdx ? null : chunkIdx;
      syncGateStylesInPlace(false);
    };
    article.addEventListener("click", setCursorHere);
    article.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        setCursorHere();
      }
    });

    const head = document.createElement("div");
    head.className = "note-chunk-head";
    const titleSpan = document.createElement("span");
    const chTitle = chunk.chapter ? chapters.get(chunk.chapter) : null;
    const numLabel = String(index + 1).padStart(2, "0");
    titleSpan.textContent = `${numLabel}${chTitle ? ` · ${chTitle}` : ""}`;
    head.appendChild(titleSpan);

    const statusSpan = document.createElement("span");
    statusSpan.textContent = chunkStatusLabel(isGated, isMatch, isCursor);
    head.appendChild(statusSpan);

    const body = document.createElement("p");
    body.className = "note-chunk-body";
    body.textContent = chunk.text;

    article.append(head, body);
    list.appendChild(article);
  });
}

function renderBookSelect() {
  const select = el("note-select");
  select.replaceChildren();
  if (state.books.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "No documents available";
    select.appendChild(opt);
    select.disabled = true;
    return;
  }
  for (const book of state.books) {
    const opt = document.createElement("option");
    opt.value = book.id;
    opt.textContent = book.title;
    select.appendChild(opt);
  }
  select.value = state.selectedBookId || state.books[0].id;
  select.disabled = false;
}

function renderSamples() {
  const box = el("samples-box");
  const list = el("samples-list");
  list.replaceChildren();
  const isBundledScience = state.selectedBookId === "class10-science-ta";
  if (!isBundledScience || state.samples.length === 0) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  for (const sample of state.samples) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "sample-btn";
    btn.textContent = sample.question_ta;
    btn.addEventListener("click", () => void runSample(sample));
    list.appendChild(btn);
  }
}

function renderGroundedSources(retrieved, blockedChunks = 0) {
  const drawer = el("excerpts-block");
  const label = el("excerpts-label");
  const container = el("turn-excerpts");
  container.replaceChildren();
  const items = retrieved || [];
  for (const ex of items) {
    const p = document.createElement("p");
    p.className = "excerpt-item";
    p.textContent = ex.text;
    container.appendChild(p);
  }
  const gatedNote = blockedChunks > 0 ? ` · ${blockedChunks} locked ahead` : "";
  label.textContent = `Grounded excerpts (${items.length})${gatedNote}`;
  drawer.open = false;
  drawer.hidden = items.length === 0 && !blockedChunks;
}

function renderHistory() {
  const countBadge = el("history-count");
  countBadge.textContent = String(state.lore.length);
  countBadge.hidden = state.lore.length === 0;
  el("history-clear-btn").hidden = state.lore.length === 0;

  const list = el("history-list");
  list.replaceChildren();
  if (state.lore.length === 0) {
    const empty = document.createElement("p");
    empty.className = "hint";
    empty.textContent = "No questions asked yet.";
    list.appendChild(empty);
    return;
  }
  for (const entry of state.lore) {
    const card = document.createElement("article");
    card.className = "history-item";

    const row = document.createElement("div");
    row.className = "row-between";
    const q = document.createElement("p");
    q.className = "history-q";
    q.textContent = entry.question;

    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn btn-sm btn-danger";
    del.textContent = "Delete";
    del.addEventListener("click", async () => {
      if (!state.selectedBookId) return;
      del.disabled = true;
      setAlert("history-error", "");
      try {
        await api.deleteLoreEntry(state.selectedBookId, entry.id);
        state.lore = state.lore.filter((item) => item.id !== entry.id);
        renderHistory();
      } catch (err) {
        del.disabled = false;
        setAlert("history-error", err instanceof Error ? err.message : "Could not delete entry");
      }
    });

    const a = document.createElement("p");
    a.className = "history-a";
    a.textContent = entry.answer;

    row.append(q, del);
    card.append(row, a);
    list.appendChild(card);
  }
}

async function selectBook(bookId) {
  state.bookAbort?.abort();
  const controller = new AbortController();
  state.bookAbort = controller;
  const reqSeq = ++state.bookReqSeq;

  state.selectedBookId = bookId || null;
  state.manifest = null;
  state.cursorChunkIndex = null;
  state.lore = [];
  state.highlightedChunkIds = [];
  state.lastReply = "";
  el("turn-question").textContent = "";
  el("turn-answer").textContent = "";
  el("turn-excerpts").replaceChildren();
  el("turn-timings").textContent = "";
  showTurnContainer(false);
  setAlert("turn-error", "");
  el("text-input").disabled = !state.selectedBookId;
  el("text-submit-btn").disabled = !state.selectedBookId;
  renderSamples();
  renderNotes();
  renderHistory();
  updateVoiceUI();

  if (!bookId) return;

  try {
    const [manifest, lore] = await Promise.all([
      api.fetchBook(bookId, { signal: controller.signal }),
      api.fetchLore(bookId, { signal: controller.signal }),
    ]);
    if (reqSeq !== state.bookReqSeq || controller.signal.aborted) return;
    state.manifest = manifest;
    state.lore = lore;
    setAlert("global-error", "");
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    if (reqSeq !== state.bookReqSeq) return;
    state.manifest = null;
    setAlert("global-error", err instanceof Error ? err.message : "Could not load document");
  } finally {
    if (state.bookAbort === controller) state.bookAbort = null;
  }
  renderNotes();
  renderHistory();
  updateVoiceUI();
}

function abortVoiceTurn() {
  state.voiceAbort?.abort();
  state.voiceAbort = null;
  player.stop();
  wave.stop();
  state.voicePhase = "idle";
  updateVoiceUI();
}

async function sendVoiceAudio(blob, filename, sampleId = null, existingController = null) {
  if (!state.selectedBookId) return;
  if (!existingController) {
    state.voiceAbort?.abort();
  }
  const controller = existingController || new AbortController();
  state.voiceAbort = controller;

  setAlert("turn-error", "");
  showTurnContainer(true);
  el("question-block").hidden = true;
  el("answer-block").hidden = true;
  el("excerpts-block").hidden = true;
  el("turn-timings").hidden = true;
  state.lastReply = "";
  state.voicePhase = "transcribing";
  updateVoiceUI();

  const form = new FormData();
  form.append("audio", blob, filename);
  form.append("book_id", state.selectedBookId);
  if (state.cursorChunkIndex !== null) {
    form.append("max_chunk_index", String(state.cursorChunkIndex));
  }
  if (sampleId) form.append("sample_id", sampleId);
  const history = recentHistory();
  if (history.length > 0) form.append("history", JSON.stringify(history));

  let streamFailed = false;
  let playbackPromise = null;
  let sawDone = false;

  try {
    await api.streamVoiceQuery(
      form,
      (ev) => {
        if (controller.signal.aborted) return;
        if (ev.type === "status") {
          state.voicePhase = ev.stage === "thinking" ? "thinking" : "transcribing";
          updateVoiceUI();
        } else if (ev.type === "transcript") {
          el("turn-question").textContent = ev.text;
          el("question-block").hidden = false;
        } else if (ev.type === "context") {
          state.highlightedChunkIds = (ev.retrieved || []).map((ex) => ex.chunk_id);
          renderNotes();
          renderGroundedSources(ev.retrieved, ev.blocked_chunks);
        } else if (ev.type === "answer") {
          state.lastReply = ev.text;
          el("turn-answer").textContent = ev.text;
          el("speak-reply-label").textContent = "Replay audio";
          el("answer-block").hidden = false;
        } else if (ev.type === "audio") {
          state.voicePhase = "speaking";
          updateVoiceUI();
          playbackPromise = player.playBase64Wav(ev.wav_b64).catch(() => undefined);
        } else if (ev.type === "timings") {
          const t = el("turn-timings");
          t.textContent =
            `STT: ${ev.stt_ms} ms · Retrieval: ${ev.retrieval_ms} ms · ` +
            `LLM: ${ev.llm_first_token_ms} ms · TTS: ${ev.tts_first_sentence_ms} ms · Total: ${ev.total_ms} ms`;
          t.hidden = !state.showTimings;
        } else if (ev.type === "error") {
          streamFailed = true;
          state.voicePhase = "error";
          setAlert("turn-error", ev.message);
          updateVoiceUI();
        } else if (ev.type === "done") {
          sawDone = true;
        }
      },
      controller.signal,
    );

    if (!controller.signal.aborted && !streamFailed) {
      if (state.selectedBookId) {
        state.lore = await api.fetchLore(state.selectedBookId);
        renderHistory();
      }
      if (playbackPromise) {
        await playbackPromise;
      }
      if (!controller.signal.aborted && sawDone) {
        state.voicePhase = "done";
        updateVoiceUI();
      }
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      state.voicePhase = "idle";
    } else {
      state.voicePhase = "error";
      setAlert("turn-error", err instanceof Error ? err.message : "Voice query failed");
    }
    updateVoiceUI();
  } finally {
    if (state.voiceAbort === controller) state.voiceAbort = null;
  }
}

async function runSample(sample) {
  if (!state.selectedBookId || BUSY_PHASES.has(state.voicePhase)) return;
  state.voiceAbort?.abort();
  const controller = new AbortController();
  state.voiceAbort = controller;
  state.voicePhase = "loading_sample";
  setAlert("turn-error", "");
  updateVoiceUI();
  player.prime();

  try {
    const blob = await api.fetchSampleBlob(sample.audio_url, { signal: controller.signal });
    if (controller.signal.aborted || state.voiceAbort !== controller) return;
    await sendVoiceAudio(blob, `${sample.id}.wav`, sample.id, controller);
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      if (state.voiceAbort === controller) {
        state.voicePhase = "idle";
        updateVoiceUI();
      }
      return;
    }
    state.voicePhase = "error";
    setAlert("turn-error", err instanceof Error ? err.message : "Could not load sample audio");
    updateVoiceUI();
    if (state.voiceAbort === controller) state.voiceAbort = null;
  }
}

async function speakText(text, button, alertId) {
  if (!text) return;
  state.ttsAbort?.abort();
  const controller = new AbortController();
  state.ttsAbort = controller;
  player.stop();
  setAlert(alertId, "");
  button.disabled = true;
  try {
    const blob = await api.postTTS(text, { signal: controller.signal });
    if (controller.signal.aborted || state.ttsAbort !== controller) return;
    await player.playBlob(blob);
  } catch (err) {
    if (!(err instanceof DOMException && err.name === "AbortError")) {
      setAlert(alertId, err instanceof Error ? err.message : "Could not play audio");
    }
  } finally {
    if (state.ttsAbort === controller) state.ttsAbort = null;
    button.disabled = false;
  }
}

function isSpaceIgnoredTarget(target) {
  if (state.view !== "workspace") return true;
  if (target instanceof Element) {
    return Boolean(target.closest("input, textarea, select, button, a, dialog[open]"));
  }
  return Boolean(document.querySelector("dialog[open]"));
}

const mic = new MicRecorder({
  onStart: () => {
    player.prime();
    player.stop();
    state.voiceAbort?.abort();
    state.voiceAbort = null;
  },
  onStreamStart: (stream) => wave.startFromStream(stream),
  onStreamEnd: () => wave.stop(),
  onStateChange: (recording) => {
    if (recording) {
      state.voicePhase = "listening";
    } else if (state.voicePhase === "listening") {
      state.voicePhase = "idle";
    }
    updateVoiceUI();
  },
  onRecorded: (blob) => sendVoiceAudio(blob, "question.webm"),
  onError: (msg) => {
    state.voicePhase = "error";
    setAlert("turn-error", msg);
    updateVoiceUI();
  },
});

function openUploadDialog() {
  setAlert("upload-error", "");
  el("upload-dialog").showModal();
}

function bindEvents() {
  el("brand-home-link").addEventListener("click", (ev) => {
    ev.preventDefault();
    setActiveView("overview");
  });
  el("nav-overview-btn").addEventListener("click", () => setActiveView("overview"));
  el("nav-workspace-btn").addEventListener("click", () => setActiveView("workspace"));
  el("hero-workspace-btn").addEventListener("click", () => setActiveView("workspace"));

  el("top-upload-btn").addEventListener("click", openUploadDialog);
  el("hero-upload-btn").addEventListener("click", openUploadDialog);

  window.addEventListener("hashchange", () => {
    setActiveView(window.location.hash === "#workspace" ? "workspace" : "overview", false);
  });

  el("note-select").addEventListener("change", (ev) => {
    void selectBook(ev.target.value);
  });

  el("gate-reset-btn").addEventListener("click", () => {
    state.cursorChunkIndex = null;
    syncGateStylesInPlace(false);
  });

  el("gate-chapter-select").addEventListener("change", (ev) => {
    const raw = ev.target.value;
    state.cursorChunkIndex = raw === "" ? null : Number(raw);
    syncGateStylesInPlace(true);
  });

  el("gate-slider").addEventListener("input", (ev) => {
    const chunks = state.manifest?.chunks || [];
    if (chunks.length === 0) return;
    const pos = Math.max(1, Math.min(chunks.length, Number(ev.target.value) || chunks.length));
    state.cursorChunkIndex = pos >= chunks.length ? null : (chunks[pos - 1].chunk_index ?? pos - 1);
    syncGateStylesInPlace(true);
  });

  const micBtn = el("mic-btn");
  micBtn.addEventListener("pointerdown", (ev) => {
    if (micBtn.disabled) return;
    ev.preventDefault();
    void mic.start();
  });
  micBtn.addEventListener("pointerup", () => mic.stop());
  micBtn.addEventListener("pointerleave", () => state.voicePhase === "listening" && mic.stop());
  micBtn.addEventListener("pointercancel", () => state.voicePhase === "listening" && mic.stop());

  window.addEventListener("keydown", (ev) => {
    if (ev.code !== "Space" || ev.repeat) return;
    if (isSpaceIgnoredTarget(ev.target) || el("mic-btn").disabled) return;
    ev.preventDefault();
    void mic.start();
  });
  window.addEventListener("keyup", (ev) => {
    if (ev.code !== "Space") return;
    if (isSpaceIgnoredTarget(ev.target)) return;
    ev.preventDefault();
    mic.stop();
  });

  el("voice-cancel-btn").addEventListener("click", abortVoiceTurn);

  el("speak-reply-btn").addEventListener("click", () => {
    void speakText(state.lastReply, el("speak-reply-btn"), "turn-error");
  });

  el("timings-btn").addEventListener("click", () => {
    state.showTimings = !state.showTimings;
    el("timings-btn").setAttribute("aria-pressed", String(state.showTimings));
    el("turn-timings").hidden = !state.showTimings || !el("turn-timings").textContent;
  });

  el("text-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const input = el("text-input");
    const question = input.value.trim();
    if (!state.selectedBookId || !question) return;
    setAlert("turn-error", "");
    el("text-submit-btn").disabled = true;
    try {
      const payload = {
        book_id: state.selectedBookId,
        question,
        history: recentHistory(),
      };
      if (state.cursorChunkIndex !== null) {
        payload.max_chunk_index = state.cursorChunkIndex;
      }
      const res = await api.postQuery(payload);
      input.value = "";
      state.lastReply = res.answer;
      el("turn-question").textContent = question;
      el("question-block").hidden = false;
      el("turn-answer").textContent = res.answer;
      el("speak-reply-label").textContent = "Speak reply";
      el("answer-block").hidden = false;
      renderGroundedSources(res.context.retrieved, res.context.blocked_chunks);
      const t = el("turn-timings");
      const gateSuffix =
        res.context.blocked_chunks > 0 ? ` · Gate: ${res.context.blocked_chunks} locked` : "";
      t.textContent =
        `Retrieval ${res.timings.retrieval_ms} ms · ` +
        `LLM ${res.timings.llm_first_token_ms} ms · Total ${res.timings.total_ms} ms${gateSuffix}`;
      t.hidden = !state.showTimings;
      showTurnContainer(true);
      state.highlightedChunkIds = res.context.retrieved.map((ex) => ex.chunk_id);
      renderNotes();
      state.lore = await api.fetchLore(state.selectedBookId);
      renderHistory();
    } catch (err) {
      setAlert("turn-error", err instanceof Error ? err.message : "Could not answer");
    } finally {
      el("text-submit-btn").disabled = !state.selectedBookId;
    }
  });

  const uploadDialog = el("upload-dialog");
  el("upload-close-btn").addEventListener("click", () => uploadDialog.close());
  el("upload-cancel-btn").addEventListener("click", () => uploadDialog.close());
  el("upload-file").addEventListener("change", (ev) => {
    const file = ev.target.files?.[0];
    const titleInput = el("upload-title-input");
    if (file && !titleInput.value.trim()) {
      titleInput.value = file.name.replace(/\.[^.]+$/, "");
    }
  });
  el("upload-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const file = el("upload-file").files?.[0];
    if (!file) return;
    setAlert("upload-error", "");
    const btn = el("upload-submit-btn");
    btn.disabled = true;
    btn.textContent = "Indexing…";
    try {
      const form = new FormData();
      form.append("audio", file);
      form.append("title", el("upload-title-input").value.trim() || file.name);
      const uploaded = await api.uploadNotes(form);
      state.books = await api.fetchBooks();
      state.selectedBookId = uploaded.id;
      renderBookSelect();
      await selectBook(uploaded.id);
      el("upload-file").value = "";
      el("upload-title-input").value = "";
      uploadDialog.close();
      setActiveView("workspace");
    } catch (err) {
      setAlert("upload-error", err instanceof Error ? err.message : "Upload failed");
    } finally {
      btn.disabled = false;
      btn.textContent = "Upload & index";
    }
  });

  const historyDialog = el("history-dialog");
  el("history-btn").addEventListener("click", () => {
    setAlert("history-error", "");
    historyDialog.showModal();
  });
  el("history-close-btn").addEventListener("click", () => historyDialog.close());
  el("history-clear-btn").addEventListener("click", async () => {
    if (!state.selectedBookId) return;
    const clearBtn = el("history-clear-btn");
    clearBtn.disabled = true;
    setAlert("history-error", "");
    try {
      await api.clearLore(state.selectedBookId);
      state.lore = [];
      renderHistory();
    } catch (err) {
      setAlert("history-error", err instanceof Error ? err.message : "Could not clear history");
    } finally {
      clearBtn.disabled = false;
    }
  });
}

async function init() {
  bindEvents();
  setActiveView(window.location.hash === "#workspace" ? "workspace" : "overview", false);
  wave.drawStatic(0.08, "#8c8378");
  try {
    const [health, books, samples] = await Promise.all([
      api.fetchHealth(),
      api.fetchBooks(),
      api.fetchSamples(),
    ]);
    state.health = health;
    state.books = books;
    state.samples = samples;
    updateStatusPill();
    renderBookSelect();
    const preferred = books.find((b) => b.id === "class10-science-ta") || books[0];
    if (preferred) {
      await selectBook(preferred.id);
    } else {
      renderSamples();
      renderNotes();
      updateVoiceUI();
    }
  } catch (err) {
    updateStatusPill(err instanceof Error ? err.message : "Offline");
    setAlert("global-error", err instanceof Error ? err.message : "Backend unavailable");
  }
}

void init();
