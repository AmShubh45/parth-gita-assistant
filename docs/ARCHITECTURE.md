# Parth engineering record

## Scope and traceability

Baseline is the uncommitted Parth pilot over v2 revision `4c4d304`. The release is a separate snapshot. It does not update the original checkout, public site, app hosting, payments, mobile stores or the broadcaster.

| User need | Implementation | Evidence |
|---|---|---|
| Review a voice question before sending | AudioWorklet records bounded mono WAV, preview API returns editable text | e2e_pilot.py, test_engine.py |
| Have a conversation without scripture | Listen mode, risk classification, short reply and verification | test_engine.py, test_pilot.py |
| Inspect a sourced answer | Topic matching, BM25, selection restricted to candidates, composition and verification | test_engine.py, test_retrieval_release.py |
| Handle errors without leaking personal content | Redacted validation, no API response caching, aggregate instrumentation, fallback | test_service.py, test_provider.py |
| Bound provider load | Request size, deadlines, concurrency cap, per-IP limits, daily reservations | test_service.py, load_pilot.py |
| Reproduce and roll back | Hash-locked runtime, CI, Docker and native checks | check_runtime.py, DEPLOY.md |

## Request flow

```text
Browser → HTTPS ingress → single FastAPI worker → local triage
  microphone → /api/voice → Gemini transcription → review or cancel
  confirmed text → /api/ask → intent and risk
    listen → reflection → verification
    guide  → BM25 + situation index → selection → composition → verification
  accepted text → signed speech item → /api/speak → WAV or device speech
  optional feedback → category only
Worker → SQLite (operation counts) + aggregate metrics
```

The server does not store a conversation database. The page sends up to two earlier user messages. Google processes content on the configured model path. Browser speech services may also process content. Cancelling a browser request cannot revoke data already transmitted. Treat all generated text as untrusted. The server validates required types and candidate IDs, renders exact source fields locally and returns local verses when generation fails. A model verifier can miss inaccurate interpretations. The system does not establish clinical safety or independent translation accuracy.

## Decisions

1. Keep the existing ranker and precompile patterns. The experimental candidate regressed on unseen examples. Use the frozen comparison before approving ranking changes.
2. Withhold BG 6.26, 6.31, 3.27 and 12.8 because of apparent OCR damage. The source preserves its original flags. 483 translations remain eligible. Check the original scans before restoring any entry.
3. Reuse a bounded provider connection pool for the worker lifetime. Limit answer generation to 60 seconds and speech synthesis to 35. A per-request deadline still wins over retries. No private answer cache is enabled in pilot mode.
4. Use one replica with a SQLite counter volume. IP limits are best effort behind shared networks. Before scaling, use a shared limiter and quota store. Keep provider quotas independent of app counters.
5. Keep legacy routes disabled. Consent is a browser control, not server authentication. Put an invite-only pilot behind a trusted access gateway before real users enter anything. An uploaded audio file, transcript or model instruction is never a source of authority for infrastructure operations.
