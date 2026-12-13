import unittest
from unittest.mock import patch

import backend.main as main

class ClientVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.old_cache = list(main.state.get("clients_cache", []))
        self.old_seen = dict(main.state.get("client_last_reachable", {}))
        self.old_updated = main.state.get("clients_cache_updated_at", 0.0)
        main.state["clients_cache"] = []
        main.state["client_last_reachable"] = {}
        main.state["clients_cache_updated_at"] = 0.0

    def tearDown(self):
        main.state["clients_cache"] = self.old_cache
        main.state["client_last_reachable"] = self.old_seen
        main.state["clients_cache_updated_at"] = self.old_updated

    def test_client_remains_visible_during_twenty_second_grace(self):
        config = {"lan": {"address": "192.168.0.1/24"}}
        client = {"ip": "192.168.0.101", "state": "REACHABLE", "mac": "aa:bb:cc:dd:ee:ff"}
        with patch("backend.main.time.monotonic", side_effect=[100.0, 110.0]):
            self.assertEqual(len(main.refresh_visible_clients([client], config)), 1)
            self.assertEqual(len(main.refresh_visible_clients([], config)), 1)

    def test_client_is_hidden_after_twenty_seconds_without_reachable(self):
        config = {"lan": {"address": "192.168.0.1/24"}}
        client = {"ip": "192.168.0.101", "state": "REACHABLE", "mac": "aa:bb:cc:dd:ee:ff"}
        with patch("backend.main.time.monotonic", side_effect=[100.0, 120.1]):
            main.refresh_visible_clients([client], config)
            self.assertEqual(main.refresh_visible_clients([], config), [])

    def test_stale_state_never_adds_unknown_client(self):
        config = {"lan": {"address": "192.168.0.1/24"}}
        client = {"ip": "192.168.0.102", "state": "STALE", "mac": "aa:bb:cc:dd:ee:11"}
        with patch("backend.main.time.monotonic", return_value=100.0):
            self.assertEqual(main.refresh_visible_clients([client], config), [])

if __name__ == "__main__":
    unittest.main()
