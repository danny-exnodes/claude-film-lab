# Film Lab review web app (tools/review/README.md). Standard-library Python only: no pip, no npm, no CDN.
# Build context: tools/review/ (docker compose -f tools/review/docker-compose.yml up -d --build).
# web/vendor/three/ must be filled first: python tools/review/vendor_three.py --from <three package dir>.
FROM python:3.13-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# A fixed non-root user; /data is the named volume that holds the SQLite database (owned by that user).
RUN addgroup -S -g 10001 review \
 && adduser -S -D -H -u 10001 -G review review \
 && mkdir -p /data /media /app \
 && chown review:review /data

WORKDIR /app
# Every file COPYed here must be admitted by .dockerignore (tests/test_review.py TestContainerFiles checks it).
COPY --chown=root:root server.py tags.json pipelines.json /app/
COPY --chown=root:root web /app/web
# Fail the build early when three.js is not vendored (the build, model and timeline pages would not load):
# the files of vendor_three.py FILES (a test keeps this list equal).
RUN for f in build/three.module.js build/three.core.js examples/jsm/loaders/GLTFLoader.js \
             examples/jsm/controls/OrbitControls.js examples/jsm/utils/BufferGeometryUtils.js \
             examples/jsm/utils/SkeletonUtils.js; do \
      test -s "/app/web/vendor/three/$f" || { echo "missing web/vendor/three/$f: run python tools/review/vendor_three.py --from <three package dir>" >&2; exit 1; }; \
    done

USER review
EXPOSE 8790 8791
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=4s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import json,urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8790/api/health', timeout=3); sys.exit(0 if json.load(r).get('ok') else 1)"]

CMD ["python", "/app/server.py", "--db", "/data/review.db", "--media", "/media", "--web", "/app/web", "--quiet"]
