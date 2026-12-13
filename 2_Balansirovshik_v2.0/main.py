import argparse
import time
from datetime import datetime

import yaml

from analyzer.scoring import calculate_score
from network.clients import discover_clients
from network.interfaces import print_interfaces
from network.routing import LinuxRouter
from providers.manager import ProviderManager
from storage.clients import ClientStore
from automation.failover import RouteController

def load_config(path):
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

def validate_config(cfg):
    interval = float(cfg["settings"]["interval_seconds"])
    if interval <= 0:
        raise ValueError("settings.interval_seconds должен быть > 0")

    weights = cfg["scoring"]
    total = sum(
        float(weights[k])
        for k in (
            "ping_weight",
            "jitter_weight",
            "loss_weight",
            "download_weight",
            "upload_weight",
        )
    )
    if abs(total - 100) > 0.001:
        raise ValueError(f"Сумма весов scoring должна быть 100, сейчас {total}")

def print_provider(state):
    m = state.metrics
    s = state.scores
    print(
        f"{state.name:8} "
        f"{'ONLINE' if state.online else 'OFFLINE':7} "
        f"score={s['score']:6.1f} "
        f"ping={m['ping_ms'] if m['ping_ms'] is not None else '-':>7} ms "
        f"jitter={m['jitter_ms'] if m['jitter_ms'] is not None else '-':>7} ms "
        f"loss={m['loss_percent']:5.1f}% "
        f"down={m['download_mbps']:7.1f} Mbps "
        f"up={m['upload_mbps']:7.1f} Mbps"
    )

def main():
    parser = argparse.ArgumentParser(description="Network Analyzer & Multi-WAN Router")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--interfaces", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    cfg = load_config(args.config)
    validate_config(cfg)

    if args.interfaces:
        print_interfaces()
        return

    dry_run = args.dry_run or bool(cfg["settings"].get("dry_run", False))
    router = LinuxRouter(dry_run=dry_run)

    if not dry_run:
        router.enable_forwarding()
        for wan in cfg["wan"]:
            router.setup_wan_table(wan)
        for wan in cfg["wan"]:
            router.setup_wan_table(wan)
        for wan in cfg["wan"]:
            router.setup_wan_table(wan)

    provider_manager = ProviderManager(
        cfg["wan"],
        cfg["scoring"],
        cfg["scoring"]["ping_targets"],
    )

    client_store = ClientStore()
    controller = RouteController(
        router,
        cfg["wan"],
        margin=float(cfg["settings"].get("switch_margin", 5.0)),
        minimum_score=float(cfg["settings"].get("minimum_score", 30.0)),
    )

    interval = float(cfg["settings"]["interval_seconds"])
    auto_mode = bool(cfg["settings"].get("auto_mode", True))

    print("=" * 88)
    print(" NETWORK ANALYZER & MULTI-WAN ROUTER")
    print("=" * 88)
    print(f"Интервал измерений: {interval:g} сек")
    print(f"Автоматический режим: {'ON' if auto_mode else 'OFF'}")
    print(f"Dry-run: {'ON' if dry_run else 'OFF'}")
    print()

    while True:
        started = time.monotonic()
        print(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}]")

        states = provider_manager.test_all()

        print("\nПРОВАЙДЕРЫ:")
        for state in states:
            print_provider(state)

        clients = discover_clients()
        print(f"\nКЛИЕНТЫ: найдено {len(clients)}")

        if clients:
            for client in clients:
                name = client_store.name_for(client["ip"], client["ip"])
                current = controller.client_wan.get(client["ip"], "-")

                print(
                    f"  {name:20} {client['ip']:15} "
                    f"MAC={client['mac']} "
                    f"WAN={current}"
                )

                if auto_mode and states:
                    selected, reason = controller.choose_for_client(
                        client["ip"], states
                    )
                    if selected and selected.name != current:
                        try:
                            controller.apply(client["ip"], selected)
                            print(
                                f"    ROUTE: {client['ip']} -> "
                                f"{selected.name} ({reason})"
                            )
                        except Exception as exc:
                            print(f"    [ROUTE ERROR] {exc}")

        elapsed = time.monotonic() - started
        sleep_for = max(0.0, interval - elapsed)

        if args.once:
            break

        time.sleep(sleep_for)

if __name__ == "__main__":
    main()
