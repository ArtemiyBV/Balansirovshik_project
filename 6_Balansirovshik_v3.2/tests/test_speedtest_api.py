import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from backend import main

class SpeedTestApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.original_states = main.state["states"]
        self.original_speedtests = dict(main.state["speedtests"])
        self.original_history = list(main.state["speedtest_history"])
        self.original_busy = list(main.state["speedtest_busy"])
        self.original_progress = dict(main.state["speedtest_progress"])
        self.original_lock = main.speed_locks.get("ISP1")

        main.state["states"] = [
            SimpleNamespace(
                name="ISP1",
                scores={"score": 87.5},
            )
        ]
        main.state["speedtests"] = {}
        main.state["speedtest_history"] = []
        main.state["speedtest_busy"] = []
        main.state["speedtest_progress"] = {}
        main.speed_locks.pop("ISP1", None)

    def tearDown(self):
        main.state["states"] = self.original_states
        main.state["speedtests"] = self.original_speedtests
        main.state["speedtest_history"] = self.original_history
        main.state["speedtest_busy"] = self.original_busy
        main.state["speedtest_progress"] = self.original_progress
        main.speed_locks.pop("ISP1", None)
        if self.original_lock is not None:
            main.speed_locks["ISP1"] = self.original_lock

    async def test_manual_speedtest_does_not_change_analyzer_score(self):
        config = {
            "wan": [
                {
                    "name": "ISP1",
                    "interface": "wan0",
                    "table": 101,
                }
            ]
        }
        result = {
            "wan": "ISP1",
            "interface": "wan0",
            "ping_ms": 12.0,
            "download_mbps": 100.0,
            "upload_mbps": 50.0,
            "duration_seconds": 2.0,
            "status": "OK",
            "tested_at": "2026-11-18 12:00:00",
        }

        with patch.object(main, "load_config", return_value=config):
            with patch.object(main, "run_speedtest", return_value=result):
                with patch.object(main.history_store, "append"):
                    with patch.object(main, "record_event"):
                        response = await main.speedtest_one("ISP1")

        self.assertEqual(response["status"], "OK")
        self.assertEqual(main.state["states"][0].scores["score"], 87.5)
        self.assertEqual(main.state["speedtests"]["ISP1"]["download_mbps"], 100.0)

    async def test_duplicate_test_on_same_wan_is_rejected(self):
        config = {
            "wan": [
                {
                    "name": "ISP1",
                    "interface": "wan0",
                    "table": 101,
                }
            ]
        }
        lock = asyncio.Lock()
        await lock.acquire()
        main.speed_locks["ISP1"] = lock

        try:
            with patch.object(main, "load_config", return_value=config):
                with self.assertRaises(HTTPException) as error:
                    await main.speedtest_one("ISP1")
        finally:
            lock.release()

        self.assertEqual(error.exception.status_code, 409)

if __name__ == "__main__":
    unittest.main()
