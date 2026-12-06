"use strict";
// TTS for the chat page. Reads the current text selection — preferring the chat
// (right) pane, best-effort on the PDF (left) iframe — else the latest agent
// message. Google translate_tts primary, browser speechSynthesis fallback.
// Adapted from the gtts.html reference.
(function () {
  const btn = document.getElementById("tts-btn");
  const langSel = document.getElementById("tts-lang");
  if (!btn) return;

  let isPlaying = false;
  let chunks = [];
  let idx = 0;
  let audio = null;

  // Google engine only — pure browser HTTP, nothing server-side.
  const langMap = {
    "en": "en", "zh-CN": "zh-CN", "yue": "yue",
    "ja": "ja", "ko": "ko", "fr": "fr", "es": "es",
  };

  // CJK ideographs only (NOT CJK punctuation 　-〿 or fullwidth ＀-￯).
  const CJK = /[一-鿿㐀-䶿]/;

  // Resolve the Google lang for a chunk. "auto" -> zh-CN if any Chinese char, else en.
  function langFor(chunk) {
    const choice = langSel ? langSel.value : "auto";
    if (choice !== "auto") return langMap[choice] || "en";
    return CJK.test(chunk) ? "zh-CN" : "en";
  }

  function splitText(text, maxLength = 180) {
    const chunks = [];
    let cur = "";
    const sentences = text.match(/[^,.;!?，。；！？\r\n]+[,.;!?，。；！？\r\n]*/g) || [text];
    for (let s of sentences) {
      if ((cur + s).length > maxLength) {
        if (cur.trim()) { chunks.push(cur.trim()); cur = ""; }
        while (s.length > maxLength) { chunks.push(s.substring(0, maxLength).trim()); s = s.substring(maxLength); }
        cur = s;
      } else { cur += s; }
    }
    if (cur.trim()) chunks.push(cur.trim());
    return chunks;
  }

  // What to read: right-side (chat) selection first; if nothing is selected,
  // read the clipboard (so the user can select+copy from the left PDF, then play).
  async function getText() {
    const sel = (window.getSelection() || "").toString().trim();
    if (sel) return sel;
    try {
      if (navigator.clipboard && navigator.clipboard.readText) {
        const clip = (await navigator.clipboard.readText()).trim();
        if (clip) return clip;
      }
    } catch (e) { /* clipboard permission denied / unavailable */ }
    return "";
  }

  function playNext() {
    if (!isPlaying) return;
    if (idx >= chunks.length) { stop(); return; }
    const chunk = chunks[idx];
    const lang = langFor(chunk);
    btn.textContent = `Stop (${idx + 1}/${chunks.length})`;
    // load from our own origin (server proxies Google TTS) to avoid the consent
    // redirect the browser hits when calling translate.google.com directly.
    const url = `/tts?tl=${encodeURIComponent(lang)}&q=${encodeURIComponent(chunk)}`;
    if (audio) audio.pause();
    audio = new Audio(url);
    audio.onended = () => { idx++; playNext(); };          // advance when a chunk finishes
    audio.onerror = () => {
      console.error("[tts] audio load failed for chunk", idx + 1, audio.error, url);
      flash("TTS blocked — see console");
      idx++; playNext();                                    // skip a failed chunk, keep going
    };
    audio.play().catch((e) => {
      console.error("[tts] play() rejected", e);
      flash("TTS blocked — see console");
      idx++; playNext();
    });
  }

  function flash(msg) {
    const prev = btn.textContent;
    btn.textContent = msg;
    setTimeout(() => { if (!isPlaying) btn.textContent = "Read"; }, 2500);
  }

  async function start() {
    const text = await getText();
    if (!text) { btn.textContent = "Select text"; setTimeout(() => { btn.textContent = "Read"; }, 1500); return; }
    chunks = splitText(text);
    if (!chunks.length) return;
    isPlaying = true; idx = 0;
    btn.classList.add("playing");
    playNext();
  }

  function stop() {
    isPlaying = false;
    if (audio) { audio.pause(); audio = null; }
    btn.textContent = "Read"; btn.classList.remove("playing");
  }

  btn.addEventListener("click", () => { if (isPlaying) stop(); else start(); });
})();
