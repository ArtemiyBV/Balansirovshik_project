import unittest
from analyzer.scoring import calculate_score,validate_weights

class ScoreV3Tests(unittest.TestCase):
 def test_zero_weights_rejected(self):
  with self.assertRaises(ValueError):validate_weights({k+'_weight':0 for k in ('ping','jitter','loss','download','upload')})
 def test_weights_are_configurable(self):
  cfg={'ping_weight':100,'jitter_weight':0,'loss_weight':0,'download_weight':0,'upload_weight':0}
  score,_=calculate_score({'ping_ms':25,'jitter_ms':40,'loss_percent':90},cfg)
  self.assertAlmostEqual(score,75)
 def test_loss_penalty_is_nonlinear(self):
  cfg={'ping_weight':0,'jitter_weight':0,'loss_weight':100,'download_weight':0,'upload_weight':0}
  score,_=calculate_score({'loss_percent':5},cfg)
  self.assertLess(score,80)
if __name__=='__main__':unittest.main()
