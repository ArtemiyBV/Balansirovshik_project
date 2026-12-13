import unittest
from types import SimpleNamespace

from automation.failover import RouteController

class DummyRouter:
    dry_run = True

    def set_client_wan(self, client_ip, provider):
        return {
            "ip": client_ip,
            "provider": provider["name"],
        }

class TrafficGuardTests(unittest.TestCase):
    def setUp(self):
        self.states = [
            SimpleNamespace(
                name="ISP1",
                online=True,
                scores={"score": 80},
            ),
            SimpleNamespace(
                name="ISP2",
                online=True,
                scores={"score": 95},
            ),
        ]
        self.settings = {
            "minimum_score": 0,
            "traffic_guard_enabled": True,
            "traffic_switch_block_mbps": 20,
            "switch_margin": 1,
            "bad_cycles_before_switch": 1,
            "switching_mode": "both",
            "switch_cooldown_seconds": 0,
        }
        providers = [
            {"name": "ISP1", "capacity_mbps": 100},
            {"name": "ISP2", "capacity_mbps": 100},
        ]
        self.controller = RouteController(
            DummyRouter(),
            providers,
            self.settings,
        )
        self.controller.client_wan["192.0.2.2"] = "ISP1"

    def test_active_client_is_not_moved(self):
        target, reason = self.controller.decide(
            "192.0.2.2",
            self.states,
            traffic_mbps=25,
            traffic_available=True,
        )

        self.assertEqual(target.name, "ISP1")
        self.assertIn("активен", reason)

    def test_unknown_traffic_fails_safe(self):
        target, _reason = self.controller.decide(
            "192.0.2.2",
            self.states,
            traffic_mbps=None,
            traffic_available=False,
        )
        self.assertEqual(target.name, "ISP1")

    def test_offline_provider_can_failover_even_if_client_active(self):
        self.states[0].online = False
        target, _reason = self.controller.decide(
            "192.0.2.2",
            self.states,
            traffic_mbps=50,
            traffic_available=True,
        )
        self.assertEqual(target.name, "ISP2")

    def test_idle_client_rebalanced_when_load_gap_is_large(self):
        self.settings["idle_cycles_before_rebalance"] = 1
        self.settings["rebalance_min_difference_percent"] = 10
        target, _reason = self.controller.decide(
            "192.0.2.2",
            self.states,
            traffic_mbps=0,
            traffic_available=True,
            wan_loads={"ISP1": 80, "ISP2": 5},
        )
        self.assertEqual(target.name, "ISP2")

if __name__ == "__main__":
    unittest.main()
