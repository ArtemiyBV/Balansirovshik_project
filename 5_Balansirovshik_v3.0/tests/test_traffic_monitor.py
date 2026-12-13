import unittest
from unittest.mock import patch
from network.traffic import ClientTrafficMonitor

SAMPLE = 'ipv4 2 tcp 6 431999 ESTABLISHED src=192.168.100.101 dst=1.1.1.1 sport=50000 dport=443 packets=10 bytes=1000 src=1.1.1.1 dst=192.168.100.101 sport=443 dport=50000 packets=8 bytes=800 [ASSURED]'

class TrafficMonitorTests(unittest.TestCase):
    def test_requires_byte_accounting(self):
        monitor = ClientTrafficMonitor()
        with patch.object(monitor, '_read_conntrack', return_value='ipv4 2 tcp 6 100 ESTABLISHED src=192.0.2.2 dst=1.1.1.1'):
            self.assertEqual(monitor.sample(), {})
        self.assertFalse(monitor.status()['available'])

    def test_first_sample_not_ready(self):
        monitor = ClientTrafficMonitor()
        with patch.object(monitor, '_read_conntrack', return_value=SAMPLE):
            monitor.sample()
        self.assertTrue(monitor.status()['available'])
        self.assertFalse(monitor.status()['ready'])

if __name__ == '__main__':
    unittest.main()
