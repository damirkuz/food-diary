#!/usr/bin/env bash
# Ставит ключи FatSecret Platform API в Secret food-diary-secret (prod и test).
#
# Ключи берутся из переменных окружения либо из .env в корне репозитория
# (.env в .gitignore, шаблон с описанием — в .env.example):
#   FATSECRET_CLIENT_ID=...
#   FATSECRET_CLIENT_SECRET=...
#
# Почему не в manifests/real/base/secret.yaml: репозиторий публичный,
# а kubectl apply затирает внесённые вручную ключи значениями из манифеста.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env && -z "${FATSECRET_CLIENT_ID:-}" ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

: "${FATSECRET_CLIENT_ID:?FATSECRET_CLIENT_ID не задан (переменная окружения или .env)}"
: "${FATSECRET_CLIENT_SECRET:?FATSECRET_CLIENT_SECRET не задан (переменная окружения или .env)}"

for namespace in food-diary-prod food-diary-test; do
  kubectl -n "$namespace" patch secret food-diary-secret -p "$(cat <<EOF
{"stringData":{"FATSECRET_CLIENT_ID":"$FATSECRET_CLIENT_ID","FATSECRET_CLIENT_SECRET":"$FATSECRET_CLIENT_SECRET"}}
EOF
  )"
  kubectl -n "$namespace" rollout restart deploy/food-diary >/dev/null
  echo "✔ $namespace: секрет обновлён, деплой перезапущен"
done
