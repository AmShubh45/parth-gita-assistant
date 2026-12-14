function wavFrom(chunks, rate) {
  const count = chunks.reduce((total, chunk) => total + chunk.length, 0);
  const buffer = new ArrayBuffer(44 + count * 2);
  const header = new DataView(buffer);
  const label = (offset, value) => new Uint8Array(buffer, offset, value.length).set(new TextEncoder().encode(value));
  label(0, "RIFF");
  header.setUint32(4, 36 + count * 2, true);
  label(8, "WAVEfmt ");
  header.setUint32(16, 16, true);
  header.setUint16(20, 1, true);
  header.setUint16(22, 1, true);
  header.setUint32(24, rate, true);
  header.setUint32(28, rate * 2, true);
  header.setUint16(32, 2, true);
  header.setUint16(34, 16, true);
  label(36, "data");
  header.setUint32(40, count * 2, true);
  const samples = new Int16Array(buffer, 44);
  let offset = 0;
  for (const chunk of chunks) {
    samples.set(chunk, offset);
    offset += chunk.length;
  }
  return buffer;
}

// Detect a sustained quiet interval after actual voice energy, never on initial silence.
export function pauseDetector() {
  let loud = 0, quiet = 0, peak = 0;
  return samples => {
    let sum = 0;
    for (const x of samples) sum += x * x;
    const rms = Math.sqrt(sum / samples.length) / 32768;
    peak = Math.max(rms, peak * .995);
    if (rms > Math.max(.012, Math.min(.04, peak * .12))) {
      loud += samples.length;
      quiet = 0;
    } else {
      quiet += samples.length;
      if (quiet > 8000 && loud < 4800) loud = 0;
    }
    return loud >= 4800 && quiet >= 22400;
  };
}

export async function capture(signal, finish, automatic = false) {
  const paused = pauseDetector();
  const context = new AudioContext();
  const chunks = [];
  let stream;
  let timer;
  let node;
  let captured = 0;
  function release() {
    clearTimeout(timer);
    if (node) node.port.onmessage = null;
    stream?.getTracks().forEach(track => track.stop());
    if (context.state !== "closed") context.close();
  }
  signal.addEventListener("abort", release, { once: true });
  try {
    await context.resume();
    signal.throwIfAborted();
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    signal.throwIfAborted();
    await context.audioWorklet.addModule("/static/capture.worklet.js");
    signal.throwIfAborted();
    node = new AudioWorkletNode(context, "parth-capture");
    node.port.onmessage = event => {
      if (signal.aborted) return;
      const samples = new Int16Array(event.data.pcm).subarray(0, 480000 - captured);
      captured += samples.length;
      chunks.push(samples);
      if (captured >= 480000 || (automatic && paused(samples))) finish();
    };
    context.createMediaStreamSource(stream).connect(node).connect(context.destination);
    timer = setTimeout(finish, 30000);
    return () => {
      release();
      if (captured < 4000) return null;
      const bytes = new Uint8Array(wavFrom(chunks, 16000));
      let binary = "";
      for (let i = 0; i < bytes.length; i += 8192) {
        binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
      }
      return btoa(binary);
    };
  } catch (error) {
    release();
    throw error;
  }
}

export async function play(item, lang, signal, ended, ready) {
  const audio = new Audio();
  let src;
  signal.addEventListener("abort", () => {
    audio.pause();
    if (src) URL.revokeObjectURL(src);
    window.speechSynthesis?.cancel();
  }, { once: true });
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 45000);
  signal.addEventListener("abort", () => controller.abort(), { once: true });
  let response, blob;
  try {
    response = await fetch("/api/speak", {
      method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...item, lang })
    });
    if (!response.ok) throw new Error("Audio unavailable");
    if (response.status !== 204) blob = await response.blob();
  } finally {
    clearTimeout(timer);
  }
  if (response.status === 204) {
    const utterance = new SpeechSynthesisUtterance(item.text);
    utterance.lang = lang === "hi" ? "hi-IN" : "en-IN";
    utterance.onend = () => ended();
    utterance.onerror = () => ended("Audio unavailable. Read the response below.");
    signal.throwIfAborted();
    ready(window.speechSynthesis);
    speechSynthesis.speak(utterance);
    return;
  }

  signal.throwIfAborted();
  src = URL.createObjectURL(blob);
  audio.src = src;
  audio.onended = () => ended();
  audio.onerror = () => ended("Could not play audio.");
  await audio.play();
  ready(audio);
}

// Optional browser transcription for a local preview without Gemini credentials.
export function dictate(Recognition, signal, lang, review, finish) {
  const recognizer = new Recognition();
  recognizer.lang = lang === "hi" || lang === "hinglish" ? "hi-IN" : "en-IN";
  let transcript = "";
  recognizer.onresult = event => {
    transcript = event.results[0][0].transcript.trim().slice(0, 2000);
  };
  recognizer.onerror = event => {
    if (signal.aborted) return;
    review({ error: event.error === "not-allowed" ? "Microphone access denied. Check permissions or type below." :
      "Couldn’t hear you. Try again or type." });
  };
  recognizer.onend = () => {
    if (!signal.aborted) review({ transcript });
  };
  recognizer.start();
  const timer = setTimeout(finish, 30000);
  signal.addEventListener("abort", () => {
    clearTimeout(timer);
    recognizer.abort();
  }, { once: true });
  return () => recognizer.stop();
}
