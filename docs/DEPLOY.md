# Deployment and rollback

## Preflight

Prepare a separate staging service. Use only synthetic prompts until the release checklist clears. Set a dedicated Gemini credential in the hosting secret manager, with provider quotas and a billing alert. Keep it out of Docker build arguments, logs, repository files and browser JavaScript. One app operation can use several requests. Keep one worker and one replica. Use a private writable volume for daily counters.

## Deployment options

- **Docker Compose.** Supply GEMINI_API_KEY through the shell environment. Run `docker compose config --quiet`, then `docker compose up --build -d`. Port 8000 binds to loopback. Put TLS and access control in front. The persistent named volume holds only usage counters. Verify volume permissions for UID 10001.
- **Render.** The free pilot blueprint uses no persistent disk. Set PARTH_PILOT_PASSWORD to a unique random secret and use username parth over HTTPS. Only health probes are anonymous. The instance may sleep or restart. All usage counters and request caps reset on a new process. Set provider-side limits before broader testing. Rotate the password to revoke access. Browser HTTP authentication may persist until private windows are closed.
- **Native Python.** Use the locked environment in the README. Set PARTH_ENABLE_CLASSIC=0, PARTH_REQUIRE_AI=1, PARTH_BUDGET_DB to a persistent writable file path, both PARTH_DAILY_AI_LIMIT and PARTH_DAILY_TTS_LIMIT to your selected limits, and GEMINI_API_KEY in the process manager. Start the following command under a non-root service account behind the gateway.

```sh
python -m uvicorn parth.app:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log --timeout-graceful-shutdown 75
```

Keep proxy timeouts above 75 seconds. Allow forwarded addresses only from verified upstream peers. Suppress payloads, request headers and query strings in edge logs. Ensure that two devices behind the ingress receive independent rate windows when appropriate. A public proxy accepting arbitrary client identity headers is unsuitable.

## Gate before traffic

1. Run the offline suite and build the image in CI. Run `python scripts/check_runtime.py http://127.0.0.1:8000` on an isolated no-key service with PARTH_REQUIRE_AI=0. It refuses a configured model.
2. On staging require both /healthz and /readyz to return 200 with model_configured true on readiness. Confirm /classic returns 404. Check persistence by restarting and verifying UTC counters. An environment variable alone cannot validate the provider.
3. Only with fresh billing authorization, run the following **local provider integration** test in a private Python 3.12 environment with the same settings and a separate temporary budget database. It exercises the application in process, not a remote deployment. Keep one ledger per approved run, never run concurrent writers. Each fresh ledger permits up to 12 requests including retries and one TTS attempt. Validate an actual HTTPS turn separately on staging.

```sh
python -m scripts.provider_smoke --ledger /tmp/parth-ledger.json --allow-generation
python scripts/usage_report.py /tmp/parth-ledger.json
```

4. Test the two modes and languages on physical devices using [the checklist](ui.md). Verify fallback on quota exhaustion, no microphone capture after cancellation, and a full voice preview, edit and playback. Review failed retrieval cases with bilingual readers. Confirm the service privacy notice and safety routing with the pilot owner.
5. Admit a small opt-in cohort only after those gates pass. Check error rates, fallback counts, feedback categories and provider spend. Cumulative metrics appear on traffic roughly every 60 seconds and reset on restart. Inspect provider invoices separately. Do not enable raw transcript logging.

## Stop and recover

Remove access immediately for exposed content, a wrong source quotation, an unsafe response or uncontrolled spend. Set both daily limits to zero and restart to stop paid pilot calls. If the key is compromised revoke it at the provider. Roll back to the previous tested image digest or release directory, retaining the same counter volume. On a first launch with no previous image, keep the service private. Recheck readiness, safety fixtures, source fidelity and quota persistence before restoring access. Do not delete usage data to reset an incident.
