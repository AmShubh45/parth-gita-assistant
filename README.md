# Parth · Gita Sarathi

Parth is an India-focused web pilot for adults. **Talk to Parth** opens a continuous Gemini Live conversation after consent. Speak over playback to interrupt. **Explore the Gita** offers text and short recordings, source details and exact lookup such as BG 2.47. See the [verse audit](docs/VERSE-AUDIT.md) for important gaps in thematic matching. Use Hindi, Hinglish or English. The interface is in English. AI and OCR can be wrong. This is not an emergency or clinical service.

[Release evidence](docs/RELEASE.md) · [Deployment](docs/DEPLOY.md) · [Engineering decisions](docs/ARCHITECTURE.md) · [Retrieval benchmark](docs/retrieval.md) · [API operations](docs/service.md) · [Browser checks](docs/ui.md)

## Local preview

Use Python 3.12 from the unpacked project directory. The pilot has a small, hash-locked dependency set.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements-pilot.lock
PARTH_ENABLE_CLASSIC=0 PARTH_REQUIRE_AI=0 GEMINI_API_KEY="" python -m uvicorn parth.app:app --host 127.0.0.1 --port 8124 --no-access-log
```

Open [the preview](http://127.0.0.1:8124/). Without a key, the local search and listening prompts work. Browser speech services can still require a network connection. Keep real messages out of synthetic tests.

## Test and develop

In a separate development environment install `requirements-dev.txt`. The optional broadcaster in `live/` is a different service with its own tools and media dependencies. It is excluded from the pilot image.

```sh
python -m pytest -q --ignore=tests/test_live.py
python benchmarks/retrieval/run.py --split all --check
python scripts/load_pilot.py
python -m playwright install chromium
python scripts/e2e_pilot.py
```

For paid provider checks see [Deployment](docs/DEPLOY.md). No automatic test needs a live Gemini key. Keep secrets out of source control and CI artifacts.
