# Релизы Food Diary в `food-diary-test`

Стратегию и новый образ выбирают в [release.yaml](release.yaml). Правила Envoy видны в [routes.yaml](routes.yaml). Команда `plan` выводит точный Deployment, образ и будущие правила HTTPRoute. Состояние и последние события лежат в ConfigMap `food-diary-release`. Команды из разных терминалов используют один и тот же текущий шаг.

[Короткий сценарий записи всех пяти стратегий](VIDEO.md).

## Запуск релиза

Из корня репозитория выберите контекст существующего minikube. Все операции CLI выполняются в `food-diary-test`.

```bash
release() { build/release-venv/bin/python -B tools/release/release.py --context minikube "$@"; }

release plan
release start
release status
release promote
release status
release promote
release status
```

Для Canary получится `10% → 50% → 100%`. `promote` проверяет, что у кандидата доступны все реплики и `/version` совпадает с ожидаемой сборкой. Доли запросов и ошибки в `status` рассчитаны по последним 90 секундам. После успешного релиза новая версия остаётся основной.

| `strategy` | Что делает `start` | Что делает `promote` |
|---|---|---|
| `rolling` | Обновляет активный Deployment через RollingUpdate | Rolling завершается после готовности новых реплик |
| `blue-green` | Поднимает кандидата без пользовательского трафика | Переключает весь трафик на готового кандидата |
| `canary` | Применяет первый вес из `steps` | Повышает долю кандидата на один шаг |
| `ab` | Отправляет на кандидата запросы с `X-Audience: beta` | Переключает всех на кандидата |
| `shadow` | Зеркалирует `GET /version` на кандидата | Переключает всех на кандидата |

`release rollback` возвращает предыдущую версию и правила маршрута. После Rolling он дожидается перевыкладки старого образа. После маршрутизируемых стратегий прежние поды готовы к возврату трафика. Во время активного релиза сначала завершите его через `promote` или `rollback`. Команды работают с ненулевым кодом выхода, если проверка готовности или конфигурации провалилась.

Чтобы выбрать другую стратегию, поменяйте `strategy` в `release.yaml`. Можно также передать свой файл через `release plan /path/to/release.yaml` и `release start /path/to/release.yaml`. Поле `steps` настраивает шаги Canary. Для A/B аудиторию можно задать полем `audience`, а для Shadow доступны пути `/version` и `/`.

Для показа Shadow с `shadowPath: /version` после `release start` выполните `release check-shadow`. Проверка отправляет один запрос на штатный адрес test через Envoy и показывает ответ клиента и совпадающие ID запроса в логах обеих версий.

## Показ трафика и Grafana

После запуска профиля `minikube` тестовое приложение доступно по `http://food-diary.test:8080`. Порт `8080` хоста опубликован на NodePort `32444`, а `food-diary.test` указывает на `127.0.0.1`. В отдельном терминале откройте существующую Grafana из namespace `logging`.

```bash
kubectl --context minikube -n logging port-forward svc/grafana 3000:80
```

Откройте [дашборд релиза](http://127.0.0.1:3000/d/food-diary-release) в папке Food Diary. В поле «Источник метрик» используйте существующий источник VictoriaMetrics. Запустите непрерывный трафик во время записи в отдельном терминале.

```bash
while true; do
  curl -fsS http://food-diary.test:8080/version && printf '\n'
  sleep 0.15
done
```

На каждом шаге дайте сборщику несколько циклов опроса, прежде чем сравнивать графики. Доля в Grafana считается по запросам, обработанным приложением. При Shadow туда входят зеркальные копии. Версию фактического ответа клиента видно в терминале.

Для демонстрации отказа на 10% временно уменьшите именно Deployment кандидата до одной реплики. `release promote` откажется повышать долю. Покажите изменение числа подов в Grafana и выполните `release rollback`. Восстановите две реплики кандидата перед следующим релизом.

## Как определяется версия

`-PappVersion` задаёт Gradle-версию. Spring Boot помещает её в `META-INF/build-info.properties` внутри JAR. `/version` и метка `version` HTTP-метрик читают один источник через `BuildProperties`. Kubernetes-метка `app.kubernetes.io/version` задаётся при обновлении Pod template и связывает версию с числом готовых подов. По ней можно смотреть инвентарь, а фактическую маршрутизацию проверяют по ответам через Envoy.

## Подготовка существующего тестового окружения

Для CLI нужны Python 3, kubectl и PyYAML. Используются Envoy Gateway, PostgreSQL и Redis из оверлея `test`, VictoriaMetrics из `metrics` и Grafana из `logging`. Базовый тег указан в [deployment-patch.yaml](../overlays/test/deployment-patch.yaml). Теги должны совпадать с Gradle-версиями сборок.

Для записываемого примера локально собраны `food-diary-release:1.0.9` и `food-diary-release:1.1.0`. В `1.1.0` добавлена сортировка продуктов по калорийности. Следующую сборку можно подготовить командой `docker build --build-arg APP_VERSION=1.2.0 -t food-diary-release:1.2.0 .` и загрузить через `minikube image load --profile minikube food-diary-release:1.2.0`.

```bash
python3 -m venv build/release-venv
build/release-venv/bin/python -m pip install -r tools/release/requirements.txt
minikube image load --profile minikube food-diary-release:1.0.9
minikube image load --profile minikube food-diary-release:1.1.0
kubectl --context minikube apply -k manifests/real/overlays/test
kubectl --context minikube apply -k manifests/real/doors
kubectl --context minikube -n food-diary-test rollout status deploy/food-diary

kubectl --context minikube apply -k manifests/real/logs
helm --kube-context minikube upgrade vmsingle vm/victoria-metrics-single \
  --version 0.49.0 -n metrics --reuse-values \
  -f manifests/real/metrics/vmsingle.yaml --wait
helm --kube-context minikube upgrade grafana grafana-community/grafana \
  --version 14.0.1 -n logging --reuse-values \
  -f manifests/real/logs/grafana-values.yaml --wait
```

Оверлей `test` задаёт исходную сборку. После начального запуска образ и правила маршрута меняет CLI. Данные дашборда хранятся в существующей VictoriaMetrics.

При принудительном завершении процесса блокировка может сохраниться. Посмотрите `kubectl --context minikube -n food-diary-test get configmap food-diary-release-lock -o yaml`. Удаляйте эту блокировку после завершения команды релиза. `release status` покажет зафиксированную фазу, `release rollback` восстановит предыдущий релиз.
