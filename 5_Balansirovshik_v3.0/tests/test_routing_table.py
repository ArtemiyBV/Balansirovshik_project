import unittest
from unittest.mock import patch
from network.routing import LinuxRouter,RoutingError

class RoutingTableTests(unittest.TestCase):
 @patch.object(LinuxRouter,'ip')
 def test_connected_route_is_added_before_default_without_onlink(self,ip):
  ip.side_effect=['default via 192.168.1.1 dev enp4s1','2: enp4s1 inet 192.168.1.124/24 scope global enp4s1','','']
  r=LinuxRouter(False)
  self.assertEqual(r.setup_wan_table({'interface':'enp4s1','table':102,'gateway':'auto'}),'192.168.1.1')
  calls=[c.args for c in ip.call_args_list]
  self.assertIn('192.168.1.0/24',calls[2])
  self.assertIn('default',calls[3])
  self.assertNotIn('onlink',str(calls))
 @patch.object(LinuxRouter,'ip')
 def test_gateway_outside_subnet_rejected(self,ip):
  ip.side_effect=['default via 192.168.2.1 dev enp4s1','2: enp4s1 inet 192.168.1.124/24 scope global enp4s1']
  with self.assertRaises(RoutingError):LinuxRouter(False).setup_wan_table({'interface':'enp4s1','table':102,'gateway':'auto'})
if __name__=='__main__':unittest.main()
