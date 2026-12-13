import unittest
from unittest.mock import patch

from network.speedtest import run_speedtest

class SpeedTestTests(unittest.TestCase):
    @patch("network.speedtest._curl")
    @patch("network.speedtest.ping_host")
    def test_speedtest_uses_selected_interface(self, ping, curl):
        class Ping:
            ok = True
            avg_ms = 12.5
            error = None

        ping.return_value = Ping()
        curl.side_effect = ["10000000 2.0", "5000000 1.0"]

        result = run_speedtest(
            {"name": "ISP2", "interface": "enp4s1"}
        )

        self.assertEqual(result["interface"], "enp4s1")
        self.assertEqual(result["download_mbps"], 40.0)
        self.assertEqual(result["upload_mbps"], 40.0)
        self.assertEqual(curl.call_args_list[0].args[0][0], "enp4s1")

if __name__ == "__main__":
    unittest.main()
