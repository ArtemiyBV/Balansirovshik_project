import unittest
from unittest.mock import patch

from network.traffic import ClientTrafficMonitor

SAMPLE = (
    "ipv4 2 tcp 6 431999 ESTABLISHED "
    "src=192.168.100.101 dst=1.1.1.1 sport=50000 dport=443 "
    "packets=10 bytes=1000 src=1.1.1.1 dst=192.168.100.101 "
    "sport=443 dport=50000 packets=8 bytes=800 [ASSURED]"
)

class TrafficMonitorTests(unittest.TestCase):
    def test_requires_byte_accounting(self):
        monitor = ClientTrafficMonitor()
        response = (
            "ipv4 2 tcp 6 100 ESTABLISHED "
            "src=192.0.2.2 dst=1.1.1.1"
        )
        with patch.object(monitor, "_accounting_enabled", return_value=False):
          with patch.object(
            monitor,
            "_read_conntrack",
            return_value=response,
          ):
              self.assertEqual(monitor.sample(), {})

        self.assertFalse(monitor.status()["available"])

    def test_first_sample_not_ready(self):
        monitor = ClientTrafficMonitor()
        with patch.object(
            monitor,
            "_read_conntrack",
            return_value=SAMPLE,
        ):
            monitor.sample()

        self.assertTrue(monitor.status()["available"])
        self.assertFalse(monitor.status()["ready"])

    def test_allowed_ips_excludes_server_and_external_addresses(self):
        monitor = ClientTrafficMonitor()
        with patch.object(monitor, "_read_conntrack", return_value=SAMPLE):
            monitor.sample({"192.168.100.101"})
        with patch.object(monitor, "_read_conntrack", return_value=SAMPLE):
            rates = monitor.sample({"192.168.100.101"})
        self.assertEqual(set(rates), {"192.168.100.101"})

    def test_upload_and_download_are_reported_separately(self):
        monitor = ClientTrafficMonitor()
        first = SAMPLE
        second = SAMPLE.replace("bytes=1000", "bytes=1100").replace("bytes=800", "bytes=900")
        with patch.object(monitor, "_read_conntrack", side_effect=[first, second]):
            with patch("network.traffic.time.monotonic", side_effect=[100.0, 102.0]):
                monitor.sample({"192.168.100.101"})
                monitor.sample({"192.168.100.101"})
        status = monitor.status()
        self.assertAlmostEqual(status["upload_mbps"]["192.168.100.101"], 0.0004)
        self.assertAlmostEqual(status["download_mbps"]["192.168.100.101"], 0.0004)
        self.assertAlmostEqual(status["rates_mbps"]["192.168.100.101"], 0.0008)

    def test_known_client_without_conntrack_entries_gets_zero_rate(self):
        monitor = ClientTrafficMonitor()
        with patch.object(monitor, "_read_conntrack", side_effect=[SAMPLE, SAMPLE]):
            with patch("network.traffic.time.monotonic", side_effect=[100.0, 102.0]):
                monitor.sample({"192.168.100.101", "192.168.100.102"})
                rates = monitor.sample({"192.168.100.101", "192.168.100.102"})
        self.assertEqual(rates["192.168.100.102"], 0.0)
        self.assertEqual(monitor.status()["upload_mbps"]["192.168.100.102"], 0.0)

    def test_empty_conntrack_table_is_zero_when_accounting_is_enabled(self):
        monitor = ClientTrafficMonitor()
        with patch.object(monitor, "_read_conntrack", side_effect=[SAMPLE, ""]):
            with patch.object(monitor, "_accounting_enabled", return_value=True):
                with patch("network.traffic.time.monotonic", side_effect=[100.0, 102.0]):
                    monitor.sample({"192.168.100.101"})
                    rates = monitor.sample({"192.168.100.101"})
        self.assertEqual(rates["192.168.100.101"], 0.0)
        self.assertTrue(monitor.status()["available"])

    def test_missing_conntrack_returns_friendly_diagnostic(self):
        monitor = ClientTrafficMonitor("/missing/nf_conntrack")
        with patch.object(
            monitor.conntrack_path.__class__,
            "read_text",
            side_effect=FileNotFoundError("not found"),
        ):
            with patch(
                "network.traffic.shutil.which",
                return_value=None,
            ):
                self.assertEqual(monitor.sample(), {})

        status = monitor.status()
        self.assertFalse(status["available"])
        self.assertIn("Установите пакет conntrack", status["error"])

if __name__ == "__main__":
    unittest.main()
