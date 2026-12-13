import subprocess
import unittest
from unittest.mock import patch

from analyzer.metrics import ping_host

class PingHostTests(unittest.TestCase):
    @patch("analyzer.metrics.subprocess.run")
    def test_zero_loss_is_valid_zero(self, run):
        run.return_value = subprocess.CompletedProcess(
            ["ping"],
            0,
            "3 packets transmitted, 3 received, 0% packet loss, time 2002ms\n"
            "rtt min/avg/max/mdev = 1.0/2.0/3.0/0.5 ms\n",
            "",
        )

        result = ping_host("1.1.1.1")
        self.assertTrue(result.ok)
        self.assertEqual(result.loss_percent, 0.0)
        self.assertEqual(result.avg_ms, 2.0)

    @patch("analyzer.metrics.subprocess.run")
    def test_partial_loss_is_valid(self, run):
        run.return_value = subprocess.CompletedProcess(
            ["ping"],
            1,
            "10 packets transmitted, 9 received, 10% packet loss, time 9000ms\n"
            "rtt min/avg/max/mdev = 1.0/2.0/3.0/0.5 ms\n",
            "",
        )

        result = ping_host("8.8.8.8")
        self.assertTrue(result.ok)
        self.assertEqual(result.loss_percent, 10.0)

    @patch("analyzer.metrics.subprocess.run")
    def test_hundred_percent_loss_is_error(self, run):
        run.return_value = subprocess.CompletedProcess(
            ["ping"],
            1,
            "3 packets transmitted, 0 received, 100% packet loss, time 2000ms\n",
            "",
        )

        result = ping_host("8.8.8.8")
        self.assertFalse(result.ok)
        self.assertEqual(result.loss_percent, 100.0)
        self.assertIn("Нет ответов", result.error)

if __name__ == "__main__":
    unittest.main()
