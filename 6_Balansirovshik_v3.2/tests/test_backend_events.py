import unittest
from unittest.mock import patch

from backend import main

class EventLoggingTests(unittest.TestCase):
    def setUp(self):
        self.previous_events = list(main.state["events"])
        main.state["events"] = []

    def tearDown(self):
        main.state["events"] = self.previous_events

    def test_unknown_guard_client_is_never_left_unlabelled(self):
        with patch.object(main.history_store, "append"):
            event = main.record_event(
                "WARNING",
                "TRAFFIC_GUARD_CLIENT_ACTIVE",
                "Высокая нагрузка",
                client={"ip": "192.0.2.15"},
                traffic_mbps=45.0,
                threshold_mbps=20.0,
            )

        self.assertEqual(event["client_name"], "Клиент не определён")
        self.assertEqual(event["client_ip"], "192.0.2.15")
        self.assertIsNone(event["client_mac"])

    def test_wan_event_is_not_attributed_to_a_client(self):
        with patch.object(main.history_store, "append"):
            event = main.record_event(
                "ERROR",
                "WAN_UNAVAILABLE",
                "Провайдер недоступен",
                wan="ISP2",
            )

        self.assertEqual(event["wan"], "ISP2")
        self.assertIsNone(event["client_name"])
        self.assertIsNone(event["client_ip"])
        self.assertIsNone(event["client_mac"])

if __name__ == "__main__":
    unittest.main()
