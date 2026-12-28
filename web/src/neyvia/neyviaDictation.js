export const DICTATION_ERRORS = {
  "not-allowed": "Microphone access was denied. Allow the microphone in your browser’s site settings, then try again.",
  "service-not-allowed": "This browser cannot use its speech service. Open this app in Chrome, or use Windows dictation (Win + H) in the message field.",
  "audio-capture": "No microphone is available. Connect one and check your system input settings.",
  "network": "The speech service could not connect. Check your connection and try again.",
  "no-speech": "No speech was detected. Try again when you are ready.",
  "language-not-supported": "This speech service does not support the selected language. Choose another language.",
};

// One capture per click. Final segments are committed once; interim text is preview only.
export function createDictation(Recognition, { language, onText, onInterim, onState, checkAllowed }) {
  if (!checkAllowed) throw new Error("Browser speech needs a checked Local-only policy.");
  checkAllowed();
  if (!Recognition) throw new Error("Speech recognition is unavailable in this browser. Open this app in Chrome, or focus the message field and press Win + H on Windows.");
  const recognition = new Recognition();
  let disposed = false;
  let ended = false, stopping = false, stopTimer;
  const finish = state => {
    if (disposed || ended) return;
    ended = true;
    clearTimeout(stopTimer);
    onState(state);
  };
  const abort = () => {
    try { recognition.abort(); } catch { /* an interrupted device is already gone */ }
  };
  const interrupted = () => {
    if (disposed || ended) return;
    finish({ status: "error", message: "Dictation was interrupted." });
    abort();
  };
  const committed = new Set();
  recognition.lang = language;
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.onstart = () => !disposed && !ended && !stopping && onState({ status: "listening", message: "Listening… speak, then select Stop." });
  recognition.onresult = event => {
    if (disposed || ended) return;
    const interim = [];
    for (let index = event.resultIndex; index < event.results.length; index++) {
      const result = event.results[index];
      const text = String(result[0]?.transcript || "").trim();
      if (result.isFinal && !committed.has(index)) {
        committed.add(index);
        if (text) onText(text);
      } else if (!result.isFinal && text) interim.push(text);
    }
    onInterim?.(interim.join(" "));
    if (!stopping) onState({ status: "listening", message: interim.join(" ") || "Listening… speak, then select Stop." });
  };
  recognition.onerror = event => {
    finish({ status: "error", message: DICTATION_ERRORS[event.error] || "Dictation stopped unexpectedly. Try again." });
  };
  recognition.onend = () => finish({ status: "idle", message: committed.size ? "Dictation added to your draft. Review it before sending." : "Dictation ended. No text was added." });
  return {
    start() { checkAllowed(); onState({ status: "starting", message: "Starting microphone… allow access if prompted." }); recognition.start(); },
    stop() {
      if (disposed || ended || stopping) return;
      stopping = true;
      // Some engines return a final correction after stop. If end never arrives,
      // the caller's error path hands the words already heard back to the draft.
      stopTimer = setTimeout(interrupted, 3000);
      try { recognition.stop(); } catch { interrupted(); }
    },
    dispose() {
      disposed = true;
      clearTimeout(stopTimer);
      recognition.onstart = recognition.onresult = recognition.onerror = recognition.onend = null;
      if (!ended) abort();
    },
  };
}
