import unittest
from analyzer.scoring import calculate_score
class T(unittest.TestCase):
 def test_score_range(self):
  s,_=calculate_score({'ping_ms':10,'jitter_ms':2,'loss_percent':0,'download_mbps':500,'upload_mbps':50},{'ping_weight':25,'jitter_weight':20,'loss_weight':30,'download_weight':15,'upload_weight':10,'max_ping_ms':100,'max_jitter_ms':50,'max_download_mbps':1000,'max_upload_mbps':1000}); self.assertGreaterEqual(s,0); self.assertLessEqual(s,100)
 def test_missing_throughput_is_not_treated_as_zero(self):
  cfg={'ping_weight':25,'jitter_weight':20,'loss_weight':30,'download_weight':15,'upload_weight':10,'max_ping_ms':100,'max_jitter_ms':50,'max_download_mbps':1000,'max_upload_mbps':1000}
  a,_=calculate_score({'ping_ms':10,'jitter_ms':2,'loss_percent':0,'download_mbps':None,'upload_mbps':None},cfg)
  b,_=calculate_score({'ping_ms':10,'jitter_ms':2,'loss_percent':0},cfg)
  self.assertEqual(a,b)
 def test_no_traffic_is_not_automatically_better(self):
  cfg={'ping_weight':25,'jitter_weight':20,'loss_weight':30,'download_weight':15,'upload_weight':10,'max_ping_ms':100,'max_jitter_ms':50,'max_download_mbps':1000,'max_upload_mbps':1000}
  a,_=calculate_score({'ping_ms':10,'jitter_ms':2,'loss_percent':0,'download_mbps':500,'upload_mbps':50},cfg); b,_=calculate_score({'ping_ms':10,'jitter_ms':2,'loss_percent':0,'download_mbps':0,'upload_mbps':0},cfg); self.assertGreater(a,b)
if __name__=='__main__': unittest.main()
