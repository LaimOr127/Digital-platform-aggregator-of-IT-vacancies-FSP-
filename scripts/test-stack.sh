#!/bin/sh
set -eu

usage() {
  echo 'Usage: scripts/test-stack.sh new | test | test-postgres | COMMAND PROJECT'
  echo 'Commands: config, up, urls, migrate, probe, check-empty, logs, down, reset, destroy'
}

cd "$(dirname "$0")/.."
SOURCE_DIR=$(pwd -P)
STATE_ROOT=${TMPDIR:-/tmp}/itmatch-qa
umask 077

new_project() {
  suffix=$(openssl rand -hex 10)
  PROJECT=itmatch-qa-$suffix
  RUN_DIR=$STATE_ROOT/$PROJECT
  mkdir -p "$STATE_ROOT"
  mkdir "$RUN_DIR"
  printf '%s\n' "$SOURCE_DIR" > "$RUN_DIR/source"
  {
    printf 'QA_PROJECT=%s\n' "$PROJECT"
    printf 'DB_NAME=itmatch_%s_test\n' "$suffix"
    printf 'DB_OWNER_USER=itmatch_owner\nAPP_DB_USER=itmatch_app\nAPP_ENV=dev\n'
    for key in DB_OWNER_PASSWORD APP_DB_PASSWORD JWT_SECRET FIELD_ENCRYPTION_KEY PASSPORT_SIGNING_KEY FSP_API_KEY; do
      value=$(openssl rand -hex 32)
      printf '%s=%s\n' "$key" "$value"
    done
  } > "$RUN_DIR/settings"
}

select_project() {
  PROJECT=$1
  if ! printf '%s\n' "$PROJECT" | grep -Eq '^itmatch-qa-[0-9a-f]{20}$'; then
    echo 'Expected a project ID returned by test-stack.sh new.' >&2
    exit 2
  fi
  RUN_DIR=$STATE_ROOT/$PROJECT
  if [ ! -f "$RUN_DIR/settings" ] || [ "$(cat "$RUN_DIR/source")" != "$SOURCE_DIR" ]; then
    echo "No test state for $PROJECT in this checkout." >&2
    exit 2
  fi
}

clean_env() {
  env -i PATH="$PATH" SYSTEMROOT="${SYSTEMROOT:-${SystemRoot:-}}" \
    TEMP="${TEMP:-${TMPDIR:-/tmp}}" TMP="${TMP:-${TMPDIR:-/tmp}}" HOME="$RUN_DIR" "$@"
}

docker_cli() {
  clean_env docker --config "$RUN_DIR" "$@"
}

compose_base() {
  docker_cli compose --env-file "$RUN_DIR/settings" --project-name "$PROJECT" \
    -f deploy/compose.base.yml -f deploy/compose.db.yml -f deploy/compose.migrate.yml \
    -f deploy/compose.api.yml -f deploy/compose.worker.yml -f deploy/compose.web.yml \
    -f deploy/compose.proxy.yml "$@"
}

compose() {
  compose_base -f deploy/compose.fsp-mock.yml -f deploy/compose.qa.yml "$@"
}

url() {
  address=$(compose port proxy "$1")
  case "$address" in
    127.0.0.1:[1-9]*) printf 'http://%s\n' "$address" ;;
    *) echo "No loopback binding for proxy port $1 in $PROJECT." >&2; return 1 ;;
  esac
}

web_urls() {
  web_url=$(url 80)
  mail_url=$(url 8025)
}

http() {
  curl -q --noproxy '*' --fail --silent --show-error --max-time 5 "$@"
}

require_browser_engine() {
  engine=$(docker_cli version --format '{{.Server.Version}}')
  # Older engines can expose loopback-published ports to neighbors on the LAN.
  if ! [ "${engine%%.*}" -ge 28 ] 2>/dev/null; then
    echo 'The browser stack requires Docker Engine 28 or newer for loopback port isolation.' >&2
    return 1
  fi
}

up() {
  compose build api web fsp-mock
  compose up -d --no-deps proxy
  web_urls
  # The worker puts the already allocated browser URL in confirmation emails.
  printf 'PUBLIC_URL=%s\n' "$web_url" > "$RUN_DIR/browser-url"
  compose --env-file "$RUN_DIR/browser-url" up -d --no-build --wait --wait-timeout 180
  http "$web_url/api/v1/health/ready"
  printf '\n'
  http "$web_url/" >/dev/null
  http "$mail_url/readyz" >/dev/null
  printf 'Project %s\nWeb %s\nMailpit %s\nRevision %s\n' "$PROJECT" "$web_url" "$mail_url" "$(git rev-parse HEAD)"
}

destroy() {
  compose --profile test down --volumes || return
  for image in api web fsp-mock backend-test; do
    if docker_cli image inspect "$PROJECT/$image:local" >/dev/null 2>&1; then
      docker_cli image rm "$PROJECT/$image:local" >/dev/null || return
    fi
  done
  rm -f "$RUN_DIR/source" "$RUN_DIR/settings" "$RUN_DIR/browser-url" || return
  rmdir "$RUN_DIR" 2>/dev/null || true
}

check_empty() {
  web_urls
  row=$(compose exec -T db sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAX \
    -c "SELECT current_database(), (SELECT count(*) FROM users), (SELECT count(*) FROM outbox_messages)"')
  expected_db="itmatch_${PROJECT#itmatch-qa-}_test"
  [ "$row" = "$expected_db|0|0" ] || { echo 'Database is not empty or belongs to another project.' >&2; return 1; }
  messages=$(http "$mail_url/api/v1/messages?limit=1")
  printf '%s\n' "$messages" | grep -Eq '"total"[[:space:]]*:[[:space:]]*0([[:space:]]*[,}])'
  printf 'Clean database and inbox for %s\n' "$PROJECT"
}

test_cleanup() {
  status=$?
  trap - EXIT
  if ! destroy; then
    echo "Cleanup failed. Run scripts/test-stack.sh destroy $PROJECT." >&2
    [ "$status" -ne 0 ] || status=1
  fi
  exit "$status"
}

command=${1:-}
case "$command" in
  new)
    [ "$#" = 1 ] || { usage >&2; exit 2; }
    new_project
    printf '%s\n' "$PROJECT"
    exit
    ;;
  test|test-postgres)
    [ "$#" = 1 ] || { usage >&2; exit 2; }
    new_project
    trap test_cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    compose build backend-test
    if [ "$command" = test ]; then
      echo '== SQLite'
      docker_cli run --rm --network none "$PROJECT/backend-test:local"
    fi
    printf '== PostgreSQL / %s\n' "$PROJECT"
    compose up -d --wait --wait-timeout 120 db
    compose run --rm -T --no-deps backend-test pytest -q -p no:cacheprovider --cov
    exit
    ;;
  -h|--help) usage; exit ;;
esac

[ "$#" = 2 ] || { usage >&2; exit 2; }
select_project "$2"
case "$command" in
  config)
    compose config --quiet
    compose_base -f deploy/compose.fsp-mock.yml -f deploy/compose.dev.yml config --quiet
    compose_base -f deploy/compose.prod.yml config --quiet
    ;;
  up) require_browser_engine; up ;;
  urls) web_urls; printf '%s\n%s\n' "$web_url" "$mail_url" ;;
  migrate)
    compose up -d --wait --wait-timeout 120 db
    compose build api
    compose run --rm -T --no-deps migrate
    compose exec -T db sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAX -c "SELECT current_database(), version_num FROM alembic_version"'
    ;;
  probe)
    web_urls
    clean_env MAIL_URL="$mail_url" SMOKE_MAIL_LINK_BASE="$web_url" SMOKE_REQUIRE_FSP_MOCK=1 \
      sh scripts/smoke.sh "$web_url"
    clean_env sh scripts/check-db.sh --env-file "$RUN_DIR/settings" docker --config "$RUN_DIR" compose \
      --env-file "$RUN_DIR/settings" --project-name "$PROJECT" -f deploy/compose.base.yml \
      -f deploy/compose.db.yml
    ;;
  check-empty) check_empty ;;
  logs) compose ps -a; compose logs --no-color --tail=100 ;;
  down) compose down ;;
  reset) require_browser_engine; compose down --volumes; up ;;
  destroy) destroy ;;
  *) usage >&2; exit 2 ;;
esac
