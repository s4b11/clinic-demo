const byId = id => document.getElementById(id);
const buttons = ["book", "ack", "correct", "confirm", "faq"];
const controls = [...buttons, "stop", "submit", "utterance"];
const languageNames = {"en-IN": "English", "hi-IN": "Hindi", "ml-IN": "Malayalam"};
const fixtures = {
  "en-IN": ["Book Thursday at 4 PM", "hmm", "Wait, Friday at 5 PM instead", "yes", "What are your opening hours?"],
  "hi-IN": ["गुरुवार शाम 4 बजे अपॉइंटमेंट चाहिए", "हम्म", "रुकिए, शुक्रवार शाम 5 बजे", "हाँ", "क्लिनिक कब खुला है?"],
  "ml-IN": ["വ്യാഴാഴ്ച വൈകിട്ട് 4 മണിക്ക് അപ്പോയിന്റ്മെന്റ് വേണം", "ഉം", "നിർത്തൂ, വെള്ളിയാഴ്ച വൈകിട്ട് 5 മണി", "അതെ", "ക്ലിനിക്ക് തുറക്കുന്ന സമയം എന്താണ്?"],
};
const labels = {
  stt_tail: "STT tail · VAD event → final",
  llm_first: "LLM first visible token",
  llm_total: "LLM streamed classification",
  booking_state: "Local booking decision",
  tts_first_pcm: "TTS first PCM chunk",
  turn_to_first_reply: "Final/typed input → reply text",
  vad_end_to_first_pcm: "VAD event → first PCM",
  vad_end_to_playback_ack: "VAD event → playback ACK",
  typed_to_first_pcm: "Typed input → first PCM",
  first_pcm_to_playback_ack: "First PCM → playback ACK",
  barge_request_to_stop_ack: "Interrupt request → stop ACK",
};
let ws, context, micStream, micSource, micWorklet, timing;
let language = "en-IN", active = null, nextAudio = 0;
let micOn = false;
let serverDone = false, played = false, ready = false;
const scheduled = new Set();

function send(message) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(message));
}

function status(value) {
  byId("state").textContent = value;
}

function bubble(role, text, booking, locale) {
  const item = document.createElement("article");
  item.className = "bubble " + role.toLowerCase();
  const title = document.createElement("strong");
  title.textContent = role;
  const body = document.createElement("div");
  if (locale) body.lang = locale;
  body.textContent = text;
  item.append(title, body);
  if (booking) {
    const ref = document.createElement("small");
    ref.textContent = "Booking reference: " + booking.reference;
    item.append(ref);
  }
  const log = byId("transcript");
  log.append(item);
  if (log.children.length > 100) log.firstChild.remove();
  log.scrollTop = log.scrollHeight;
}

function viewMetrics(message) {
  timing = message;
  byId("export").disabled = !message.turns.length;
  byId("outcomes").textContent = Object.entries(message.outcomes).map(([k, v]) => k + ": " + v).join(" · ");
  const rows = Object.entries(message.stages).map(([id, values]) => {
    const row = document.createElement("tr");
    for (const value of [labels[id] ?? id, values.n, values.p50 ?? "—", values.p95 ?? "—"]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    return row;
  });
  byId("rows").replaceChildren(...rows);
}

function clearAudio() {
  for (const source of scheduled) {
    try { source.stop(); } catch {}
  }
  scheduled.clear();
  nextAudio = 0;
  played = false;
  serverDone = false;
}

function playbackDone(id) {
  if (id !== active || !serverDone || scheduled.size) return;
  active = null;
  status(micOn ? "Listening" : "Ready");
  send({type: "playback_done", id});
}

function playPcm(message) {
  if (message.id !== active || !context) return;
  const raw = Uint8Array.from(atob(message.pcm), character => character.charCodeAt(0));
  const view = new DataView(raw.buffer);
  const buffer = context.createBuffer(1, raw.length / 2, message.sample_rate);
  const channel = buffer.getChannelData(0);
  for (let i = 0; i < channel.length; i++) channel[i] = view.getInt16(i * 2, true) / 32768;
  const source = context.createBufferSource();
  source.buffer = buffer;
  source.connect(context.destination);
  const start = Math.max(nextAudio, context.currentTime + 0.035);
  nextAudio = start + buffer.duration;
  scheduled.add(source);
  source.onended = () => {
    scheduled.delete(source);
    if (message.id === active && serverDone && !scheduled.size) playbackDone(message.id);
  };
  source.start(start);
  status("Speaking");
  if (!played) {
    played = true;
    setTimeout(() => {
      if (message.id === active) send({type: "playback_ack", id: message.id});
    }, Math.max(0, (start - context.currentTime) * 1000));
  }
}

function stopMic() {
  micOn = false;
  micSource?.disconnect();
  micWorklet?.disconnect();
  micStream?.getTracks().forEach(track => track.stop());
  micStream = micSource = micWorklet = null;
  byId("mic").textContent = "Enable microphone";
}

async function toggleMic() {
  if (!ready) return;
  if (micStream) {
    stopMic();
    byId("mic").disabled = true;
    send({type: "mic", enabled: false});
    return;
  }
  const socket = ws;
  byId("mic").disabled = true;
  try {
    if (!context) throw new Error("Audio unavailable");
    await context.resume();
    await context.audioWorklet.addModule("/assets/pcm.js");
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    if (ws !== socket || socket.readyState !== WebSocket.OPEN) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    micStream = stream;
    micSource = context.createMediaStreamSource(micStream);
    micWorklet = new AudioWorkletNode(context, "clinic-pcm");
    micWorklet.port.onmessage = event => {
      if (micOn && ws?.readyState === WebSocket.OPEN && ws.bufferedAmount < 64000) ws.send(event.data);
    };
    micSource.connect(micWorklet);
    micWorklet.connect(context.destination);
    byId("mic").textContent = "Cancel microphone";
    send({type: "mic", enabled: true});
  } catch {
    if (ws === socket && socket.readyState === WebSocket.OPEN) {
      stopMic();
      bubble("Error", "Microphone unavailable. Check browser permission or use typed input.");
    }
  } finally {
    if (ws === socket && socket.readyState === WebSocket.OPEN) byId("mic").disabled = false;
  }
}

function incoming(message) {
  if (message.type === "ready") {
    ready = true;
    for (const id of controls) byId(id).disabled = false;
    byId("mic").disabled = false;
    byId("session").textContent = "End session";
    status("Ready");
    bubble("Session", "Enable the microphone or type a message to get started.");
  } else if (message.type === "mic") {
    if (!message.enabled) stopMic();
    micOn = message.enabled && Boolean(micStream);
    if (micOn) byId("mic").textContent = "Disable microphone";
    if (!message.enabled || micOn) byId("mic").disabled = false;
    if (active === null) status(micOn ? "Listening" : "Ready");
  } else if (message.type === "caller") {
    byId("partial").textContent = "";
    bubble("Caller", message.text);
  } else if (message.type === "partial") {
    byId("partial").textContent = "Hearing: " + message.text;
  } else if (message.type === "backchannel") {
    byId("partial").textContent = "";
    bubble("Event", "Backchannel ignored: " + message.text);
  } else if (message.type === "thinking") {
    clearAudio();
    active = message.id;
    status("Thinking");
  } else if (message.type === "assistant") {
    language = message.language;
    byId("reply-language").textContent = "Reply language · " + languageNames[language];
    bubble("Agent", message.text, message.booking, language);
  } else if (message.type === "audio") {
    playPcm(message);
  } else if (message.type === "done" && active === message.id) {
    serverDone = true;
    playbackDone(message.id);
  } else if (message.type === "interrupt") {
    if (message.id === active) {
      active = null;
      clearAudio();
      status(micOn ? "Listening" : "Ready");
      bubble("Event", "Interrupted. Previous audio cleared.");
      send({type: "stop_ack", id: message.id});
    }
  } else if (message.type === "metrics") {
    viewMetrics(message);
  } else if (message.type === "error") {
    bubble("Error", message.message);
  }
}

function sendText(text) {
  if (ready && text.trim()) send({ type: "text", text });
}

for (const [i, button] of buttons.entries()) {
  byId(button).addEventListener("click", () => sendText(fixtures[language][i]));
}
byId("send").addEventListener("submit", event => {
  event.preventDefault();
  sendText(byId("utterance").value);
  byId("utterance").value = "";
});
byId("mic").addEventListener("click", toggleMic);
byId("stop").addEventListener("click", () => send({ type: "stop" }));

byId("session").addEventListener("click", async () => {
  if (ws && ws.readyState < WebSocket.CLOSING) {
    ws.close();
    return;
  }
  byId("session").disabled = true;
  language = "en-IN";
  byId("reply-language").textContent = "Reply language · Auto";
  byId("transcript").replaceChildren();
  byId("outcomes").textContent = "";
  byId("rows").replaceChildren();
  byId("export").disabled = true;
  timing = null;
  try {
    if (!context) context = new AudioContext();
    await context.resume();
  } catch {
    bubble("Error", "Web Audio could not start. Try desktop Chrome or Edge.");
    byId("session").disabled = false;
    return;
  }
  byId("session").textContent = "Cancel connection";
  status("Connecting");
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(protocol + "//" + location.host + "/ws");
  ws = socket;
  byId("session").disabled = false;
  socket.addEventListener("open", () => socket.send(JSON.stringify({ type: "start" })));
  socket.addEventListener("message", event => {
    if (ws === socket) incoming(JSON.parse(event.data));
  });
  socket.addEventListener("error", () => bubble("Error", "The local connection failed. Check the server terminal."));
  socket.addEventListener("close", () => {
    if (ws !== socket) return;
    ready = false;
    active = null;
    clearAudio();
    stopMic();
    byId("partial").textContent = "";
    byId("session").textContent = "Start session";
    for (const id of [...controls, "mic"]) byId(id).disabled = true;
    status("Disconnected");
  });
});

byId("export").addEventListener("click", () => {
  if (!timing) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(timing, null, 2)], {type: "application/json"}));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = "clinic-turn-timings.json";
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
