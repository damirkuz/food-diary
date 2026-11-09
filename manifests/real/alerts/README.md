# Алерты food-diary

VictoriaMetrics собирает метрики Actuator и пробера. `vmalert-metrics` вычисляет
правила каждые 15 секунд и отправляет срабатывания в существующий
`alertmanager-logs` в namespace `logging`. Alertmanager отправляет в Telegram алерты.

| Правило | Условие | Выдержка |
|---|---|---|
| `FoodDiaryScenarioUnavailable` | Проверка неуспешна, последнее завершение старше 60 секунд либо метрики отсутствуют минуту | 1 минута |
| `FoodDiaryHigh5xx` | Более 5% HTTP 5xx за 5 минут при минимум 20 учтённых API-запросах | 2 минуты |
| `FoodDiaryJvmHeapHigh` | Heap отдельной JVM занят более чем на 85% | 5 минут |
| `FoodDiaryExternalLookupErrors` | Минимум 3 `external_error` и более 20% ошибок среди поисков без кеша за 5 минут | 1 минута |

## Установка

Команды из корня проекта. Сначала создать бота и запустить диалог с ним.
Файл токена должен содержать только токен; токен и ID получателя не хранятся
в Git, values Helm или ConfigMap.

```bash
TELEGRAM_CHAT_ID=YOUR_CHAT_ID
kubectl --context minikube -n logging create secret generic food-diary-telegram \
  --from-file=bot-token=/path/to/tg_token.txt \
  --from-literal=chat-id="$TELEGRAM_CHAT_ID" \
  --dry-run=client -o yaml | \
  kubectl --context minikube -n logging apply --server-side \
    --field-manager=food-diary-alerts -f -

helm --kube-context minikube upgrade --install vmalert-logs vm/victoria-metrics-alert \
  --version 0.51.0 -n logging \
  -f manifests/real/logs/vmalert-values.yaml --wait

helm --kube-context minikube upgrade --install vmalert-metrics vm/victoria-metrics-alert \
  --version 0.51.0 -n metrics \
  -f manifests/real/alerts/vmalert-values.yaml --wait
```

Уведомления: группировка по имени алерта, сервису
и окружению, начальное ожидание 10 секунд, повторы раз в 4 часа,
сообщения о восстановлении включены. Публичный webhook не нужен.

## Проверка

```bash
kubectl --context minikube -n metrics port-forward svc/vmalert-metrics 8881:8880
kubectl --context minikube -n logging port-forward svc/alertmanager-logs 9093:9093
```

Правила: http://localhost:8881/vmalert/;
уведомления: http://localhost:9093/.
`nomatch` у HTTP-правила возможен, пока нет соответствующих пользовательских
запросов/статусов. Это не срабатывание алерта; отсутствие трафика не является
доказательством исправности, поэтому доступность отдельно контролирует пробер.