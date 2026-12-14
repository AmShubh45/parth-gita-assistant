# Parth · Release candidate 1

**14 December 2026 · Private staging only. Public launch is on hold.** This package contains the web pilot, tests, deployment configuration and reproducible benchmarks. The original pilot workspace and remote repository remain unchanged.

## Evidence

| Check | Observed result |
|---|---|
| Python 3.12.16 full suite | 194 passed with FFmpeg, ffprobe and FriBidi available, including legacy broadcast tests |
| Clean deployment runtime | Installed 17 hash-locked packages. Uvicorn startup, readiness, static assets, private pilot routes and both no-key modes passed on loopback |
| Desktop and mobile layout | Chrome at 320, 390 and 1280 px passed consent, cancel, permission denial, transcript editing, playback controls, feedback and clearing. Simulated microphone and browser speech |
| Local load | 320 of 320 simulated voice turns completed at 1, 5 and 10 concurrent sessions. At 10 sessions, p95 through WAV was 92.08 ms. The provider was mocked |
| Retrieval | 336 frozen prompts reproduced. The chosen algorithm matched legacy rankings. On held-out answerable prompts, 34/75 had a target in the top five vs 14/75 for BM25 alone. Labels are provisional |
| Source integrity | 483 of 701 entries have an eligible translation. Four damaged OCR entries were withheld. Source field equality is tested, interpretation quality needs review |
| Deployment infrastructure | Dockerfile, Compose, Render blueprint and CI included. Docker engine unavailable locally. No cloud service provisioned or publicly deployed |

## Live provider evidence

The approved tests used 16 generation attempts including two speech attempts. All inputs were synthetic. Requests with uncertain delivery were counted. The following observations describe pre-release routes, not service-level objectives.

| Run | What happened |
|---|---|
| Initial, 7 attempts | Guidance timed out at 35s. Listening returned a generated, checked reply in 19.3s. Speech connection timed out and the API returned 204 for browser fallback |
| Connection pool, 4 further attempts | Guidance timed out at 35s. Speech produced a 15.8s WAV in 24.74s. No live transcription was run |
| Guidance only, 5 further attempts | A 503 triggered a successful alternate selection call. The writer timed out and its retry exhausted the 60s deadline. All three guidance turns displayed the exact BG 2.47 source fallback |

No live guidance run completed generation and verification. The release now tries Gemini 3.5 Flash Lite first for composing and Gemini 3.1 Flash Lite first for verification. The heavier models stalled in live tests. The new pairing passed HTTP fixture tests for both acceptance and rejection. Its live behavior, including listening with the changed verifier, remains unverified. No live calls followed the cap.

The [usage report](usage.json) includes token counts for 10 of 16 attempts. Six attempts have no complete usage record. Missing usage does not establish zero cost. To estimate metered cost, use scripts/usage_report.py with the provider's project-specific rates. Confirm actual spend on the invoice. Never extrapolate billing or production throughput from the mock run.

## Release gate

1. Build the container in CI, verify persistent counters and proxy limits on a private HTTPS deployment, and rehearse rollback. The native Python path was tested locally.
2. With a new explicit test allowance, check the final model pairing on synthetic English, Hindi and Hinglish prompts. Require an actual verified answer with a matching citation. Record latency, fallbacks and provider cost. Check transcription and playback through the entire voice path.
3. Complete [device tests](ui.md) on Android Chrome and iOS Safari. Have bilingual reviewers independently assess retrieval, translation, unsupported requests, tone and safety. The current raw Hindi top-five score of 8/25 warrants particular attention.
4. Resolve review failures and confirm access control, data retention and spending limits before inviting users. Do not count fallback verses as generated answers or promote the service on the basis of this small synthetic study.

[Deployment and rollback](DEPLOY.md) · [Design decisions](ARCHITECTURE.md) · [Benchmark analysis](retrieval.md) · [API and load test](service.md)
