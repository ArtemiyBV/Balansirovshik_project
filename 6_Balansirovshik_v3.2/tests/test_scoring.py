import unittest

from analyzer.scoring import calculate_score

SCORING_CONFIG = {
    "ping_weight": 25,
    "jitter_weight": 20,
    "loss_weight": 30,
    "download_weight": 15,
    "upload_weight": 10,
    "max_ping_ms": 100,
    "max_jitter_ms": 50,
    "max_download_mbps": 1000,
    "max_upload_mbps": 1000,
}

class ScoringTests(unittest.TestCase):
    def test_score_range(self):
        metrics = {
            "ping_ms": 10,
            "jitter_ms": 2,
            "loss_percent": 0,
            "download_mbps": 500,
            "upload_mbps": 50,
        }

        score, _parts = calculate_score(metrics, SCORING_CONFIG)
        self.assertGreaterEqual(score, 0)
        self.assertLessEqual(score, 100)

    def test_missing_throughput_is_not_treated_as_zero(self):
        measured = {
            "ping_ms": 10,
            "jitter_ms": 2,
            "loss_percent": 0,
            "download_mbps": None,
            "upload_mbps": None,
        }
        without_throughput = {
            "ping_ms": 10,
            "jitter_ms": 2,
            "loss_percent": 0,
        }

        measured_score, _ = calculate_score(measured, SCORING_CONFIG)
        baseline_score, _ = calculate_score(
            without_throughput,
            SCORING_CONFIG,
        )
        self.assertEqual(measured_score, baseline_score)

    def test_no_traffic_is_not_automatically_better(self):
        with_traffic = {
            "ping_ms": 10,
            "jitter_ms": 2,
            "loss_percent": 0,
            "download_mbps": 500,
            "upload_mbps": 50,
        }
        without_traffic = {
            "ping_ms": 10,
            "jitter_ms": 2,
            "loss_percent": 0,
            "download_mbps": 0,
            "upload_mbps": 0,
        }

        loaded_score, _ = calculate_score(with_traffic, SCORING_CONFIG)
        idle_score, _ = calculate_score(without_traffic, SCORING_CONFIG)
        self.assertGreater(loaded_score, idle_score)

if __name__ == "__main__":
    unittest.main()
