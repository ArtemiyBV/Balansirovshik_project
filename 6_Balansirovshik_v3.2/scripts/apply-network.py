

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from network.routing import LinuxRouter, RoutingError

def main() -> int:
    config_path = ROOT / "config.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    settings = config.get("settings", {})

    if settings.get("dry_run", True):
        print("DRY-RUN: системные маршруты не изменены")
        return 0

    router = LinuxRouter(dry_run=False)
    router.enable_forwarding()

    for wan in config.get("wan", []):
        router.setup_wan_table(wan)

    assignments = config.get("clients", {}).get("assignments", {})
    providers = config.get("wan", [])
    for client_ip, provider_name in assignments.items():
        provider = next(
            (
                item
                for item in providers
                if item.get("name") == provider_name
            ),
            None,
        )
        if provider is not None:
            router.set_client_wan(client_ip, provider)

    print("Policy routing applied")
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RoutingError as exc:
        print("ERROR:", exc, file=sys.stderr)
        raise SystemExit(2) from exc

