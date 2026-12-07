#!/bin/sh
# Проверка прав роли приложения в работающей БД: make check-db
# Ожидается: роль приложения подключается к своей БД, но не может менять схему и заходить в служебные БД.
set -u
if [ "${1:-}" = --env-file ]; then
  env_file=$2
  shift 2
else
  : "${DC:?нужна переменная DC (команда docker compose), запускайте через make check-db}"
  env_file=.env
  # The legacy Makefile passes a space-separated Compose command.
  # shellcheck disable=SC2086
  set -- $DC
fi
val() { grep "^$1=" "$env_file" | cut -d= -f2-; }
U="$(val APP_DB_USER)"; P="$(val APP_DB_PASSWORD)"; DB="$(val DB_NAME)"
q() {
  database=$1 sql=$2 password=$3
  shift 3
  "$@" exec -T -e PGPASSWORD="$password" db psql -h 127.0.0.1 -U "$U" -d "$database" -v ON_ERROR_STOP=1 -tAc "$sql" 2>&1
}
fail=0
out="$(q "$DB" "SELECT 1" "$P" "$@")"
[ "$out" = "1" ] && echo "  OK   роль приложения подключается к $DB" || { echo "  FAIL подключение: $out"; fail=1; }
out="$(q "$DB" "BEGIN; CREATE TABLE _probe(id int); ROLLBACK" "$P" "$@")"
echo "$out" | grep -q "permission denied" && echo "  OK   роль приложения не может менять схему" || { echo "  FAIL DDL разрешён: $out"; fail=1; }
out="$(q postgres "SELECT 1" "$P" "$@")"
echo "$out" | grep -q "permission denied" && echo "  OK   нет доступа к служебной БД postgres" || { echo "  FAIL доступ к postgres: $out"; fail=1; }
out="$(q "$DB" "SELECT 1" wrong "$@")"
echo "$out" | grep -q "password authentication failed" && echo "  OK   неверный пароль отклоняется" || { echo "  FAIL неверный пароль: $out"; fail=1; }
out="$(q "$DB" "SELECT count(*) FROM alembic_version" "$P" "$@")"
[ "$out" = "1" ] && echo "  OK   миграции применены" || { echo "  FAIL миграции: $out"; fail=1; }
out="$(q "$DB" "SELECT count(*) FROM pg_class WHERE relrowsecurity AND relname IN ('candidate_profiles','profile_skills','vacancies','vacancy_skills')" "$P" "$@")"
[ "$out" = "4" ] && echo "  OK   RLS включён на таблицах профилей и вакансий" || { echo "  FAIL RLS: $out"; fail=1; }
out="$(q "$DB" "SELECT count(*) FROM candidate_profiles" "$P" "$@")"
[ "$out" = "0" ] && echo "  OK   без контекста пользователя профили не видны (RLS)" || { echo "  FAIL RLS пропускает: $out"; fail=1; }
out="$(q "$DB" "BEGIN; DELETE FROM audit_log; ROLLBACK" "$P" "$@")"
echo "$out" | grep -q "permission denied" && echo "  OK   аудит нельзя удалить" || { echo "  FAIL аудит изменяем: $out"; fail=1; }
exit $fail
