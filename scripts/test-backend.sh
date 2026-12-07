#!/bin/sh
# make test-backend: линт и SQLite, затем миграции + RLS на одноразовом PostgreSQL.
case "${1:-all}" in
  all) exec sh "$(dirname "$0")/test-stack.sh" test ;;
  postgres) exec sh "$(dirname "$0")/test-stack.sh" test-postgres ;;
  *) echo 'Usage: scripts/test-backend.sh [all|postgres]' >&2; exit 2 ;;
esac
