"""Run one Food Diary release at a time, with explicit promotion and rollback."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import re
from string import Template
import subprocess
import sys
import time
from urllib.parse import urlencode
from uuid import uuid4

import yaml


NAMESPACE = 'food-diary-test'
APP = 'food-diary'
ROUTE = 'food-diary-route'
STATE = 'food-diary-release'
LOCK = 'food-diary-release-lock'
SLOTS = {f'{APP}-service': APP, f'{APP}-candidate-service': f'{APP}-candidate'}
STRATEGIES = ('rolling', 'blue-green', 'canary', 'ab', 'shadow')
MANIFESTS = Path(__file__).resolve().parents[2] / 'manifests/real/release'


def version(image):
    match = re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9./:_-]*:([a-zA-Z0-9](?:[a-zA-Z0-9._-]{0,61}[a-zA-Z0-9])?)', image)
    if not match or match[1] == 'latest':
        raise ValueError('Use an image with an explicit release tag, for example food-diary-release:1.1.0')
    return match[1]


def load_release(path):
    spec = yaml.safe_load(path.read_text(encoding='utf-8'))
    if not isinstance(spec, dict) or not isinstance(spec.get('image'), str) or spec.get('strategy') not in STRATEGIES:
        raise ValueError('release.yaml requires image and a valid strategy')
    strategy = spec['strategy']
    optional = {'canary': {'steps'}, 'ab': {'audience'}, 'shadow': {'shadowPath'}}.get(strategy, set())
    unknown = set(spec) - {'image', 'strategy'} - optional
    if unknown:
        raise ValueError(f'Unsupported fields for {strategy}: {sorted(map(str, unknown))}')
    version(spec['image'])
    if strategy == 'canary':
        steps = spec.setdefault('steps', [10, 50, 100])
        if (not isinstance(steps, list) or len(steps) < 2 or steps[-1] != 100
                or any(type(step) is not int or not 0 < step <= 100 for step in steps)
                or steps != sorted(set(steps))):
            raise ValueError('Canary steps must strictly increase from below 100 to 100')
    if strategy == 'ab':
        audience = spec.setdefault('audience', 'beta')
        if not isinstance(audience, str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', audience):
            raise ValueError('audience must be a short header value')
    if strategy == 'shadow':
        path = spec.setdefault('shadowPath', '/version')
        if path not in ('/', '/version'):
            raise ValueError('shadowPath must be one of the monitored read-only paths: / or /version')
    return spec


def rules(mode, state, weight=0):
    spec = state['release']
    text = Template((MANIFESTS / 'routes.yaml').read_text(encoding='utf-8')).substitute(
        stable=state['stable'], candidate=state['candidate'],
        stable_weight=100 - weight, candidate_weight=weight,
        audience=json.dumps(spec.get('audience', 'beta')),
        shadow_path=json.dumps(spec.get('shadowPath', '/version')),
    )
    return yaml.safe_load(text)[mode]


def rollout_plan(state):
    mode = state['release']['strategy']
    result = {'strategy': mode, 'stableImage': state['previousImage'],
              'deployment': SLOTS[state['stable' if mode == 'rolling' else 'candidate']],
              'image': state['release']['image']}
    if mode == 'canary':
        result['routeSteps'] = [rules(mode, state, step) if step < 100 else rules('candidate', state)
                                for step in state['release']['steps']]
    elif mode in ('ab', 'shadow'):
        result['routeSteps'] = [rules(mode, state), rules('candidate', state)]
    elif mode == 'blue-green':
        result['routeSteps'] = [rules('candidate', state)]
    return result


class Cluster:
    def __init__(self, context, kubeconfig):
        self.command = ['kubectl', '--context', context, '--namespace', NAMESPACE]
        if kubeconfig:
            self.command += ['--kubeconfig', str(kubeconfig)]

    def kube(self, *args, payload=None, timeout=20):
        result = subprocess.run([*self.command, *args], text=True, capture_output=True,
                                input=json.dumps(payload) if payload is not None else None, timeout=timeout)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip())
        return result.stdout

    def get(self, kind, name, *, optional=False):
        args = ['get', kind, name, '-o', 'json']
        if optional:
            args.append('--ignore-not-found')
        raw = self.kube(*args)
        return json.loads(raw) if raw.strip() else None

    def source(self, service):
        workload = self.get('deployment', SLOTS[service])
        spec = workload['spec']
        container = next(c for c in spec['template']['spec']['containers'] if c['name'] == APP)
        return workload, container['image']

    def load(self):
        document = self.get('configmap', STATE, optional=True)
        return json.loads(document['data']['state.json']) if document else None

    def save(self, state, message):
        timestamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
        state['events'] = [*state.get('events', []), {'time': timestamp, 'message': message}][-50:]
        self.kube('apply', '-f', '-', payload=config_map(STATE, {'state.json': json.dumps(state)}))
        print(f'{timestamp} {message}', flush=True)

    @contextmanager
    def exclusive(self):
        started = datetime.now(timezone.utc).isoformat(timespec='seconds')
        document = json.loads(self.kube('create', '-f', '-', '-o', 'json',
                                        payload=config_map(LOCK, {'startedAt': started, 'owner': uuid4().hex})))
        try:
            yield
        finally:
            url = f'/api/v1/namespaces/{NAMESPACE}/configmaps/{LOCK}'
            self.kube('delete', '--raw', url, '-f', '-', payload={
                'apiVersion': 'v1', 'kind': 'DeleteOptions', 'preconditions': {'uid': document['metadata']['uid']},
            })

    def route(self, ruleset):
        patch = json.dumps({'spec': {'rules': ruleset}})
        route = json.loads(self.kube('patch', 'httproute', ROUTE, '--type=merge', '-p', patch, '-o', 'json'))
        generation = route['metadata']['generation']
        parents = {parent['name'] for parent in route['spec']['parentRefs']}
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            status = self.get('httproute', ROUTE).get('status', {})
            accepted = set()
            for parent in status.get('parents', []):
                ready = {condition['type'] for condition in parent['conditions']
                         if condition['status'] == 'True' and condition.get('observedGeneration') == generation}
                if {'Accepted', 'ResolvedRefs'} <= ready:
                    accepted.add(parent['parentRef']['name'])
            if parents <= accepted:
                return
            time.sleep(0.3)
        raise RuntimeError(f'HTTPRoute generation {generation} was not accepted with resolved backends')

    def prepare_slot(self, state, service):
        deployment = SLOTS[service]
        instance = self.get('deployment', deployment, optional=True)
        if instance is None:
            source, _ = self.source(state['stable'])
            spec = source['spec']
            spec['selector'] = {'matchLabels': {'app': deployment}}
            spec['template']['metadata']['labels']['app'] = deployment
            image = state['release']['image']
            container = next(c for c in spec['template']['spec']['containers'] if c['name'] == APP)
            container['image'] = image
            spec['template']['metadata']['labels']['app.kubernetes.io/version'] = version(image)
            self.kube('create', '-f', '-', payload={'apiVersion': 'apps/v1', 'kind': 'Deployment',
                                                   'metadata': {'name': deployment}, 'spec': spec})

        existing = self.get('service', service, optional=True)
        if existing is None:
            self.kube('create', '-f', '-', payload={'apiVersion': 'v1', 'kind': 'Service',
                                                   'metadata': {'name': service}, 'spec': {
                                                       'selector': {'app': deployment},
                                                       'ports': [{'port': 80, 'targetPort': 8080}]}})
        elif existing['spec'].get('selector') != {'app': deployment}:
            raise RuntimeError(f'{service} has an unexpected selector')
        self.set_image(service, state['release']['image'])

    def set_image(self, service, image):
        workload, _ = self.source(service)
        if workload['spec']['replicas'] < 2:
            raise RuntimeError(f'{SLOTS[service]} must have at least two replicas')
        patch = {'spec': {'template': {'metadata': {'labels': {'app.kubernetes.io/version': version(image)}},
                                       'spec': {'containers': [{'name': APP, 'image': image}]}}}}
        self.kube('patch', 'deployment', SLOTS[service], '--type=strategic', '-p', json.dumps(patch))
        self.kube('rollout', 'status', f'deployment/{SLOTS[service]}', '--timeout=240s', timeout=250)
        self.check_ready(service, version(image))

    def check_ready(self, service, expected):
        workload, image = self.source(service)
        desired = workload['spec']['replicas']
        status = workload.get('status', {})
        if (desired < 2 or status.get('availableReplicas', 0) != desired
                or status.get('replicas', 0) != desired
                or status.get('updatedReplicas', 0) != desired
                or status.get('observedGeneration') != workload['metadata']['generation']
                or version(image) != expected):
            raise RuntimeError(f'{SLOTS[service]} does not have all replicas available on build {expected}')
        self.check_version(service, expected)

    def check_version(self, service, expected):
        url = f'/api/v1/namespaces/{NAMESPACE}/services/http:{service}:80/proxy/version'
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                response = json.loads(self.kube('get', '--raw', url, timeout=7))
                if response['version'] == expected:
                    return
            except (RuntimeError, subprocess.TimeoutExpired, ValueError, KeyError):
                pass
            time.sleep(0.4)
        raise RuntimeError(f'{service} did not answer /version with build {expected}')

    def observed_traffic(self):
        endpoint = ('/api/v1/namespaces/metrics/services/'
                    'http:vmsingle-victoria-metrics-single-server:8428/proxy/api/v1/query')

        def counts(extra):
            query = ('sum by (version) (increase(http_server_requests_seconds_count{'
                     f'namespace="{NAMESPACE}",job="kubernetes-pods",version!="",uri=~"/|/version"{extra}'
                     '}[90s]))')
            response = json.loads(self.kube('get', '--raw', endpoint + '?' + urlencode({'query': query}), timeout=6))
            return {item['metric']['version']: float(item['value'][1]) for item in response['data']['result']}

        try:
            requests = counts('')
            total = sum(requests.values())
            if total <= 0:
                return 'Insufficient samples in the last 90s. Send traffic through Envoy.'
            errors = counts(',status=~"5.."')
        except (RuntimeError, subprocess.TimeoutExpired, ValueError, KeyError):
            return 'VictoriaMetrics is unavailable.'
        return {release: {'requests': round(count, 1), 'sharePercent': round(count / total * 100, 1),
                          'http5xx': round(errors.get(release, 0), 1)}
                for release, count in sorted(requests.items()) if count > 0}


def config_map(name, data):
    return {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': name}, 'data': data}


def preview(cluster, spec):
    previous = cluster.load()
    if previous and previous['phase'] not in ('completed', 'rolled-back'):
        raise RuntimeError(f"A release is already active ({previous['phase']}); promote or roll it back")
    existing = cluster.get('httproute', ROUTE)['spec']['rules']
    if len(existing) != 1 or set(existing[0]) - {'matches', 'backendRefs'}:
        raise RuntimeError('Expected one active stable backend with no route filters or rule extensions')
    match = [{'path': {'type': 'PathPrefix', 'value': '/'}}]
    if existing[0].get('matches', match) != match:
        raise RuntimeError('Expected the baseline route to match all paths')
    active = existing[0].get('backendRefs', [])
    if len(active) != 1 or active[0]['name'] not in SLOTS or active[0].get('weight', 1) <= 0:
        raise RuntimeError('The live HTTPRoute must point to one of the two application Services')
    stable = active[0]['name']
    workload, current_image = cluster.source(stable)
    if current_image == spec['image']:
        raise ValueError('This image is already active')
    if workload['spec']['replicas'] < 2:
        raise RuntimeError('Scale the active Deployment to at least two replicas before a release')
    if spec['strategy'] == 'rolling' and workload['spec'].get('strategy', {}).get('type') != 'RollingUpdate':
        raise RuntimeError('The active Deployment must use RollingUpdate')
    candidate = next(name for name in SLOTS if name != stable)
    return {'release': spec, 'phase': 'preparing', 'stable': stable, 'candidate': candidate,
            'previousImage': current_image, 'previousRules': existing,
            'events': previous['events'] if previous else []}


def start(cluster, spec):
    state = preview(cluster, spec)
    cluster.check_ready(state['stable'], version(state['previousImage']))
    mode = spec['strategy']
    cluster.save(state, f"Started {mode} for {spec['image']} from {state['previousImage']}")
    if mode == 'rolling':
        cluster.set_image(state['stable'], spec['image'])
        state['phase'] = 'completed'
        cluster.save(state, 'RollingUpdate completed')
        return

    cluster.prepare_slot(state, state['candidate'])
    if mode == 'canary':
        state['step'] = 0
        weight = spec['steps'][0]
        cluster.route(rules(mode, state, weight))
        message = f'{weight}% candidate (awaiting promote or rollback)'
    elif mode in ('ab', 'shadow'):
        cluster.route(rules(mode, state))
        message = f'{mode} configured (awaiting promote or rollback)'
    else:
        message = 'Both versions ready (awaiting promote or rollback)'
    state['phase'] = 'paused'
    cluster.save(state, message)


def promote(cluster):
    state = cluster.load()
    if not state or state['phase'] != 'paused':
        raise RuntimeError('No release awaiting promotion')
    spec = state['release']
    cluster.check_ready(state['candidate'], version(spec['image']))
    weight = 100
    if spec['strategy'] == 'canary':
        state['step'] += 1
        weight = spec['steps'][state['step']]
    if weight < 100:
        cluster.route(rules('canary', state, weight))
        cluster.save(state, f'{weight}% candidate (awaiting promote or rollback)')
    else:
        cluster.route(rules('candidate', state))
        state['phase'] = 'completed'
        cluster.save(state, f"Promoted {spec['image']} to 100%")


def rollback(cluster):
    state = cluster.load()
    if not state or state['phase'] == 'rolled-back':
        raise RuntimeError('No release to roll back')
    stable = state['stable']
    cluster.set_image(stable, state['previousImage'])
    cluster.route(state['previousRules'])
    state['phase'] = 'rolled-back'
    cluster.save(state, f"Rolled back to {state['previousImage']}")


def check_shadow(cluster):
    state = cluster.load()
    if not state or state['phase'] != 'paused' or state['release']['strategy'] != 'shadow':
        raise RuntimeError('Сначала запусти Shadow командой release start')
    if state['release'].get('shadowPath', '/version') != '/version':
        raise RuntimeError('Для check-shadow выбери shadowPath: /version')

    stable = version(state['previousImage'])
    candidate = version(state['release']['image'])
    marker = uuid4().hex
    host, = cluster.get('httproute', ROUTE)['spec']['hostnames']
    connection = http.client.HTTPConnection(host, 8080, timeout=5)
    try:
        connection.request('GET', '/version', headers={'X-Demo-Id': marker})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f'Клиент получил HTTP {response.status} через {host}:8080')
        body = json.loads(response.read())
    except (OSError, http.client.HTTPException) as error:
        raise RuntimeError(f'Ошибка запроса к http://{host}:8080/version — {error}') from error
    finally:
        connection.close()

    print(f'Клиент  HTTP 200 · {body["version"]} · {body["pod"]}', flush=True)
    if body['version'] != stable:
        raise RuntimeError(f'Ожидался ответ основной версии {stable}')

    pending = {SLOTS[state['stable']]: stable, SLOTS[state['candidate']]: candidate}
    deadline = time.monotonic() + 15
    while pending and time.monotonic() < deadline:
        for deployment, expected in list(pending.items()):
            logs = cluster.kube('logs', '-l', f'app={deployment}', '-c', APP, '--since=1m', '--tail=-1', timeout=5)
            for line in logs.splitlines():
                if marker not in line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (event.get('event') == 'demo_version_request' and event.get('demo_id') == marker
                        and event.get('version') == expected):
                    print(f'Лог     {expected} · {event["pod"]} · ID {marker}', flush=True)
                    del pending[deployment]
                    break
        if pending:
            time.sleep(0.3)
    if pending:
        raise RuntimeError(f'Запрос {marker} не появился в логах версии {", ".join(pending.values())}')


def status(cluster):
    state = cluster.load()
    observed = {'release': state, 'httpRoute': cluster.get('httproute', ROUTE)['spec']['rules'], 'deployments': {}}
    for deployment in SLOTS.values():
        document = cluster.get('deployment', deployment, optional=True)
        if document:
            details = document['status']
            container = next(c for c in document['spec']['template']['spec']['containers'] if c['name'] == APP)
            observed['deployments'][deployment] = {
                'image': container['image'], 'desired': document['spec']['replicas'],
                'updated': details.get('updatedReplicas', 0), 'ready': details.get('readyReplicas', 0),
                'available': details.get('availableReplicas', 0),
            }
    observed['appTrafficLast90s'] = cluster.observed_traffic()
    print(yaml.safe_dump(observed, sort_keys=False, allow_unicode=True).rstrip())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', required=True, help='Kubernetes context (the target namespace is food-diary-test)')
    parser.add_argument('--kubeconfig', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('plan', 'start'):
        commands.add_parser(command).add_argument('file', type=Path, nargs='?', default=MANIFESTS / 'release.yaml')
    for command in ('status', 'promote', 'rollback', 'check-shadow'):
        commands.add_parser(command)
    args = parser.parse_args(argv)
    cluster = Cluster(args.context, args.kubeconfig)
    if args.command == 'plan':
        print(yaml.safe_dump(rollout_plan(preview(cluster, load_release(args.file))), sort_keys=False).rstrip())
    elif args.command == 'status':
        status(cluster)
    elif args.command == 'check-shadow':
        check_shadow(cluster)
    else:
        with cluster.exclusive():
            if args.command == 'start':
                start(cluster, load_release(args.file))
            elif args.command == 'promote':
                promote(cluster)
            else:
                rollback(cluster)


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired, yaml.YAMLError) as error:
        sys.exit(str(error))
