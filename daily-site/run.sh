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
python3 collect_wechat.py || true  # wechat.xml, from the accounts in wechat.txt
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

# The forum overview and the page of open-source projects are made at the same time as the issue, and can fail
# without harming it.
extra() {
    timeout --signal=TERM --kill-after=30s 1200s \
        docker compose run --rm -T -v "$SITE/feeds:/feeds:ro" -v "$SITE/local:/local:ro" -e PYTHONPATH=/app \
        --entrypoint .venv/bin/python horizon "/local/$1.py" </dev/null
}
extra forum > "$SITE/logs/forum.log" 2>&1 &
forum=$!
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

forum_code=0
wait "$forum" || forum_code=$?
cat "$SITE/logs/forum.log"
[ "$forum_code" = 0 ] || echo "WARNING: no forum overview today" >&2
projects_code=1
if [ -n "${projects:-}" ]; then
    projects_code=0
    wait "$projects" || projects_code=$?
    cat "$SITE/logs/projects.log"
    [ "$projects_code" = 0 ] || echo "WARNING: no page of open-source projects today" >&2
fi

# Horizon saves briefings readable only by the container user; let the server user read them too.
# After a good run, also update the website in data/html.
docker compose run --rm -T -v "$SITE/local:/local:ro" -e RUN_CODE="$code" -e FORUM_CODE="$forum_code" -e PROJECTS_CODE="$projects_code" --entrypoint sh horizon -c '
    chmod g+r data/summaries/*.md
    [ "$FORUM_CODE" != 0 ] || .venv/bin/python /local/forum_page.py
    [ "$PROJECTS_CODE" != 0 ] || .venv/bin/python /local/projects_page.py
    [ "$RUN_CODE" != 0 ] || .venv/bin/python /local/make_html.py' </dev/null || echo "WARNING: could not make the HTML page" >&2
exit "$code"
