import unittest

from automation.failover import RouteController
from network.routing import LinuxRouter

class ProviderState:
    def __init__(self, name, score, online=True):
        self.name = name
        self.scores = {"score": score}
        self.online = online

class FailoverTests(unittest.TestCase):
    def test_dry_run_never_applies(self):
        router = LinuxRouter(dry_run=True)
        controller = RouteController(
            router,
            [{"name": "ISP1", "table": 101}],
            {
                "minimum_score": 0,
                "switch_margin": 1,
                "bad_cycles_before_switch": 1,
                "switching_mode": "margin",
                "switch_cooldown_seconds": 0,
            },
        )
        controller.client_wan["1.1.1.2"] = "ISP1"
        states = [
            ProviderState("ISP1", 40),
            ProviderState("ISP2", 80),
        ]

        target, _reason = controller.decide("1.1.1.2", states)
        self.assertEqual(target.name, "ISP2")

        result = controller.apply(
            "1.1.1.2",
            {"name": "ISP2", "table": 102},
        )
        self.assertFalse(result["applied"])
        self.assertTrue(router.last_commands)

    def test_unreachable_current_selects_best(self):
        controller = RouteController(
            LinuxRouter(dry_run=True),
            [],
            {"minimum_score": 30},
        )
        controller.client_wan["1.1.1.2"] = "ISP1"
        states = [
            ProviderState("ISP1", 10, online=False),
            ProviderState("ISP2", 70),
        ]

        target, _reason = controller.decide("1.1.1.2", states)
        self.assertEqual(target.name, "ISP2")

if __name__ == "__main__":
    unittest.main()
