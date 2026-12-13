import unittest

from analyzer.scoring import calculate_score, validate_weights

class ScoreV3Tests(unittest.TestCase):
    def test_zero_weights_rejected(self):
        config = {
            f"{name}_weight": 0
            for name in ("ping", "jitter", "loss", "download", "upload")
        }
        with self.assertRaises(ValueError):
            validate_weights(config)

    def test_weights_are_configurable(self):
        config = {
            "ping_weight": 100,
            "jitter_weight": 0,
            "loss_weight": 0,
            "download_weight": 0,
            "upload_weight": 0,
        }
        metrics = {
            "ping_ms": 25,
            "jitter_ms": 40,
            "loss_percent": 90,
        }

        score, _parts = calculate_score(metrics, config)
        self.assertAlmostEqual(score, 75)

    def test_loss_penalty_is_nonlinear(self):
        config = {
            "ping_weight": 0,
            "jitter_weight": 0,
            "loss_weight": 100,
            "download_weight": 0,
            "upload_weight": 0,
        }
        score, _parts = calculate_score({"loss_percent": 5}, config)
        self.assertLess(score, 80)

if __name__ == "__main__":
    unittest.main()
