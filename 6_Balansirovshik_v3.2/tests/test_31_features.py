import asyncio
import csv
import io
import unittest
from unittest.mock import AsyncMock, patch

import backend.main as main

class Version31FeatureTests(unittest.TestCase):
    def test_version_and_ten_navigation_tabs(self):
        from pathlib import Path
        root = Path(main.__file__).resolve().parents[1]
        html = (root / "static" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(main.VERSION, "3.2")
        for page in ("home", "stats", "wan", "balance", "clients", "traffic", "logs", "diagnostics", "system", "settings"):
            self.assertIn(f'data-page="{page}"', html)

    def test_periodic_refresh_updates_visible_data_without_forced_rerender(self):
        from pathlib import Path
        root = Path(main.__file__).resolve().parents[1]
        script = (root / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("setInterval(() =>", script)
        self.assertIn("refreshVisiblePage()", script)
        self.assertNotIn("setInterval(() => render()", script)

    def test_overall_csv_has_same_number_of_cells_as_header(self):
        with patch("backend.main.clients", new=AsyncMock(return_value=[])):
            with patch("backend.main.client_traffic_totals", return_value={"192.0.2.2": {"week_bytes": 500}}):
                response = asyncio.run(main.export_clients_csv("week", "overall"))
        rows = list(csv.reader(io.StringIO(response.body.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(len(rows[0]), 7)
        self.assertEqual(len(rows[1]), 7)
        self.assertEqual(rows[1][-1], "500")

    def test_per_client_csv_includes_historical_clients_but_not_router_ip(self):
        historical_ip = "192.0.2.25"
        active_ip = "192.0.2.26"
        router_ip = "192.0.2.1"
        with patch("backend.main.clients", new=AsyncMock(return_value=[{"ip": active_ip, "name": "Now", "mac": "aa:bb:cc:dd:ee:ff", "wan": "ISP1", "upload_mbps": 1, "download_mbps": 2}])):
            with patch("backend.main.client_traffic_totals", return_value={
                historical_ip: {"week_bytes": 400}, active_ip: {"week_bytes": 200}, router_ip: {"week_bytes": 900}
            }):
                with patch("backend.main.load_config", return_value={"lan": {"address": f"{router_ip}/24"}}):
                    response = asyncio.run(main.export_clients_csv("week", "per_client"))
        rows = list(csv.reader(io.StringIO(response.body.decode("utf-8-sig")), delimiter=";"))
        exported_ips = {row[1] for row in rows[1:]}
        self.assertIn(historical_ip, exported_ips)
        self.assertIn(active_ip, exported_ips)
        self.assertNotIn(router_ip, exported_ips)

if __name__ == "__main__":
    unittest.main()
