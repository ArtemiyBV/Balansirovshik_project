import unittest
from setup import load_config, validate, build_netplan, build_dnsmasq, build_nft

class SetupTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_default_config_valid(self):
        self.assertTrue(validate(self.cfg))

    def test_management_ip_is_preserved_with_dhcp(self):
        iface = build_netplan(self.cfg)['network']['ethernets']['enp2s0']
        self.assertTrue(iface['dhcp4'])
        self.assertIn('172.21.197.197/23', iface['addresses'])

    def test_dnsmasq_uses_only_bind_dynamic(self):
        text = build_dnsmasq(self.cfg)
        self.assertIn('bind-dynamic', text)
        self.assertNotIn('bind-interfaces', text)

    def test_nft_forward_rules_are_valid_shape(self):
        text = build_nft(self.cfg)
        self.assertIn('iifname "enp4s0" oifname "enp2s0" accept', text)
        self.assertNotIn('policy drop', text)
        self.assertIn('masquerade', text)

    def test_rejects_lan_wan_collision(self):
        bad = load_config()
        bad['wan'][0]['interface'] = bad['lan']['interface']
        with self.assertRaises(ValueError):
            validate(bad)

if __name__ == '__main__':
    unittest.main()
