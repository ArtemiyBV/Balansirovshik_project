import unittest
from unittest.mock import patch

from network.clients import _netbios_name, discover_clients

class ClientNameTests(unittest.TestCase):
    @patch("network.clients.shutil.which", return_value="/usr/bin/nmblookup")
    @patch("network.clients.subprocess.run")
    def test_netbios_name_ignores_workgroup(self, run, _which):
        class Result:
            returncode = 0
            stdout = (
                "Looking up status of 192.168.100.10\n"
                "WORKGROUP <00> - <GROUP> B <ACTIVE>\n"
                "DESKTOP-01 <00> - B <ACTIVE>\n"
                "DESKTOP-01 <20> - B <ACTIVE>\n"
            )
            stderr = ""

        run.return_value = Result()
        self.assertEqual(
            _netbios_name("192.168.100.10"),
            "DESKTOP-01",
        )

    @patch("network.clients._hostname")
    @patch("network.clients.subprocess.run")
    def test_fast_discovery_does_not_resolve_hostnames(self, run, hostname):
        class Result:
            returncode = 0
            stdout = "192.168.100.10 dev enp4s0 lladdr aa:bb:cc:dd:ee:ff REACHABLE\n"
            stderr = ""

        run.return_value = Result()
        clients = discover_clients("enp4s0", True)

        self.assertEqual(len(clients), 1)
        self.assertEqual(clients[0]["ip"], "192.168.100.10")
        self.assertEqual(clients[0]["mac"], "aa:bb:cc:dd:ee:ff")
        self.assertEqual(clients[0]["hostname"], "")
        hostname.assert_not_called()

    @patch("network.clients.subprocess.run")
    def test_only_reachable_clients_are_discovered(self, run):
        class Result:
            returncode = 0
            stdout = (
                "192.168.100.10 dev enp4s0 lladdr aa:bb:cc:dd:ee:ff REACHABLE\n"
                "192.168.100.11 dev enp4s0 lladdr aa:bb:cc:dd:ee:11 STALE\n"
            )
            stderr = ""

        run.return_value = Result()
        clients = discover_clients("enp4s0", True)
        self.assertEqual([client["ip"] for client in clients], ["192.168.100.10"])

if __name__ == "__main__":
    unittest.main()
