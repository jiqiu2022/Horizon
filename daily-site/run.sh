#!/usr/bin/env bash
# Download the Linux.do feeds, then run Horizon once in its container.
# local/horizon_go.py adds the headers OpenCode Go requires.
# Usage: daily-site/run.sh [horizon options, e.g. --hours 24]
#
# Linux.do's Cloudflare rules reject Horizon's Python HTTP client but accept curl, so curl
# fetches those feeds and the container reads them from 127.0.0.1:8765 (not exposed).
set -euo pipefail
cd "$(dirname "$0")"
SITE=$PWD
mkdir -p feeds logs

fetch() {
    # Remove the old copy first: a failed download must show up as a failed source, not old news.
    rm -f "feeds/$1"
    if curl -fsS -m 30 --retry 2 -A "Horizon/2.1.0 (+https://github.com/Thysrael/Horizon)" -o "feeds/$1.tmp" "$2"; then
        mv "feeds/$1.tmp" "feeds/$1"
    else
        rm -f "feeds/$1.tmp"; echo "WARNING: could not download $2" >&2
    fi
}
fetch linuxdo-top.xml "https://linux.do/top.rss?period=daily"
sleep 2
python3 collect_linuxdo.py || true  # linuxdo-all.xml and linuxdo-news.xml, in about 2 minutes
python3 local/drop_repeats.py feeds/linuxdo-top.xml feeds/linuxdo-news.xml || true
python3 collect_nodeseek.py || true  # cron keeps the rest of the day; see README.md
python3 collect_wechat.py || true  # wechat.json, from the accounts in wechat.txt and from Doonsec
[ ! -f state/github.json ] || timeout 120 python3 collect_github.py || true  # adds what today's posts link to; cron does the rest

cd ..  # docker-compose.yml is in the repository root

# Pictures need Pillow, which Horizon's image does not have: add it once, and again when that image or the
# Dockerfile changes. Without it the issue has no pictures.
image=$(docker compose config --images | head -n 1)
made_from="$(docker image inspect -f '{{.Id}}' "$image" 2>/dev/null || true) $(cksum < "$SITE/Dockerfile")"
if [ "$(docker image inspect -f '{{index .Config.Labels "made-from"}}' "$image-daily" 2>/dev/null)" = "$made_from" ] ||
    timeout 300 docker build -q --provenance=false --build-arg "HORIZON=$image" --label "made-from=$made_from" \
        -t "$image-daily" - < "$SITE/Dockerfile" >/dev/null; then
    export COMPOSE_FILE=docker-compose.yml:daily-site/compose.yml HORIZON_IMAGE="$image-daily"
else
    echo "WARNING: could not add Pillow to $image; this issue will have no pictures" >&2
fi

# The forum overview, the servers NodeSeek is watching, and the choice of open-source projects are made at the same
# time as the issue, and can fail without harming it.
extra() {
    timeout --signal=TERM --kill-after=30s "${LIMIT:-1200s}" \
        docker compose run --rm -T -v "$SITE/feeds:/feeds:ro" -v "$SITE/local:/local:ro" -e PYTHONPATH=/app \
        --entrypoint .venv/bin/python horizon "/local/$1.py" </dev/null
}
extra forum > "$SITE/logs/forum.log" 2>&1 &
forum=$!
extra machines > "$SITE/logs/machines.log" 2>&1 &
machines=$!
if [ -f "$SITE/feeds/github.json" ]; then  # written by collect_github.py, which cron runs; see README.md
    extra projects > "$SITE/logs/projects.log" 2>&1 &
    projects=$!
fi

code=0
# shellcheck disable=SC2016  # expanded inside the container
timeout --signal=TERM --kill-after=60s 3600s \
    docker compose run --rm -T -v "$SITE/feeds:/feeds:ro" -v "$SITE/local:/local:ro" -v "$PWD/profiles:/app/profiles:ro" -e PYTHONPATH=/app \
    -e HORIZON_CMD="${HORIZON_CMD:-.venv/bin/python /local/horizon_go.py}" \
    --entrypoint sh horizon -c '
        .venv/bin/python -m http.server 8765 --bind 127.0.0.1 --directory /feeds >/dev/null 2>&1 &
        for _ in 1 2 3 4 5 6 7 8 9 10; do
            .venv/bin/python -c "import socket; socket.create_connection((\"127.0.0.1\", 8765), 1)" 2>/dev/null && break
            sleep 0.5
        done
        exec $HORIZON_CMD "$@"' sh "$@" || code=$?

wait "$forum" || echo "WARNING: no forum overview today" >&2
cat "$SITE/logs/forum.log"
wait "$machines" || echo "WARNING: no servers and lines today" >&2
cat "$SITE/logs/machines.log"
if [ -n "${projects:-}" ]; then
    wait "$projects" || echo "WARNING: no open-source projects today" >&2
    cat "$SITE/logs/projects.log"
fi
if [ -f "$SITE/feeds/wechat.json" ]; then  # after the others: it leaves out what the news and the forums tell
    extra wechat 2>&1 || echo "WARNING: no WeChat articles today" >&2
fi
LIMIT=180s extra kinds 2>&1 || echo "WARNING: the news and the WeChat articles are not sorted by type today" >&2

# Horizon saves briefings readable only by the container user; let the server user read them too.
# Then put everything that was made today on the website in data/html; what failed is missing there and says so.
docker compose run --rm -T -v "$SITE/local:/local:ro" --entrypoint sh horizon -c '
    chmod g+r data/summaries/*.md
    exec .venv/bin/python /local/board.py' </dev/null || echo "WARNING: could not make the HTML page" >&2
exit "$code"
