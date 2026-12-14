# Parth API operations

## Deployment contract

Run one Uvicorn worker on one replica. Terminate TLS at the trusted ingress. Enforce request rate and size limits there, disable raw access logging in Uvicorn (`--no-access-log`), and exclude query strings, bodies, headers and transcripts from proxy logs and error reporting. Configure `FORWARDED_ALLOW_IPS` with the verified addresses of the immediate proxy peers. If those addresses are unknown, leave forwarded headers untrusted and expect clients behind one proxy to share rate limits. Verify this in staging before opening access. Do not assume IP limits identify distinct users.

| Configuration | Effect |
|---|---|
| `PARTH_ENABLE_CLASSIC=0` | Pilot profile. Blocks the legacy interface, Live sessions, query-string search, stream recitation and legacy feedback. Default 1 supports local legacy development. |
| `PARTH_REQUIRE_AI=1` | Readiness requires a configured provider key. Default 0 allows offline verse retrieval. |
| `PARTH_BUDGET_DB` | Optional SQLite path on a writable, persistent local volume, e.g. `/data/usage.db`. Provision the parent folder before startup. |
| `PARTH_DAILY_AI_LIMIT` | Default 300. A transcription preview and a confirmed model-assisted answer each use one unit. |
| `PARTH_DAILY_TTS_LIMIT` | Default 600. One unit per attempted speech piece with a configured provider. |
| `PARTH_MAX_INFLIGHT` | Default 16 simultaneous API requests per process, including uploads. Additional requests receive 503. |
| `PARTH_ANSWER_TIMEOUT` | Default 60 seconds. On expiry the app retries with local retrieval or the listening fallback. |
| `PARTH_DAILY_VOICE_LIMIT` | Legacy only. Default 100 new Live sessions. A session allows one ordered attempt per alternate model within 60 seconds, bound to its client address. |
| `PARTH_LIVE_AI_LIMIT` and `PARTH_LIVE_TTS_LIMIT` | Legacy broadcaster only. Default 100 and 300 respectively, requiring the separate broadcaster token. |

GET `/healthz` checks liveness and indicates whether a model is configured. GET `/readyz` checks that the knowledge base has at least 480 usable verses, pilot files exist, the counter store is readable and the optional key requirement is met. No probe calls the provider. A passing probe does not establish a valid key, supported model, writable volume, available quota or successful audio playback.

Daily limits use UTC. SQLite stores a bucket name, date and integer count, and reserves each operation atomically. A failed reservation denies model use. Without persistent storage a restart or redeploy can reset quotas. The in-memory rate windows and retry tickets always reset. These limits count operations, not provider calls or money. The answer pipeline can invoke multiple models and retry. Set separate provider-side limits and alerts. Do not share an unrestricted key between apps.

## HTTP checks

- Pilot text requests use `POST /api/ask` with `{"question":"I feel angry","mode":"guide"}`. The other mode is `listen`. A maximum of six history strings is accepted. Only the last two nonblank messages, truncated to 300 characters each, are forwarded.
- `POST /api/voice` requires `preview: true` with base64, 16 kHz mono 16-bit PCM WAV data, 0.25 to 34 seconds. Review the transcript before submitting a separate text turn. Transcription has a 25-second deadline and speech generation has a 35-second deadline. A 204 speech response means the browser can offer a fallback.
- API upload time is bounded at 15 seconds. Request bodies are limited to 64,000 bytes or 1,600,000 bytes for voice. Validation errors omit submitted values. The pilot does not cache answers or speech. API responses carry no-store headers.
- Per-address limits per minute are 8 questions, 6 transcription requests, 40 speech requests and 60 events. Urgent text triage runs before the question quota. Clients still need local support information for outages and overload. Do not rely on the app for emergency response.
- Event logs retain only enumerated event names. Metrics record aggregate route, status, duration, provider, usage and answer-kind counters. Restrict log access and retention. Do not enable request or provider debug tracing on real conversations.

## Local load check

Run `python scripts/load_pilot.py` in the project environment. The harness creates a temporary SQLite counter database, disables legacy routes, clears service credentials, and substitutes a scripted model and HTTP transport for speech. Each external operation is simulated with 10 ms sleep. It executes a full WAV preview, a confirmed guide answer, and signed speech generation per session. Each wave uses fresh synthetic client addresses. One warm-up is excluded. The run aborts on HTTP errors, incorrect grounding, missing WAV output or mismatched quota totals.

Measured on macOS, Python 3.12.16. The [machine-readable report](load-pilot.json) contains nearest-rank percentiles for 20 waves per concurrency level.

| Concurrent sessions | Successful turns | Failures | Through answer p95 | Through WAV p50 | Through WAV p95 |
|---:|---:|---:|---:|---:|---:|
| 1 | 20 | 0 | 64.09 ms | 85.50 ms | 87.34 ms |
| 5 | 100 | 0 | 70.69 ms | 78.96 ms | 87.48 ms |
| 10 | 200 | 0 | 78.65 ms | 87.03 ms | 92.08 ms |

These are in-process ASGI timings with one repeated synthetic scenario, no user review delay, no socket overhead, and zero real provider calls. They cannot predict deployed capacity, real first-audio latency, model quality, speech accuracy or cost. Repeat with approved synthetic traffic on staging to measure those separately. Stop on unexpected provider spend, any ungrounded quotation or unexpected logging of personal content.
