import unittest
from unittest.mock import patch
from network.clients import _netbios_name

class ClientNameTests(unittest.TestCase):
 @patch('network.clients.shutil.which',return_value='/usr/bin/nmblookup')
 @patch('network.clients.subprocess.run')
 def test_netbios_name_ignores_workgroup(self,run,_which):
  class R: returncode=0;stdout='Looking up status of 192.168.100.10\nWORKGROUP <00> - <GROUP> B <ACTIVE>\nDESKTOP-01 <00> - B <ACTIVE>\nDESKTOP-01 <20> - B <ACTIVE>\n';stderr=''
  run.return_value=R()
  self.assertEqual(_netbios_name('192.168.100.10'),'DESKTOP-01')
if __name__=='__main__':unittest.main()
