from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import release


STABLE = 'food-diary-service'
CANDIDATE = 'food-diary-candidate-service'
OLD = 'food-diary-release:1.0.9'
NEW = 'food-diary-release:1.1.0'


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.cluster = Mock()
        self.route = [{'backendRefs': [{'name': STABLE, 'port': 80}]}]
        self.cluster.get.return_value = {'spec': {'rules': self.route}}
        self.cluster.source.return_value = ({'spec': {'replicas': 2, 'strategy': {'type': 'RollingUpdate'}}}, OLD)
        self.cluster.load.return_value = None

    def test_canary_pauses_twice_and_completed_release_can_roll_back(self):
        release.start(self.cluster, {'image': NEW, 'strategy': 'canary', 'steps': [10, 50, 100]})
        state = self.cluster.save.call_args.args[0]
        self.cluster.load.return_value = state
        self.cluster.prepare_slot.assert_called_once_with(state, CANDIDATE)
        for expected in (10, 50):
            self.assertEqual(state['phase'], 'paused')
            stable, candidate = self.cluster.route.call_args.args[0][0]['backendRefs']
            self.assertEqual((stable['weight'], candidate['weight']), (100 - expected, expected))
            release.promote(self.cluster)
        self.assertEqual(state['phase'], 'completed')
        self.assertEqual(self.cluster.route.call_args.args[0], [{'backendRefs': [{'name': CANDIDATE, 'port': 80}]}])
        release.rollback(self.cluster)
        self.assertEqual(state['phase'], 'rolled-back')
        self.cluster.route.assert_called_with(self.route)

    def test_next_release_uses_current_active_slot(self):
        self.cluster.get.return_value = {'spec': {'rules': [{'backendRefs': [{'name': CANDIDATE, 'port': 80}]}]}}
        self.cluster.load.return_value = {'phase': 'completed', 'events': []}
        state = release.preview(self.cluster, {'image': NEW, 'strategy': 'blue-green'})
        self.assertEqual((state['stable'], state['candidate']), (CANDIDATE, STABLE))

    def test_rolling_updates_only_active_deployment(self):
        release.start(self.cluster, {'image': NEW, 'strategy': 'rolling'})
        self.cluster.set_image.assert_called_once_with(STABLE, NEW)
        self.cluster.route.assert_not_called()
        self.assertEqual(self.cluster.save.call_args.args[0]['phase'], 'completed')

    def test_invalid_canary_steps_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / 'release.yaml'
            spec.write_text(f'image: {NEW}\nstrategy: canary\nsteps: [10, 100, 50]\n')
            with self.assertRaisesRegex(ValueError, 'Canary steps'):
                release.load_release(spec)

    def test_existing_active_release_blocks_start(self):
        self.cluster.load.return_value = {'phase': 'paused'}
        with self.assertRaisesRegex(RuntimeError, 'already active'):
            release.preview(self.cluster, {'image': NEW, 'strategy': 'ab'})

    def test_degraded_candidate_stops_promotion(self):
        self.cluster.load.return_value = {'phase': 'paused', 'candidate': CANDIDATE,
                                          'release': {'image': NEW, 'strategy': 'blue-green'}}
        self.cluster.check_ready.side_effect = RuntimeError('candidate is degraded')
        with self.assertRaisesRegex(RuntimeError, 'degraded'):
            release.promote(self.cluster)
        self.cluster.route.assert_not_called()

    def test_rollback_waits_for_restored_image_before_changing_route(self):
        self.cluster.load.return_value = {'phase': 'completed', 'stable': STABLE,
                                          'previousImage': OLD, 'previousRules': self.route}
        self.cluster.set_image.side_effect = RuntimeError('rollout still in progress')
        with self.assertRaisesRegex(RuntimeError, 'still in progress'):
            release.rollback(self.cluster)
        self.cluster.route.assert_not_called()

    def test_status_queries_shared_victoriametrics(self):
        cluster = release.Cluster('minikube', None)

        def response(*counts):
            return json.dumps({'data': {'result': [
                {'metric': {'version': name}, 'value': [0, count]} for name, count in counts
            ]}})

        cluster.kube = Mock(side_effect=[response(('1.0.9', '90'), ('1.1.0', '10')), response(('1.1.0', '1'))])
        self.assertEqual(cluster.observed_traffic()['1.1.0'], {'requests': 10.0, 'sharePercent': 10.0, 'http5xx': 1.0})
        for call in cluster.kube.call_args_list:
            url = urlsplit(call.args[2])
            self.assertIn('/namespaces/metrics/services/http:vmsingle-victoria-metrics-single-server:8428/', url.path)
            query = parse_qs(url.query)['query'][0]
            self.assertIn('namespace="food-diary-test",job="kubernetes-pods"', query)

    def test_check_shadow_reports_same_request_in_both_workloads(self):
        marker = UUID('38b71c96-1480-40af-99c8-1aec05aa29ad')
        self.cluster.load.return_value = {'phase': 'paused', 'stable': STABLE, 'candidate': CANDIDATE,
                                          'previousImage': OLD, 'release': {'image': NEW, 'strategy': 'shadow'}}
        self.cluster.get.return_value = {'spec': {'hostnames': ['food-diary.test']}}

        def event(tag, pod):
            return json.dumps({'event': 'demo_version_request', 'demo_id': marker.hex, 'version': tag, 'pod': pod})

        self.cluster.kube.side_effect = [event('1.0.9', 'stable-pod'), event('1.1.0', 'candidate-pod')]
        with patch('http.client.HTTPConnection') as connection, patch.object(release, 'uuid4', return_value=marker):
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"version":"1.0.9","pod":"stable-pod"}'
            with redirect_stdout(StringIO()) as output:
                release.check_shadow(self.cluster)
            connection.return_value.request.assert_called_once_with('GET', '/version', headers={'X-Demo-Id': marker.hex})
        self.assertIn('HTTP 200', output.getvalue())
        self.assertIn('stable-pod', output.getvalue())
        self.assertIn('candidate-pod', output.getvalue())
        self.assertEqual(output.getvalue().count(marker.hex), 2)

    def test_check_shadow_requires_active_shadow_route(self):
        self.cluster.load.return_value = {'phase': 'rolled-back', 'release': {'strategy': 'shadow'}}
        with self.assertRaisesRegex(RuntimeError, 'Shadow'):
            release.check_shadow(self.cluster)
        self.cluster.kube.assert_not_called()


if __name__ == '__main__':
    unittest.main()
