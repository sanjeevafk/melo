async function parseJson(response) {
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      message = body.message || body.detail || body.error || message;
    } catch {
      // Ignore non-JSON error responses.
    }
    throw new Error(message);
  }
  return response.json();
}

export function fetchHealth() {
  return fetch("/api/health").then(parseJson);
}

export function fetchBooks() {
  return fetch("/api/books").then(parseJson);
}

export function fetchBook(bookId, { signal } = {}) {
  return fetch(`/api/books/${encodeURIComponent(bookId)}`, { signal }).then(parseJson);
}

export function fetchSamples() {
  return fetch("/api/samples").then(parseJson);
}

export async function fetchSampleBlob(audioUrl, { signal } = {}) {
  const response = await fetch(audioUrl, { signal });
  if (!response.ok) {
    throw new Error(`Sample audio request failed (${response.status})`);
  }
  return response.blob();
}

export function uploadNotes(form) {
  return fetch("/api/upload", { method: "POST", body: form }).then(parseJson);
}

export function postQuery(payload, { signal } = {}) {
  return fetch("/api/query", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  }).then(parseJson);
}

export async function postTTS(text, { signal } = {}) {
  const response = await fetch("/api/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
    signal,
  });
  if (!response.ok) {
    throw new Error(`TTS failed (${response.status})`);
  }
  return response.blob();
}

export function fetchLore(bookId, { signal } = {}) {
  return fetch(`/api/books/${encodeURIComponent(bookId)}/lore`, { signal }).then(parseJson);
}

export function deleteLoreEntry(bookId, entryId) {
  return fetch(`/api/books/${encodeURIComponent(bookId)}/lore/${entryId}`, {
    method: "DELETE",
  }).then(parseJson);
}

export function clearLore(bookId) {
  return fetch(`/api/books/${encodeURIComponent(bookId)}/lore`, {
    method: "DELETE",
  }).then(parseJson);
}

export async function streamVoiceQuery(form, onEvent, signal) {
  const response = await fetch("/api/voice-query", {
    method: "POST",
    body: form,
    signal,
  });
  if (!response.ok) {
    await parseJson(response);
  }
  if (!response.body) {
    throw new Error("Voice query stream is unavailable");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (trimmed) onEvent(JSON.parse(trimmed));
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) onEvent(JSON.parse(buffer.trim()));
  } finally {
    reader.releaseLock();
  }
}
