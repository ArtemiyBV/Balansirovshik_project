import tempfile
import time
import unittest
from pathlib import Path

from storage.history import HistoryStore
from backend.main import period_seconds
from fastapi import HTTPException

class HistoryStoreTests(unittest.TestCase):
    def test_persists_and_returns_oldest_to_newest(self):
        with tempfile.TemporaryDirectory() as directory:
            store = HistoryStore(Path(directory) / 'history.sqlite3')
            store.append('analyzer', {'timestamp': 100.0, 'value': 1})
            store.append('analyzer', {'timestamp': 101.0, 'value': 2})
            self.assertEqual([x['value'] for x in store.recent('analyzer', 99, 10)], [1, 2])

    def test_since_filter_and_kind_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = HistoryStore(Path(directory) / 'history.sqlite3')
            store.append('analyzer', {'timestamp': 100.0, 'value': 'old'})
            store.append('speedtest', {'timestamp': 105.0, 'value': 'speed'})
            store.append('analyzer', {'timestamp': 110.0, 'value': 'new'})
            self.assertEqual([x['value'] for x in store.recent('analyzer', 105, 10)], ['new'])
            self.assertEqual([x['value'] for x in store.recent('speedtest', 0, 10)], ['speed'])

    def test_recent_supports_offset_for_large_history_pagination(self):
        with tempfile.TemporaryDirectory() as directory:
            store = HistoryStore(Path(directory) / "history.sqlite3")
            for value in range(6):
                store.append("client_traffic", {"timestamp": 100 + value, "value": value})
            first_page = store.recent("client_traffic", 0, limit=2, offset=0)
            second_page = store.recent("client_traffic", 0, limit=2, offset=2)
            third_page = store.recent("client_traffic", 0, limit=2, offset=4)
        self.assertEqual([item["value"] for item in first_page], [4, 5])
        self.assertEqual([item["value"] for item in second_page], [2, 3])
        self.assertEqual([item["value"] for item in third_page], [0, 1])

    def test_sampled_history_respects_single_record_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            store = HistoryStore(Path(directory) / "history.sqlite3")
            start_time = time.time()
            store.append("analyzer", {"timestamp": start_time, "value": 1})
            store.append("analyzer", {"timestamp": start_time + 1, "value": 2})

            records = store.sampled(
                "analyzer",
                since=start_time,
                limit=1,
            )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["value"], 2)

    def test_sampled_history_covers_the_requested_range(self):
        with tempfile.TemporaryDirectory() as directory:
            store = HistoryStore(Path(directory) / 'history.sqlite3')
            start_time = time.time()
            for timestamp in range(100):
                store.append(
                    'analyzer',
                    {'timestamp': start_time + timestamp, 'value': timestamp},
                )

            records = store.sampled('analyzer', since=start_time, limit=10)

            self.assertLessEqual(len(records), 10)
            self.assertEqual(records[0]['value'], 0)
            self.assertGreaterEqual(records[-1]['value'], 90)

class PeriodTests(unittest.TestCase):
    def test_period_units(self):
        self.assertEqual(period_seconds(2, 'hours'), 7200)
        self.assertEqual(period_seconds(1, 'weeks'), 604800)

    def test_rejects_invalid_period(self):
        with self.assertRaises(HTTPException):
            period_seconds(0, 'minutes')
        with self.assertRaises(HTTPException):
            period_seconds(9999, 'days')
        with self.assertRaises(HTTPException):
            period_seconds(2, 'fortnights')

if __name__ == '__main__':
    unittest.main()
