# Проверка canary в food-diary-test

Манифесты фиксируют Deployment, Service, Gateway и HTTPRoute существующего
стенда. Образы приложения и настройки PostgreSQL и Redis берутся из
`food-diary-test`. `gateway.yaml` — справочный снимок существующего шлюза.

Команды запускаются из корня репозитория с kubeconfig профиля `food-diary-demo`.
Если маршрут уже на первом шаге canary, достаточно проверить веса и открыть
порт для замера. Чтобы начать с базового маршрута на `1.0.9`, использовать
штатный CLI с конфигурацией canary.

```bash
release() {
  build/release-venv/bin/python -B tools/release/release.py --context food-diary-demo "$@"
}
release plan
release start
```

```bash
kubectl --context food-diary-demo -n food-diary-test get httproute food-diary-route -o yaml
kubectl --context food-diary-demo -n envoy-gateway-system port-forward \
  --address 127.0.0.1 svc/food-diary-door-test 18080:80
```

В другом терминале отправить 200 запросов и посчитать версии.

```bash
set -o pipefail
for i in $(seq 1 200); do
  curl -fsS --max-time 5 -H 'Host: food-diary.test' \
    http://127.0.0.1:18080/version || exit 1
  printf '\n'
done | jq -r '.version' | sort | uniq -c
```
