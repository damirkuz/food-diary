# Запись пяти стратегий Food Diary

`release start` запускает стратегию из [release.yaml](release.yaml). `release promote` продолжает уже запущенный релиз. В этом видео он нужен для Blue/Green и Canary. `release rollback` возвращает `1.0.9` перед следующим показом.

## Подготовка

Из корня проекта включи запись команд. Перед каждым показом меняй только `strategy` в `release.yaml`. Образ — `food-diary-release:1.1.0`.

```bash
mkdir -p sre/release-video
script -aq sre/release-video/operator.log
```

В открывшейся оболочке один раз введи:

```bash
release() { build/release-venv/bin/python -B tools/release/release.py --context minikube "$@"; }
URL=http://food-diary.test:8080
kubectl --context minikube -n food-diary-test get deploy,sts
curl -fsS -w '\n' "$URL/version"
```

В кадре должны быть `food-diary 2/2`, PostgreSQL, Redis и ответ `1.0.9`. Для графика Canary можно открыть [дашборд в существующей Grafana](README.md#показ-трафика-и-grafana).

## 1. Rolling — `strategy: rolling`

Во втором терминале из корня проекта запусти запросы:

```bash
while true; do
  curl -sS -w ' HTTP %{http_code}\n' http://food-diary.test:8080/version
  sleep 0.2
done | tee -a sre/release-video/traffic.log
```

В первом терминале выполни `release start`. Покажи, как в потоке появляются ответы обеих версий, а затем остаётся `1.1.0`. Выполни `release rollback`.

## 2. Blue/Green — `strategy: blue-green`

Выполни `release start` и покажи два Deployment по `2/2`. Сделай запрос после каждой команды. Должно получиться `1.0.9 → 1.1.0 → 1.0.9`.

```bash
kubectl --context minikube -n food-diary-test get deploy
curl -fsS -w '\n' "$URL/version"
release promote
curl -fsS -w '\n' "$URL/version"
release rollback
curl -fsS -w '\n' "$URL/version"
```

## 3. Canary — `strategy: canary`

Покажи веса командой `release plan`. Выполни `release start` для 10%, затем `release promote` для 50% и ещё раз для 100%. **После каждого шага** запусти этот замер и покажи счётчики в кадре:

```bash
for i in {1..240}; do curl -fsS -w '\n' "$URL/version" || break; done |
  jq -r '.version' | sort | uniq -c
```

На последнем этапе должно быть `240 1.1.0`. Выполни `release rollback`.

## 4. A/B — `strategy: ab`

```bash
release start
curl -fsS -w '\n' "$URL/version"
curl -fsS -w '\n' -H 'X-Audience: beta' "$URL/version"
release rollback
```

Обычный запрос получает `1.0.9`, группа `beta` получает `1.1.0`.

## 5. Shadow — `strategy: shadow`

```bash
release start
release check-shadow
release rollback
```

`check-shadow` отправляет один `GET /version` через Envoy. Покажи ответ `1.0.9` и две строки с одним ID запроса в логах обеих версий.

В конце останови фоновые запросы через `Ctrl+C` и введи `exit` в основном терминале. К видео приложи `sre/release-video/`.
