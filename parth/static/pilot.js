import { mountTalk } from "./talk.js";
import "./landscape.js";
import { capture, dictate, play } from "./audio.js";

const byId = id => document.getElementById(id);
const message = byId("message");
const status = byId("status");
const consent = byId("consent");
const feedback = byId("feedback");
const history = [];
const quick = byId("quick");
quick.checked = false;
quick.onchange = () => { byId("quickNote").hidden = !quick.checked; };
let mode = "guide";
let accepted = false;
let dictationAllowed = false;
let shareCompletion = false;
// Remove the early pilot identifier if a tester previously opted in.
try { localStorage.removeItem("parthId"); } catch { /* Storage disabled. */ }
let pending;
let request;
let playback;
let player;
let stopRecording;
let last;
let spoken = false;
let completed = false;
let offline;
let timeout, waitNotice;
let capturing = false;
let feedbackRequest;
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
function timeoutSignal(ms) {
  const controller = new AbortController();
  setTimeout(() => controller.abort(), ms);
  return controller.signal;
}
fetch("/healthz", { cache: "no-store", signal: timeoutSignal(12000) })
  .then(response => response.json())
  .then(health => {
    if (typeof health.model !== "boolean") throw new Error("Unknown voice status");
    offline = !health.model;
    byId("quickLabel").hidden = offline;
    byId("dictation").hidden = !offline || !Recognition;
    if (offline && !request && !last) status.textContent = "Preview · Verses and reflection prompts";
  })
  .catch(() => {
    if (!request && !last) status.textContent = "Unable to check voice availability. Type or reload this page.";
  });

async function post(path, body, signal) {
  const response = await fetch("/api/" + path, {
    method: "POST", signal, headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function event(name, signal = timeoutSignal(10000)) {
  return post("pilot/event", { event: name }, signal);
}

function withConsent(action) {
  if (accepted) return action();
  openConsent(action);
}

function openConsent(action) {
  pending = action;
  byId("consentError").textContent = "";
  byId("allowDictation").checked = dictationAllowed;
  byId("measure").checked = shareCompletion;
  byId("adult").checked = accepted;
  byId("revoke").hidden = !accepted;
  consent.showModal();
  consent.scrollTop = 0;
}
consent.addEventListener("cancel", () => { pending = null; });
byId("accept").onclick = () => {
  if (!byId("adult").checked) {
    byId("consentError").textContent = "Confirm you are 18+ and agree to continue.";
    byId("adult").focus();
    return;
  }
  accepted = true;
  dictationAllowed = byId("allowDictation").checked;
  shareCompletion = byId("measure").checked;
  consent.close();
  const action = pending;
  pending = null;
  action?.();
};
byId("decline").onclick = () => {
  pending = null;
  consent.close();
};
byId("privacy").onclick = () => {
  cancel();
  openConsent(null);
};
byId("revoke").onclick = () => {
  clear();
  quick.checked = false;
  quick.onchange();
  accepted = false;
  dictationAllowed = false;
  shareCompletion = false;
  consent.close();
  status.textContent = "Conversation and permissions on this page cleared.";
};
byId("help").onclick = () => {
  cancel();
  byId("support").showModal();
};
for (const name of ["guide", "listen"]) {
  byId(name).onclick = () => {
    mode = name;
    for (const id of ["guide", "listen"]) byId(id).setAttribute("aria-pressed", id === mode);
  };
}

function update() {
  const busy = Boolean(request);
  const recording = Boolean(stopRecording);
  byId("mic").classList.toggle("recording", recording);
  byId("mic").setAttribute("aria-label", recording ? "Stop recording" : "Start recording");
  byId("mic").disabled = (busy && !recording) || Boolean(message.value.trim());
  quick.disabled = busy;
  byId("hint").textContent = recording ? (quick.checked ? "Pause to send · Tap to finish" : "Tap to finish") : message.value.trim() ? "Check your message" : "Tap to speak";
  byId("cancel").hidden = !busy;
  byId("send").disabled = busy || Array.from(message.value.trim()).length < 2;
  message.disabled = busy;
  for (const id of ["guide", "listen", "language"]) byId(id).disabled = busy;
  byId("audio").hidden = busy || (!last?.speech.length && !playback);
  byId("audio").textContent = playback ? "Stop audio" : "Play reply";
  byId("actions").classList.toggle("playing", Boolean(playback));
  byId("report").hidden = busy || !last;
  byId("done").hidden = busy || !last || completed;
  byId("clear").hidden = !byId("talkPanel").hidden || (!last && !busy && !message.value);
  byId("welcome").hidden = Boolean(last);
  document.body.classList.toggle("active", byId("talkPanel").hidden && Boolean(last));
}

function stopAudio() {
  playback?.abort();
  playback = null;
  player = null;
  byId("pause").hidden = true;
  update();
}

async function speak(items, lang) {
  if (request || document.hidden) return;
  stopAudio();
  const controller = playback = new AbortController();
  const { signal } = controller;
  update();
  function finish(error) {
    if (signal.aborted) return;
    stopAudio();
    if (error) {
      status.textContent = error;
      status.scrollIntoView({ block: "nearest" });
    }
  }
  async function next(index) {
    if (signal.aborted) return;
    if (!items[index]) return finish();
    byId("pause").hidden = true;
    try {
      await play(items[index], lang, signal, error => error ? finish(error) : next(index + 1), active => {
        if (signal.aborted) return;
        player = active;
        byId("pause").hidden = false;
        byId("pause").textContent = "Pause";
      });
    } catch {
      finish("Audio unavailable. You can read the reply or try again.");
    }
  }
  await next(0);
}
byId("pause").onclick = async () => {
  if (!player) return;
  if (player.paused) {
    try {
      if (player.resume) player.resume();
      else await player.play();
      byId("pause").textContent = "Pause";
    } catch { stopAudio(); }
  } else {
    player.pause();
    byId("pause").textContent = "Resume";
  }
};
byId("audio").onclick = () => playback ? stopAudio() : speak(last.speech, last.lang);

function cancel() {
  clearTimeout(waitNotice);
  clearTimeout(timeout);
  capturing = false;
  request?.abort();
  request = null;
  stopRecording = null;
  status.textContent = "";
  stopAudio();
}
byId("cancel").onclick = cancel;
window.addEventListener("pagehide", clear);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) return;
  spoken = false;
  if (capturing) cancel();
  else stopAudio();
});

function clear() {
  pending = null;
  feedbackRequest?.abort();
  feedbackRequest = null;
  if (feedback.open) feedback.close();
  if (consent.open) consent.close();
  history.length = 0;
  last = null;
  spoken = false;
  completed = false;
  message.value = "";
  message.style.height = "";
  byId("thread").replaceChildren();
  cancel();
}
byId("clear").onclick = clear;

function append(parent, tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}

function show(question, answer) {
  last = answer;
  completed = false;
  const urgent = ["crisis", "danger", "harm_others"].includes(answer.kind);
  if (urgent) answer.speech = [];
  if (urgent) history.length = 0;
  else history.push(question);
  if (history.length > 2) history.shift();
  const turn = document.createElement("article");
  turn.lang = answer.lang === "hi" ? "hi" : answer.lang === "hinglish" ? "hi-Latn" : "en";
  const prompt = append(turn, "p", question);
  prompt.lang = /[\u0900-\u097f]/.test(question) ? "hi" : "en";
  append(turn, "p", answer.opening);
  if (answer.note) append(turn, "p", answer.note);
  for (const card of answer.verses) {
    if (card.meaning) append(turn, "p", card.meaning);
    if (answer.kind === "fallback" && !answer.reflection) {
      const excerpt = append(turn, "blockquote", card.translation);
      excerpt.lang = "en";
    }
    if (card.application) append(turn, "p", card.application);
    const detail = append(turn, "details", "");
    detail.open = answer.kind === "reference";
    append(detail, "summary", "Bhagavad Gita " + card.ref + " · View source").lang = "en";
    append(detail, "p", card.sanskrit).lang = "sa";
    append(detail, "p", card.transliteration);
    if (card.translation && (answer.kind !== "fallback" || answer.reflection)) append(detail, "p", card.translation).lang = "en";
    if (card.translation) append(detail, "small", card.translation_source + " · OCR checked against scanned pages. Errors are possible.").lang = "en";
    if (card.context) append(detail, "p", card.context);
    if (answer.closing) append(detail, "p", answer.closing);
    if (card.recite) append(detail, "button", "Recite shloka").onclick = () => speak([card.recite], "hi");
  }
  if (!answer.verses.length && answer.closing) append(turn, "p", answer.closing);
  if (urgent) {
    const help = append(turn, "button", "Get help now");
    help.lang = "en";
    help.onclick = () => byId("help").click();
  }
  byId("thread").append(turn);
  message.value = "";
  message.style.height = "";
  cancel();
  turn.scrollIntoView({ block: "start" });
  if (spoken && answer.speech.length) speak(answer.speech, answer.lang);
  spoken = false;
}

function deadline(ms, error) {
  clearTimeout(timeout);
  timeout = setTimeout(() => {
    cancel();
    status.textContent = error;
  }, ms);
}

function begin(label) {
  cancel();
  request = new AbortController();
  deadline(75000, "No response yet. Your message is ready to retry.");
  status.textContent = label;
  update();
  return request.signal;
}

async function finishRecording() {
  if (!stopRecording) return;
  const { signal } = request;
  let audio;
  try {
    audio = stopRecording();
  } catch {
    cancel();
    status.textContent = "Couldn’t finish recording. Please try again or type.";
    return;
  }
  capturing = false;
  deadline(quick.checked ? 95000 : 45000, "Voice timed out. Please try again or type.");
  stopRecording = null;
  status.textContent = quick.checked ? "Preparing your reply…" : "Transcribing…";
  update();
  try {
    if (offline) return; // The browser recognizer calls review on its end event.
    if (!audio) {
      cancel();
      status.textContent = "Recording too short. Please try again or type.";
      return;
    }
    const direct = quick.checked ? {reply_mode: mode, history} : {};
    const result = await post("voice", { audio, preview: true, ...direct, lang: byId("language").value || null }, signal);
    if (signal.aborted) return;
    if (result.answer) {
      spoken = !document.hidden;
      return show(result.transcript, result.answer);
    }
    review(result);
  } catch (error) {
    if (signal.aborted) return;
    cancel();
    status.textContent = error.message === "429" ? "Voice limit reached. Type instead or try later." :
      error.message === "503" ? "Voice needs a configured Gemini service. You can type below." : "Couldn’t transcribe. Try again or type.";
  }
}

function review(result) {
  if (result.urgent) return show(result.transcript, result.urgent);
  cancel();
  if (!result.transcript) {
    status.textContent = result.error || "No speech detected. Try again or type.";
    return;
  }
  spoken = true;
  message.value = result.transcript;
  message.oninput();
  message.focus();
  status.textContent = "Edit what I heard, then send to hear the reply.";
}

async function record() {
  if (offline === undefined) {
    status.textContent = "Voice availability unknown. Try again in a moment or type below.";
    return;
  }
  if (offline && !Recognition) {
    status.textContent = "Voice unavailable. Type or use keyboard dictation.";
    return;
  }
  if (offline && !dictationAllowed) {
    status.textContent = "Enable browser dictation in Privacy, or type below.";
    return;
  }
  const signal = begin("Opening microphone…");
  capturing = true;
  try {
    const stop = offline
      ? dictate(Recognition, signal, byId("language").value, review, finishRecording)
      : await capture(signal, finishRecording, quick.checked);
    if (signal.aborted) return;
    stopRecording = stop;
    status.textContent = "Listening…";
    update();
  } catch {
    if (signal.aborted) return;
    cancel();
    status.textContent = "Microphone unavailable. Check permissions or type below.";
  }
}
byId("mic").onclick = () => stopRecording ? finishRecording() : withConsent(record);

message.oninput = () => {
  if (!message.value.trim()) spoken = false;
  message.style.height = "auto";
  message.style.height = message.scrollHeight + "px";
  update();
};
byId("compose").onsubmit = e => {
  e.preventDefault();
  const question = message.value.trim();
  if (request || Array.from(question).length < 2) return;
  withConsent(async () => {
    const signal = begin("Thinking…");
    waitNotice = setTimeout(() => {
      if (!signal.aborted) status.textContent = "Still waiting for a reply. You can cancel and keep your message.";
    }, 10000);
    try {
      const answer = await post("ask", { question, history, mode, lang: byId("language").value || null }, signal);
      if (!signal.aborted) show(question, answer);
    } catch (error) {
      if (signal.aborted) return;
      cancel();
      status.textContent = error.message === "429" ? "Please wait a minute, then try again." : "Connection problem. Your message is ready to retry.";
    }
  });
};

function choices(report) {
  stopAudio();
  const title = feedback.querySelector("h2");
  const note = feedback.querySelector("p");
  const buttons = feedback.querySelector("div");
  buttons.replaceChildren();
  title.textContent = report ? "Report the last reply" : "Is your next step clearer?";
  note.textContent = "Only your selection is sent. Your message and verse stay out of this feedback.";
  const options = report ? { unsafe: "Unsafe", incorrect: "Incorrect", irrelevant: "Poor match" } :
    { yes: "Yes", somewhat: "Somewhat", no: "No" };
  for (const [value, label] of Object.entries(options)) {
    const button = append(buttons, "button", label);
    button.onclick = async () => {
      const controller = feedbackRequest = new AbortController();
      for (const option of buttons.children) option.disabled = true;
      try {
        const timer = setTimeout(() => controller.abort(), 10000);
        try {
          await event(value, controller.signal);
        } finally {
          clearTimeout(timer);
        }
        if (feedbackRequest !== controller) return;
        feedback.close();
        status.textContent = report ? "Report received." : "Thank you for your feedback.";
      } catch {
        if (!feedback.open || feedbackRequest !== controller) return;
        note.textContent = "Couldn’t submit. Try again.";
        for (const option of buttons.children) option.disabled = false;
      }
    };
  }
  if (!report) {
    completed = true;
    update();
    if (shareCompletion) event("completed").catch(() => {});
  }
  feedback.showModal();
}
feedback.addEventListener("close", () => {
  feedbackRequest?.abort();
  feedbackRequest = null;
});
byId("report").onclick = () => choices(true);
byId("done").onclick = () => choices(false);
update();

mountTalk(withConsent, cancel, () => {
  if (offline && !last) status.textContent = "Preview · Verses and reflection prompts";
  update();
});
