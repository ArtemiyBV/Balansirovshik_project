import unittest
from network.routing import LinuxRouter
from automation.failover import RouteController
class S:
 def __init__(self,n,score,online=True): self.name=n; self.scores={'score':score}; self.online=online
class T(unittest.TestCase):
 def test_dry_run_never_applies(self):
  r=LinuxRouter(True); c=RouteController(r,[{'name':'ISP1','table':101}],{'minimum_score':0,'switch_margin':1,'bad_cycles_before_switch':1,'switching_mode':'margin','switch_cooldown_seconds':0}); c.client_wan['1.1.1.2']='ISP1'; self.assertEqual(c.decide('1.1.1.2',[S('ISP1',40),S('ISP2',80)])[0].name,'ISP2'); x=c.apply('1.1.1.2',{'name':'ISP2','table':102}); self.assertFalse(x['applied']); self.assertTrue(r.last_commands)
 def test_unreachable_current_selects_best(self):
  r=LinuxRouter(True); c=RouteController(r,[],{'minimum_score':30}); c.client_wan['1.1.1.2']='ISP1'; self.assertEqual(c.decide('1.1.1.2',[S('ISP1',10,False),S('ISP2',70)])[0].name,'ISP2')
if __name__=='__main__': unittest.main()
