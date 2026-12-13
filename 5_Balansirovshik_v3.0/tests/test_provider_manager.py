import unittest
from unittest.mock import patch

from analyzer.metrics import PingResult
from providers.manager import ProviderManager

WAN = {'name': 'ISP1', 'interface': 'eth0', 'table': 101, 'gateway': 'auto'}
SCORING = {
    'ping_targets': ['1.1.1.1', '8.8.8.8'],
    'ping_weight': 25, 'jitter_weight': 20, 'loss_weight': 30,
    'download_weight': 15, 'upload_weight': 10,
    'max_ping_ms': 100, 'max_jitter_ms': 50,
    'max_download_mbps': 1000, 'max_upload_mbps': 1000,
}

class ProviderManagerTests(unittest.TestCase):
    def setUp(self):
        self.manager = ProviderManager([WAN], SCORING)

    @patch.object(ProviderManager, '_interface_problem', return_value=(None, None))
    @patch('providers.manager.ping_host')
    def test_zero_packet_loss_is_preserved(self, ping, _interface):
        ping.side_effect = [
            PingResult(10.0, 1.0, 0.0, True, None),
            PingResult(12.0, 2.0, 0.0, True, None),
        ]
        state = self.manager.test_one(WAN)
        self.assertTrue(state.online)
        self.assertEqual(state.status, 'ONLINE')
        self.assertEqual(state.metrics['loss_percent'], 0.0)
        self.assertGreater(state.scores['score'], 0)

    @patch.object(ProviderManager, '_interface_problem', return_value=(None, None))
    @patch('providers.manager.ping_host')
    def test_partial_packet_loss_is_measured_not_error(self, ping, _interface):
        ping.side_effect = [
            PingResult(10.0, 1.0, 0.0, True, None),
            PingResult(12.0, 2.0, 10.0, True, None),
        ]
        state = self.manager.test_one(WAN)
        self.assertTrue(state.online)
        self.assertEqual(state.metrics['loss_percent'], 5.0)

    @patch.object(ProviderManager, '_interface_problem', return_value=(None, None))
    @patch('providers.manager.ping_host')
    def test_failed_target_forces_zero_score_and_error(self, ping, _interface):
        ping.side_effect = [
            PingResult(10.0, 1.0, 0.0, True, None),
            PingResult(None, None, 100.0, False, 'Нет ответов'),
        ]
        state = self.manager.test_one(WAN)
        self.assertFalse(state.online)
        self.assertEqual(state.status, 'ERROR')
        self.assertEqual(state.scores['score'], 0.0)
        self.assertIn('Нет ответов', state.error)
        self.assertIsNone(state.metrics['ping_ms'])

    @patch.object(ProviderManager, '_interface_problem', return_value=('OFFLINE', 'Нет кабеля'))
    @patch('providers.manager.ping_host')
    def test_disconnected_interface_is_offline_zero(self, ping, _interface):
        state = self.manager.test_one(WAN)
        ping.assert_not_called()
        self.assertFalse(state.online)
        self.assertEqual(state.status, 'OFFLINE')
        self.assertEqual(state.scores['score'], 0.0)
        self.assertEqual(state.error, 'Нет кабеля')

if __name__ == '__main__':
    unittest.main()
