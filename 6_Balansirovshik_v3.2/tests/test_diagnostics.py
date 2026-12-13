import unittest
from pathlib import Path
from unittest.mock import patch

from system.diagnostics import _ip_conflicts

class DiagnosticsTests(unittest.TestCase):
    def test_ip_conflicts_ignore_expired_leases_and_stale_neighbors(self):
        lease_content = """0 aa:aa:aa:aa:aa:aa 192.168.100.10 host-a *
1 bb:bb:bb:bb:bb:bb 192.168.100.11 host-b *
"""
        original_read_text = Path.read_text

        def read_text(path, *args, **kwargs):
            if str(path) == "/var/lib/misc/dnsmasq.leases":
                return lease_content
            return original_read_text(path, *args, **kwargs)

        neighbors = (
            "192.168.100.10 lladdr cc:cc:cc:cc:cc:cc REACHABLE\n"
            "192.168.100.11 lladdr dd:dd:dd:dd:dd:dd STALE\n"
        )
        with patch.object(Path, "read_text", read_text):
            with patch("system.diagnostics._run", return_value=neighbors):
                conflicts = _ip_conflicts("enp4s0")
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["ip"], "192.168.100.10")
        self.assertEqual(conflicts[0]["macs"], ["aa:aa:aa:aa:aa:aa", "cc:cc:cc:cc:cc:cc"])

if __name__ == "__main__":
    unittest.main()
