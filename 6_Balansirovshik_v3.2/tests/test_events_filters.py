import asyncio
import time
import unittest
from unittest.mock import patch

from backend import main
from utils.timezone import moscow_time

class EventFilterTests(unittest.TestCase):
    def test_event_categories(self):
        self.assertEqual(main.event_category("TRAFFIC_GUARD_CLIENT_ACTIVE"), "traffic_guard")
        self.assertEqual(main.event_category("WAN_UNAVAILABLE"), "wan")
        self.assertEqual(main.event_category("CLIENT_WAN_SWITCH"), "client")
        self.assertEqual(main.event_category("SPEEDTEST_FAILED"), "speedtest")
        self.assertEqual(main.event_category("ANALYZER_ERROR"), "system")

    def test_event_endpoint_filters_by_level_category_and_search(self):
        now = time.time()
        records = [
            {
                "timestamp": now - 10,
                "level": "WARNING",
                "event": "TRAFFIC_GUARD_CLIENT_ACTIVE",
                "description": "Нагрузка клиента выше порога",
                "client_ip": "192.0.2.10",
            },
            {
                "timestamp": now - 20,
                "level": "ERROR",
                "event": "WAN_UNAVAILABLE",
                "description": "Провайдер недоступен",
                "wan": "ISP1",
            },
        ]
        with patch.object(main.history_store, "recent", return_value=records):
            with patch.object(main, "load_config", return_value={"settings": {}}):
                result = asyncio.run(
                    main.events(
                        limit=100,
                        period_value=1,
                        period_unit="days",
                        level="warning",
                        category="traffic_guard",
                        search="192.0.2.10",
                    )
                )

        self.assertEqual(result["total_events"], 1)
        self.assertEqual(result["events"][0]["event"], "TRAFFIC_GUARD_CLIENT_ACTIVE")
        self.assertFalse(result["traffic"]["guard_enabled"])

    def test_event_endpoint_rejects_invalid_filters(self):
        with self.assertRaises(main.HTTPException) as error:
            asyncio.run(main.events(level="critical"))
        self.assertEqual(error.exception.status_code, 400)

    def test_event_period_rejects_overlong_range(self):
        with self.assertRaises(main.HTTPException):
            asyncio.run(
                main.events(period_value=5, period_unit="weeks")
            )

class MoscowTimeTests(unittest.TestCase):
    def test_unix_zero_formats_in_moscow_timezone(self):
        self.assertEqual(moscow_time(0), "1970-01-01 03:00:00")

    def test_ui_has_moscow_timezone_and_event_period_filters(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("timeZone: 'Europe/Moscow'", source)
        self.assertIn('id="eventPeriod"', source)
        self.assertIn('id="eventCategory"', source)
        self.assertNotIn("JSON.stringify(events.traffic", source)

    def test_analyze_once_waits_for_in_progress_cycle(self):
        previous_busy = main.state["busy"]

        async def scenario():
            main.state["busy"] = True
            task = asyncio.create_task(main.analyze_once())
            await asyncio.sleep(0.02)
            self.assertFalse(task.done())
            main.state["busy"] = False
            await task

        try:
            asyncio.run(scenario())
        finally:
            main.state["busy"] = previous_busy

    def test_panel_html_uses_versioned_assets_and_disables_cache(self):
        from pathlib import Path
        html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("/static/app.js?v=3.2", html)
        self.assertIn("/static/style.css?v=3.2", html)
        self.assertIn("Загрузка веб-панели", html)

    def test_home_loads_clients_independently(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        home_source = source.split("async function home() {", 1)[1].split("async function stats() {", 1)[0]
        self.assertNotIn("Promise.all", home_source)
        self.assertIn("api('/api/clients').then", home_source)
        self.assertIn("api('/api/wans').then", home_source)
        self.assertLess(home_source.index('content.innerHTML ='), home_source.index("api('/api/system')"))

if __name__ == "__main__":
    unittest.main()
