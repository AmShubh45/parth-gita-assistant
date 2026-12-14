FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PARTH_ENABLE_CLASSIC=0 PARTH_REQUIRE_AI=1 PORT=8000
COPY requirements-pilot.lock .
RUN python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: --require-hashes -r requirements-pilot.lock \
    && python -m pip check \
    && mkdir /data && chown 10001:10001 /data
COPY parth/ parth/
COPY kb/ kb/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/readyz',timeout=3)"
CMD ["sh", "-c", "exec python -m uvicorn parth.app:app --host 0.0.0.0 --port \"$PORT\" --workers 1 --ws-max-size 16384 --ws-max-queue 8 --no-access-log --timeout-graceful-shutdown 75"]
