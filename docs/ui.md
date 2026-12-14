# Parth browser release checks

Use the root route over HTTPS. Keep `PARTH_ENABLE_CLASSIC=0` for the pilot. The older interface and broadcast features have a different data flow. This checklist covers the pilot only.

## Talk to Parth

The default mode streams microphone PCM through the pilot server to Gemini Live after explicit consent and a tap. The browser exchanges a single-use, 25-second ticket for a socket session. Use one worker and a same-origin WebSocket proxy. Mute disables the audio track and sends silence. Sustained loud microphone input stops queued playback locally. Provider interruption also clears playback. Backgrounding, switching modes and ending a call stop the tracks. Captions start hidden. Check headphones and speakerphone separately on actual devices.

Calls last up to five minutes with two concurrent slots. PARTH_TALK_SESSIONS defaults to eight starts per UTC day. A restart can reset counts on ephemeral hosting. PARTH_ENABLE_TALK=0 disables new tickets. Audio usage may incur charges. Live speech is generated directly and can precede transcription or risk detection. A related passage is a search result, not verification of a spoken response.

## Explore the Gita

- Before consent, the page loads its own assets and checks the model configuration at `/healthz`. Help is accessible without sending a message. Consent is local to the page and requires self-attestation. This is not age verification.
- Messages include up to two previous user messages as context. An urgent response clears the context. Urgent turns skip playback. Clear removes the page’s conversation and cancels pending interactions. Privacy → Withdraw and clear also resets the completion preference, disables browser dictation and requires consent again. Neither action can recall already transmitted data or revoke system microphone permissions.
- On the configured voice path the page records up to 30 seconds of mono 16 kHz PCM. Stop or automatic expiry submits a WAV for transcription. Cancel before submission discards it. A transcript is editable before asking for a reply. An urgent result shows support guidance directly. Browser dictation in preview requires a separate opt-in and can transmit audio immediately to the browser provider. Speech playback can use the device speech service.
- Feedback sends only the selected category. With measurement enabled, Done also sends a completion event. The pilot stores no device identifier. Explain provider retention and deployment logging practices to the pilot cohort before collecting real feedback.
- Spoken answers can be paused or stopped during playback. Switching tabs stops playback and cancels microphone capture. Browser policy may still require a manual tap on Play reply.
- The controls use English. Messages support Hindi, Hinglish and English. Verse details distinguish Sanskrit, transliteration and the OCR-checked English translation. OCR and AI responses can contain errors.

## Repeatable acceptance run

From the project root, with the development dependencies installed, run one of these commands.

```sh
python scripts/e2e_pilot.py --chrome
# Or, with Playwright Chromium installed
python scripts/e2e_pilot.py
```

The script starts a temporary loopback server without Gemini credentials and uses synthetic prompts. Playwright checks mobile and desktop layouts, consent denial and withdrawal, microphone cancellation and permission errors, rate limiting and retry, feedback payloads, Hindi listening, urgent replies and pause/resume controls. It runs a real AudioWorklet against a fake microphone and inspects the WAV. Speech recognition, synthesis and the transcription endpoint are simulated. Add `--screenshots /tmp/parth-preview` for a local visual review using test content.

## Physical device checks before public release

Record OS, browser version and pass/fail for Android Chrome and iPhone Safari. Use a staging key and synthetic content only. Do not log conversations or recordings.

1. With a screen reader, reach Get help and return to the composer. Verify the language picker, mode buttons, dialogs, focus order and spoken response announcement. Repeat at enlarged text size and landscape orientation.
2. Deny the mic, type a message and confirm the app remains usable. Restore access, cancel halfway and verify no upload. Repeat while switching apps and while a phone call interrupts capture.
3. Speak samples in all three supported languages. Edit the transcript, submit it, play the answer, pause, resume and stop. Confirm the device releases the microphone. Check short clips, the 30-second cutoff and Bluetooth output.
4. On a slow network interrupt transcription, answer generation and playback separately. Confirm cancellation, error messages and retry. Verify that an urgent synthetic fixture displays support with no recitation or autoplay.
5. Clear and withdraw consent, reload, then inspect the page and storage. Ensure earlier content does not reappear and a fresh interaction requires consent.

## Short replies and optional pause-to-send

By default a recording still produces an editable transcript. With server voice available, the user may explicitly select **Send after a pause**. A microphone tap then records one turn. After about 300 ms of detected speech and 1.4 seconds of quiet, a tap to finish, or the 30-second limit, the page submits one recording without transcript review. The choice is off on a new page and resets on withdrawal. The browser never silently starts the next recording. A noisy room or a long hesitation can interfere with pause detection. Use review mode when accuracy matters.

The fast path sends `preview: true` plus a `reply_mode` and recent context to /api/voice. Urgent messages stop at triage. Otherwise the server reuses its transcription and intent analysis, accounts for both operations and returns the transcript and checked reply together. There is no additional /api/ask submission. Playback still waits for a complete response. This is turn-based audio, without streaming or continuous two-way speech.

On English guidance, a single constrained model response chooses a listed verse and drafts the explanation. An independent verification request still precedes rendering. Short answers surface one takeaway and one suggested action. Source text, translation and context stay behind View source. When generation fails, a supported verse can display a clearly identified prewritten reflection. Other fallback verses remain visible so the user still has something to read.
