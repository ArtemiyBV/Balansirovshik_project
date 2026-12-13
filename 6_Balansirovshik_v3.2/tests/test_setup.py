import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import setup

def configured_sample():
    return {
        "app": {"name": "Балансировщик", "version": "3.2"},
        "settings": {"dry_run": True},
        "lan": {
            "interface": "lan0",
            "address": "192.168.100.1/24",
            "dhcp": {
                "enabled": True,
                "start": "192.168.100.100",
                "end": "192.168.100.200",
                "lease_time": "12h",
            },
        },
        "wan": [
            {
                "name": "ISP1",
                "interface": "wan0",
                "method": "dhcp",
                "gateway": "auto",
                "table": 101,
                "metric": 10,
            }
        ],
        "clients": {"assignments": {}},
        "management": {
            "interface": "wan0",
            "address": "172.21.197.197/23",
        },
    }

class SetupTests(unittest.TestCase):
    def setUp(self):
        self.config = configured_sample()

    def test_unconfigured_template_requires_wizard(self):
        config = setup.load_config()
        with self.assertRaisesRegex(ValueError, "lan.interface"):
            setup.validate(config)

    def test_configured_sample_is_valid_without_fixed_device_names(self):
        self.assertTrue(setup.validate(self.config))

    def test_management_ip_is_preserved_with_dhcp(self):
        netplan = setup.build_netplan(self.config)
        interface = netplan["network"]["ethernets"]["wan0"]
        self.assertTrue(interface["dhcp4"])
        self.assertIn("172.21.197.197/23", interface["addresses"])

    def test_management_ip_is_preserved_on_lan_interface(self):
        config = configured_sample()
        config["management"] = {
            "interface": "lan0",
            "address": "192.168.100.10/24",
        }

        self.assertTrue(setup.validate(config))
        netplan = setup.build_netplan(config)
        lan_addresses = netplan["network"]["ethernets"]["lan0"]["addresses"]
        self.assertIn("192.168.100.1/24", lan_addresses)
        self.assertIn("192.168.100.10/24", lan_addresses)

    def test_conntrack_accounting_enabled(self):
        self.assertIn(
            "net.netfilter.nf_conntrack_acct=1",
            setup.build_sysctl(),
        )

    def test_dnsmasq_uses_only_bind_dynamic(self):
        config = self.config
        config["lan"]["subnet"] = "192.168.100.0/24"
        text = setup.build_dnsmasq(config)
        self.assertIn("bind-dynamic", text)
        self.assertNotIn("bind-interfaces", text)
        self.assertIn("address=/bsrk.home/192.168.100.1", text)
        self.assertIn("dhcp-option=6,192.168.100.1", text)

    def test_dnsmasq_local_dns_survives_when_dhcp_is_disabled(self):
        config = configured_sample()
        config["lan"]["dhcp"]["enabled"] = False
        config["lan"]["subnet"] = "192.168.100.0/24"
        text = setup.build_dnsmasq(config)
        self.assertIn("address=/bsrk.home/192.168.100.1", text)
        self.assertNotIn("dhcp-range=", text)
        self.assertNotIn("dhcp-option=6,", text)

    def test_nft_forward_rules_use_selected_interfaces(self):
        config = self.config
        config["lan"]["subnet"] = "192.168.100.0/24"
        rules = setup.build_nft(config)
        self.assertIn('iifname "lan0" oifname "wan0" accept', rules)
        self.assertNotIn("policy drop", rules)
        self.assertIn("masquerade", rules)

    def test_rejects_lan_wan_collision(self):
        invalid_config = configured_sample()
        invalid_config["wan"][0]["interface"] = invalid_config["lan"]["interface"]
        with self.assertRaises(ValueError):
            setup.validate(invalid_config)

    def test_rollback_files_restores_previous_files_and_removes_new_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "etc" / "service.conf"
            new_target = root / "etc" / "new.conf"
            backup_copy = root / "snapshot" / "files" / "service.conf"
            backup_copy.parent.mkdir(parents=True)
            target.parent.mkdir(parents=True)
            backup_copy.write_text("old-value", encoding="utf-8")
            target.write_text("new-value", encoding="utf-8")
            new_target.write_text("created-during-install", encoding="utf-8")
            manifest = {
                "files": [
                    {"source": str(target), "exists": True, "backup": str(backup_copy)},
                    {"source": str(new_target), "exists": False},
                ]
            }
            (root / "snapshot" / "manifest.json").write_text(
                setup.json.dumps(manifest), encoding="utf-8"
            )
            with patch("setup.run"):
                setup.rollback_files(root / "snapshot")
            self.assertEqual(target.read_text(encoding="utf-8"), "old-value")
            self.assertFalse(new_target.exists())

    def test_wizard_assigns_detected_interfaces(self):
        config = configured_sample()
        config["wan"] = []
        config.pop("management", None)
        interfaces = {
            "lan-port": {"up": True, "ips": [], "cidrs": []},
            "wan-port": {"up": True, "ips": [], "cidrs": []},
        }
        answers = ["1", "2", "", "", ""]

        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.yaml"
            with patch.object(setup, "CONFIG", config_path):
                with patch("builtins.input", side_effect=answers):
                    with patch("setup.detect_ssh_management", return_value=None):
                        setup.interface_wizard(config, interfaces)

                saved = setup.yaml.safe_load(config_path.read_text(encoding="utf-8"))

        self.assertEqual(saved["lan"]["interface"], "lan-port")
        self.assertEqual(saved["wan"][0]["interface"], "wan-port")
        self.assertEqual(saved["wan"][0]["method"], "dhcp")

    def test_detects_ssh_management_from_who_session(self):
        found = {
            "wan0": {
                "up": True,
                "ips": ["10.0.0.10"],
                "cidrs": ["10.0.0.10/24"],
            }
        }
        who_result = setup.subprocess.CompletedProcess(
            ["who", "-m"],
            0,
            "admin pts/0 2026-11-18 (203.0.213.15)\n",
            "",
        )
        route_result = setup.subprocess.CompletedProcess(
            ["ip", "-4", "route", "get", "203.0.213.15"],
            0,
            "203.0.213.15 via 10.0.0.1 dev wan0 src 10.0.0.10\n",
            "",
        )

        with patch.dict("os.environ", {"SSH_CONNECTION": "", "SSH_CLIENT": ""}):
            with patch("setup.run", side_effect=[who_result, route_result]):
                detected = setup.detect_ssh_management(found)

        self.assertEqual(
            detected,
            {"interface": "wan0", "address": "10.0.0.10/24"},
        )

    def test_ssh_on_wan_is_warning_only_and_does_not_change_netplan(self):
        config = configured_sample()
        config.pop("management", None)
        detected = {"interface": "wan0", "address": "172.21.197.197/23"}
        with patch("setup.detect_ssh_management", return_value=detected):
            result = setup.warn_active_ssh_management(config, {"lan0": {}, "wan0": {}})
        self.assertEqual(result, detected)
        self.assertNotIn("management", config)
        wan_netplan = setup.build_netplan(config)["network"]["ethernets"]["wan0"]
        self.assertNotIn("addresses", wan_netplan)

    def test_wizard_warns_and_continues_when_ssh_is_on_selected_wan(self):
        config = configured_sample()
        config.pop("management", None)
        interfaces = {
            "lan-port": {"up": True, "ips": [], "cidrs": []},
            "wan-port": {
                "up": True,
                "ips": ["172.21.197.197"],
                "cidrs": ["172.21.197.197/23"],
            },
        }
        answers = ["1", "2", "", "", ""]

        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.yaml"
            with patch.object(setup, "CONFIG", config_path):
                with patch("builtins.input", side_effect=answers):
                    with patch(
                        "setup.detect_ssh_management",
                        return_value={
                            "interface": "wan-port",
                            "address": "172.21.197.197/23",
                        },
                    ):
                        setup.interface_wizard(config, interfaces)
                saved = setup.yaml.safe_load(config_path.read_text(encoding="utf-8"))

        self.assertEqual(saved["wan"][0]["interface"], "wan-port")
        self.assertNotIn("management", saved)

    def test_installer_does_not_refuse_unselected_ssh_interface(self):
        config = configured_sample()
        detected = {"interface": "ssh0", "address": "10.0.0.10/24"}
        with patch("setup.detect_ssh_management", return_value=detected):
            result = setup.warn_active_ssh_management(
                config, {"lan0": {}, "wan0": {}, "ssh0": {}}
            )
        self.assertEqual(result, detected)

    def test_wizard_warns_but_does_not_drop_unselected_ssh_interface(self):
        config = configured_sample()
        interfaces = {
            "lan-port": {"up": True, "ips": [], "cidrs": []},
            "ssh-port": {
                "up": True,
                "ips": ["10.0.0.10"],
                "cidrs": ["10.0.0.10/24"],
            },
            "other-wan": {"up": True, "ips": [], "cidrs": []},
        }
        answers = ["1", "3", "", "", ""]

        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.yaml"
            with patch.object(setup, "CONFIG", config_path):
                with patch("builtins.input", side_effect=answers):
                    with patch(
                        "setup.detect_ssh_management",
                        return_value={
                            "interface": "ssh-port",
                            "address": "10.0.0.10/24",
                        },
                    ):
                        setup.interface_wizard(config, interfaces)

                saved = setup.yaml.safe_load(config_path.read_text(encoding="utf-8"))

        self.assertEqual(saved["wan"][0]["interface"], "other-wan")
        self.assertEqual(saved["lan"]["interface"], "lan-port")

if __name__ == "__main__":
    unittest.main()
