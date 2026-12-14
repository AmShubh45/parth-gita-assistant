// One user-initiated conversation. Never reopen the microphone on a reconnect.
export function mountTalk(withConsent, cancelOther, updateOther) {
  const $ = id => document.getElementById(id);
  let active = null;
  let captions = false;
  function note(text) { $("callState").textContent = text; }
  function clearText() {
    $("heard").textContent = $("said").textContent = "";
    $("passages").replaceChildren();
  }
  function end(reason = "Conversation ended. Tap to start again.") {
    const call = active;
    if (!call) return;
    active = null;
    call.abort.abort();
    clearTimeout(call.timer);
    call.stream?.getTracks().forEach(t => t.stop());
    if (call.capture) call.capture.port.onmessage = null;
    call.socket?.close();
    call.sources.forEach(node => node.stop());
    call.ctx?.close().catch(() => {});
    $("talkStart").hidden = false;
    $("callButtons").hidden = true;
    $("language").disabled = false;
    $("talkPanel").removeAttribute("data-phase");
    $("muteTalk").textContent = "Mute";
    $("muteTalk").setAttribute("aria-pressed","false");
    $("callTitle").textContent = "Talk to Parth";
    $("talkStart").textContent = "Start conversation";
    clearText();
    note(reason);
  }

  function showSources(items) {
    const box = $("passages");
    box.replaceChildren();
    if (!items.length) return;
    const list = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "Related verses · " + items.map(v=>v.ref).join(", ");
    list.append(summary);
    for (const item of items) {
      const title = document.createElement("b");
      title.textContent = item.id + " · " + item.speaker;
      const verse = document.createElement("p");
      verse.lang = "sa"; verse.textContent = item.sanskrit;
      const meaning = document.createElement("p");
      meaning.textContent = item.translation;
      list.append(title, verse, meaning);
    }
    const small = document.createElement("small");
    small.textContent = "Swami Swarupananda, 1909 · OCR checked. These are search matches, not a verified transcript.";
    list.append(small);
    box.append(list);
  }

  async function start() {
    if (active || document.hidden) return;
    cancelOther();
    const c = active = {abort: new AbortController(), sources:new Set(), next:0, loud:0,
                        muted:false, drop:false, fresh:true, ready:false};
    clearText();
    $("language").disabled = true;
    $("talkStart").hidden = true;
    $("callButtons").hidden = false;
    $("muteTalk").disabled = true;
    $("callTitle").textContent = "Connecting…";
    note("Allow microphone access to begin.");
    const fail = text => { if (active === c) end(text); };
    c.timer = setTimeout(()=>fail("Couldn’t connect. Try again or use Explore the Gita."),35000);
    function state(name) {
      if (active !== c) return;
      const label = c.muted ? "Muted" : name;
      if ($("talkPanel").dataset.phase === label) return;
      $("talkPanel").dataset.phase = label;
      $("callTitle").textContent = label;
      note(c.muted ? "Your microphone is muted." : "Speak naturally. You can interrupt at any time.");
    }
    function cut() {
      for (const src of c.sources) src.stop();
      c.sources.clear();
      c.next = 0;
      c.loud = 0;
      $("said").textContent = "";
      state("Listening");
    }
    function play(data) {
      if (c.drop || !data.byteLength || data.byteLength % 2) return;
      const samples = new Int16Array(data);
      const buf = c.ctx.createBuffer(1, samples.length, 24000);
      const channel = buf.getChannelData(0);
      for (let i=0;i<samples.length;i++) channel[i]=samples[i]/32768;
      const src=c.ctx.createBufferSource();
      src.buffer=buf; src.connect(c.ctx.destination);
      c.sources.add(src);
      src.onended=()=>{ c.sources.delete(src); if (!c.sources.size) state("Listening"); };
      c.next=Math.max(c.next,c.ctx.currentTime+.012);
      src.start(c.next); c.next+=buf.duration;
      state("Speaking");
    }
    try {
      c.ctx = new AudioContext();
      await c.ctx.resume();
      if (active !== c) return;
      const stream = await navigator.mediaDevices.getUserMedia({audio:{
        echoCancellation:true, noiseSuppression:true, autoGainControl:true, channelCount:1}});
      if (active !== c) {stream.getTracks().forEach(t=>t.stop());return;}
      c.stream=stream;
      stream.getAudioTracks()[0].onended=()=>fail("Microphone disconnected.");
      note("Starting a private voice session…");
      await c.ctx.audioWorklet.addModule("/static/capture.worklet.js");
      if (active !== c) return;
      c.capture=new AudioWorkletNode(c.ctx,"parth-capture");
      const res=await fetch("/api/talk/start",{method:"POST",signal:c.abort.signal});
      if (!res.ok) return fail(res.status===429 ? "Please wait a minute before calling again." : "Live voice unavailable. Try Explore the Gita.");
      const {ticket}=await res.json();
      if (active !== c) return;
      const ws=c.socket=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+location.host+"/talk");
      ws.binaryType="arraybuffer";
      ws.onopen=()=>{if(active===c)ws.send(JSON.stringify({ticket,lang:$("language").value||"auto"}));};
      ws.onclose=()=>fail(c.ready?"Call ended. Tap to reconnect.":"Live voice unavailable. Try Explore the Gita.");
      ws.onerror=()=>fail("Connection lost. Tap to try again.");
      ws.onmessage=({data})=>{
        if (active!==c) return;
        if (typeof data!=="string") return play(data);
        const m=JSON.parse(data);
        if(m.event==="ready" && !c.ready) {
          c.ready=true; clearTimeout(c.timer);
          c.timer=setTimeout(()=>fail("Five minutes reached. Tap to start a new conversation."),m.seconds*1000);
          $("muteTalk").disabled=false;
          c.ctx.createMediaStreamSource(stream).connect(c.capture).connect(c.ctx.destination);
          state("Listening");
        } else if(m.event==="urgent") {
          end(m.text); $("help").click();
        } else if(m.event==="unavailable") fail("Live sessions are full or the limit was reached. Try Explore the Gita.");
        else if(m.event==="interrupt") {cut(); c.drop=false; c.fresh=true;}
        else if(m.event==="turn") {c.drop=false;c.fresh=true;}
        else if(m.event==="sources" && !c.drop) showSources(m.items);
        else if(m.event==="heard") {
          if(c.fresh){clearText();c.fresh=false;}
          if(captions)$("heard").textContent=($("heard").textContent+m.text).slice(-300);
        } else if(m.event==="said" && captions && !c.drop) {
          $("said").textContent=($("said").textContent+m.text).slice(-450);
        }
      };
      // Keep local voice detection at 32 ms. Bundle four frames per network write.
      const packet = new Int16Array(2048);
      let offset = 0;
      c.capture.port.onmessage=({data})=>{
        if(active!==c || !c.ready || ws.readyState!==1) return;
        if(ws.bufferedAmount>64000) return fail("Slow connection. Tap to reconnect.");
        const samples=new Int16Array(data.pcm);
        if(c.muted) {samples.fill(0);packet.fill(0);}
        if(c.sources.size && !c.muted) {
          let energy=0;
          for(const x of samples) energy+=x*x;
          c.loud = Math.sqrt(energy/samples.length)>950 ? c.loud+1 : 0;
          if(c.loud>=4) {
            // Cut queued playback locally after ~128 ms. Keep streaming the real mic.
            cut(); c.drop=!c.fresh;

          }
        } else c.loud=0;
        packet.set(samples,offset);
        offset += samples.length;
        if (offset === packet.length) {
          ws.send(packet.buffer);
          offset = 0;
        }
      };
    } catch(e) {
      fail(e.name==="NotAllowedError"?"Microphone access denied. Check permissions or type in Explore the Gita.":"Voice unavailable. Try Explore the Gita.");
    }
  }

  $("talkStart").onclick=()=>withConsent(start);
  $("endTalk").onclick=()=>end();
  $("muteTalk").onclick=()=>{
    const c=active;
    if(!c?.ready)return;
    c.muted=!c.muted;
    c.stream.getAudioTracks().forEach(t=>t.enabled=!c.muted);
    $("muteTalk").textContent=c.muted?"Unmute":"Mute";
    $("muteTalk").setAttribute("aria-pressed",String(c.muted));
    $("callTitle").textContent=c.muted?"Muted":c.sources.size?"Speaking":"Listening";
    $("talkPanel").dataset.phase=$("callTitle").textContent;
    note(c.muted?"Your microphone is muted.":"Speak naturally. You can interrupt at any time.");
  };
  $("captions").onclick=()=>{
    captions=!captions;
    $("captions").setAttribute("aria-pressed",String(captions));
    $("captions").textContent=captions?"Hide captions":"Show captions";
    $("captionBox").hidden=!captions;
    $("heard").textContent=$("said").textContent="";
  };
  function switchPage(talk) {
    end(); cancelOther();
    $("talkPanel").hidden=!talk;
    $("explorePanel").hidden=talk;
    $("talkTab").setAttribute("aria-pressed",String(talk));
    $("exploreTab").setAttribute("aria-pressed",String(!talk));
    document.body.classList.toggle("talking-page",talk);
    updateOther();
  }
  $("talkTab").onclick=()=>{if($("talkPanel").hidden)switchPage(true)};
  $("exploreTab").onclick=()=>switchPage(false);
  for(const id of ["help","privacy","clear"]) $(id).addEventListener("click",()=>end());
  document.addEventListener("visibilitychange",()=>{if(document.hidden)end()});
  window.addEventListener("pagehide",()=>end());
}
