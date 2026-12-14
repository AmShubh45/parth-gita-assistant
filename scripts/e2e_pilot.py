"""Browser acceptance tests on an isolated ASGI server with no provider credentials.

Run from the repo root with python scripts/e2e_pilot.py. Use --chrome for
installed Google Chrome, otherwise install Playwright Chromium first.
"""
import argparse
import base64
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import wave
from contextlib import contextmanager

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def server():
    # Avoid using any production key, data directory or existing process.
    env = {key: value for key, value in os.environ.items()
           if key in {"PATH", "VIRTUAL_ENV", "LANG", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP"}}
    env.update(GEMINI_API_KEY="", LOG_LEVEL="ERROR", PARTH_ENABLE_CLASSIC="0")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    command = [sys.executable, "-m", "uvicorn", "parth.app:app", "--port", str(port),
               "--host", "127.0.0.1", "--log-level", "error", "--no-access-log"]
    with subprocess.Popen(command, cwd=ROOT, env=env) as proc:
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError("Isolated server did not start")
                try:
                    with urllib.request.urlopen(url + "/healthz", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.1)
            else:
                raise TimeoutError("Server not ready")
            yield url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.viewport_size
    assert page.evaluate("Array.from(document.querySelectorAll('dialog[open]')).every(d => d.scrollWidth <= d.clientWidth)")


def consent(page):
    page.check("#adult")
    page.click("#accept")
    expect(page.locator("#consent")).not_to_be_visible()


def exercise(browser, url, screenshots):
    issues = []
    calls = []

    def new(width, height):
        page = browser.new_page(viewport={"width": width, "height": height},
                                permissions=["microphone"], is_mobile=width <= 430)
        page.set_default_timeout(6000)
        page.on("pageerror", lambda exc: issues.append(str(exc)))
        page.on("request", lambda req: calls.append((req.url, req.post_data_json)) if req.method == "POST" else None)
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/") else route.abort())
        page.add_init_script("""Object.defineProperty(window, "speechSynthesis", {value:{
          paused:false,speak(){window.spoken=true},pause(){this.paused=true},resume(){this.paused=false},
          cancel(){this.paused=false}
        }});
        window.SpeechRecognition = class {
          start(){window.started=true}
          stop(){setTimeout(()=>{this.onresult({results:[[{transcript:"I feel angry today"}]]});this.onend()},20)}
          abort(){window.aborted=true}
        };
        document.addEventListener("securitypolicyviolation", e => console.error("CSP blocked",e.blockedURI));""")
        page.on("console", lambda msg: issues.append(msg.text) if msg.text.startswith("CSP blocked") else None)
        return page

    def snapshot(page, name):
        fits(page)
        if screenshots:
            page.screenshot(path=str(screenshots / (name + ".png")))

    p = new(390, 844)
    p.route("**/api/talk/start", lambda r: r.fulfill(json={"ticket":"mock"}))
    p.add_init_script("""window.WebSocket=class {
      constructor(){window.socket=this;this.readyState=1;this.bufferedAmount=0;
        setTimeout(()=>this.onopen(),20)}
      send(data){
        if(typeof data==='string')this.onmessage({data:'{"event":"ready","seconds":300}'});
        else document.body.dataset.sent="yes";
      }
      close(){window.closedSocket=true}
    };
    const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia=async opts=>{
      window.stream=await original(opts);return stream;
    };""")
    p.goto(url)
    snapshot(p, "talk-mobile")
    expect(p.locator("#explorePanel")).to_be_hidden()
    p.click("#talkStart")
    assert not calls
    consent(p)
    expect(p.locator("body")).to_have_attribute("data-sent","yes")
    p.click("#muteTalk")
    assert p.evaluate("!stream.getAudioTracks()[0].enabled")
    p.click("#muteTalk")
    p.evaluate("""() => {
      socket.onmessage({data:new ArrayBuffer(96000)});
      const ctx=new AudioContext();
      window.testTone=ctx.createOscillator();
      const dest=ctx.createMediaStreamDestination();
      testTone.connect(dest);
      window.testMic=dest.stream;
      window.testCtx=ctx;
    }""")
    expect(p.locator("#callTitle")).to_have_text("Speaking")
    p.evaluate("""socket.onmessage({data:'{"event":"interrupt"}'})""")
    expect(p.locator("#callTitle")).to_have_text("Listening")
    snapshot(p,"talk-active")
    p.click("#exploreTab")
    assert p.evaluate("window.closedSocket && !stream.active")
    p.evaluate("navigator.mediaDevices.getUserMedia=async()=>window.testMic")
    p.click("#talkTab")
    p.click("#talkStart")
    expect(p.locator("#callTitle")).to_have_text("Listening")
    p.evaluate("""() => {
      socket.onmessage({data:'{"event":"heard","text":"hello"}'});
      socket.onmessage({data:new ArrayBuffer(192000)});
      testTone.start();
    }""")
    expect(p.locator("#callTitle")).to_have_text("Listening",timeout=1600)
    p.evaluate("socket.onmessage({data:new ArrayBuffer(96000)})")
    assert p.inner_text("#callTitle")=="Listening"
    p.click("#endTalk")
    assert p.evaluate("!testMic.active")
    p.close()
    calls.clear()
    print("PASS streaming, mute, interruption and cleanup with simulated service")

    for width, height in [(320, 568), (390, 844), (1280, 900)]:
        p = new(width, height)
        p.goto(url)
        p.click("#exploreTab")
        expect(p.locator("#status")).to_contain_text("Preview")
        snapshot(p, f"welcome-{width}")
        assert p.locator("#compose").evaluate("el => el.getBoundingClientRect().bottom <= innerHeight")
        p.click("#help")
        expect(p.locator("#support a")).to_have_count(2)
        p.keyboard.press("Escape")
        p.fill("#message", "I am angry today")
        p.click("#send")
        snapshot(p, f"consent-{width}")
        p.click("#accept")
        expect(p.locator("#consentError")).to_contain_text("18+")
        p.click("#decline")
        assert not calls
        p.click("#clear")
        p.close()
    print("PASS responsive layout, support and no network submission before consent")

    p = new(390, 844)
    p.goto(url)
    p.click("#exploreTab")
    expect(p.locator("#status")).to_contain_text("Preview")
    p.click("#mic")
    consent(p)
    expect(p.locator("#status")).to_contain_text("Enable browser dictation")
    assert not p.evaluate("Boolean(window.started)")
    p.click("#privacy")
    p.check("#allowDictation")
    p.check("#measure")
    consent(p)
    p.click("#mic")
    p.click("#cancel")
    assert p.evaluate("window.aborted && !localStorage.parthId")
    assert not calls
    p.click("#mic")
    p.click("#mic")
    expect(p.locator("#message")).to_have_value("I feel angry today")
    assert not calls
    p.fill("#message", "I am angry at work")
    p.click("#send")
    expect(p.locator("#thread details")).to_be_visible()
    expect(p.locator("#thread small")).to_contain_text("OCR")
    assert calls[0][1]["question"] == "I am angry at work"
    expect(p.locator("#pause")).to_be_visible()
    p.click("#pause")
    expect(p.locator("#pause")).to_have_text("Resume")
    p.click("#pause")
    expect(p.locator("#pause")).to_have_text("Pause")
    p.click("#audio")
    snapshot(p, "response")
    p.click("#report")
    p.get_by_text("Poor match", exact=True).click()
    expect(p.locator("#status")).to_contain_text("Report received")
    event = [data for path, data in calls if path.endswith("/pilot/event")][-1]
    assert event == {"event": "irrelevant"}
    with p.expect_response("**/api/pilot/event"):
        p.click("#done")
    assert [data for path, data in calls if path.endswith("/pilot/event")][-1] == {"event": "completed"}
    p.keyboard.press("Escape")
    p.click("#privacy")
    p.click("#revoke")
    expect(p.locator("#thread article")).to_have_count(0)
    assert not p.evaluate("localStorage.parthId")
    p.fill("#message", "I am worried")
    p.click("#send")
    expect(p.locator("#consent")).to_be_visible()
    p.close()
    print("PASS browser dictation opt-in, cancellation, editable transcript, feedback, revocation")

    p = new(320, 568)
    p.goto(url)
    p.click("#exploreTab")
    p.click("#listen")
    p.select_option("#language", "hi")
    p.fill("#message", "मुझे चिंता है")
    p.route("**/api/ask", lambda route: route.fulfill(status=429, json={}), times=1)
    p.click("#send")
    consent(p)
    expect(p.locator("#status")).to_contain_text("wait")
    expect(p.locator("#message")).to_have_value("मुझे चिंता है")
    p.click("#send")
    expect(p.locator("#thread article[lang=hi]")).to_be_visible()
    expect(p.locator("#thread details")).to_have_count(0)
    fits(p)
    p.click("#clear")
    p.fill("#message", "I am unsafe at home")
    p.click("#send")
    expect(p.get_by_text("Get help now", exact=True)).to_be_visible()
    expect(p.locator("#audio")).not_to_be_visible()
    assert [d for u, d in calls if u.endswith("/ask")][-1]["history"] == []
    p.close()
    print("PASS rate limit, retry, Hindi listening, clear and urgent response without playback")

    p = new(390, 844)
    p.route("**/healthz", lambda route: route.fulfill(json={"model": True}))
    fixture = {"kind":"answer","lang":"en","opening":"It sounds like the wait is hard.",
               "verses":[{"ref":"2.47","sanskrit":"कर्मण्येवाधिकारस्ते","transliteration":"karmaṇy-evādhikāras te",
                          "translation":"Source text fixture","translation_source":"Fixture",
                          "context":"Krishna speaks to Arjuna.","meaning":"Your effort is in your hands.",
                          "application":"Choose one topic to revise today."}],"speech":[]}
    p.route("**/api/voice", lambda route: route.fulfill(json={"transcript":"I worry about results.","answer":fixture}))
    p.goto(url)
    p.click("#exploreTab")
    expect(p.locator("#quick")).not_to_be_checked()
    p.check("#quick")
    p.click("#mic")
    consent(p)
    expect(p.locator("#status")).to_have_text("Listening…")
    p.wait_for_timeout(600)
    p.click("#mic")
    expect(p.locator("#thread details")).to_be_visible()
    assert calls[-1][0].endswith("/voice") and calls[-1][1]["reply_mode"]=="guide"
    expect(p.locator("#thread small")).not_to_be_visible()
    snapshot(p, "brief-mobile")
    p.click("summary")
    expect(p.locator("#thread small")).to_be_visible()
    p.click("#privacy")
    p.click("#revoke")
    expect(p.locator("#quick")).not_to_be_checked()
    assert p.evaluate("""async () => {
      const {pauseDetector}=await import('/static/audio.js');
      const detect=pauseDetector(), quiet=new Int16Array(512), voice=new Int16Array(512).fill(4000);
      for(let i=0;i<100;i++) if(detect(quiet)) return false;
      for(let i=0;i<16;i++) if(detect(voice)) return false;
      for(let i=0;i<43;i++) if(detect(quiet)) return false;
      return detect(quiet);
    }""")
    p.close()
    print("PASS opt-in one-turn voice, pause detection, compact reply and source disclosure")

    calls.clear()
    p = new(1280, 900)
    p.route("**/healthz", lambda route: route.fulfill(json={"model": True}))
    p.route("**/api/voice", lambda route: route.fulfill(json={"transcript": "A test transcript"}))
    p.goto(url)
    p.click("#exploreTab")
    p.click("#mic")
    consent(p)
    expect(p.locator("#status")).to_have_text("Listening…")
    p.click("#privacy")
    p.click("#decline")
    assert not any(u.endswith("/voice") for u, d in calls)
    p.click("#mic")
    expect(p.locator("#status")).to_have_text("Listening…")
    p.wait_for_timeout(850)  # collect enough real worklet frames from the fake microphone
    p.click("#mic")
    expect(p.locator("#message")).to_have_value("A test transcript")
    voice = [d for u, d in calls if u.endswith("/voice")][-1]
    assert voice["preview"] and "history" not in voice
    with wave.open(io.BytesIO(base64.b64decode(voice["audio"])), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
        assert 4000 <= wav.getnframes() <= 480000
    p.click("#clear")
    p.evaluate("() => {navigator.mediaDevices.getUserMedia = async () => {throw new Error('denied')}}")
    p.click("#mic")
    expect(p.locator("#status")).to_contain_text("Microphone unavailable")
    expect(p.locator("#message")).to_be_enabled()
    p.close()
    assert not issues, issues
    print("PASS AudioWorklet PCM, cancel and mocked transcription, no browser errors")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", action="store_true")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with server() as endpoint, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome" if args.chrome else None,
                                     args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
        try:
            exercise(browser, endpoint, args.screenshots)
        finally:
            browser.close()
