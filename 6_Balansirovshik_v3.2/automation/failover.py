

from __future__ import annotations

import time

class RouteController:
    def __init__(self, router, providers: list[dict], settings: dict) -> None:
        self.router = router
        self.providers = providers
        self.settings = settings
        self.client_wan: dict[str, str] = {}
        self.bad_counts: dict[str, int] = {}
        self.last_switch: dict[str, float] = {}
        self.idle_counts: dict[str, int] = {}

    def available(self, states: list) -> list:
        minimum_score = float(self.settings.get("minimum_score", 30))
        return [
            state
            for state in states
            if state.online
            and float(state.scores.get("score", 0)) >= minimum_score
        ]

    def best(self, states: list):
        candidates = self.available(states)
        if not candidates:
            return None
        return max(
            candidates,
            key=lambda state: float(state.scores.get("score", 0)),
        )

    def _cooldown_ok(self, client_ip: str) -> bool:
        last_switch = self.last_switch.get(client_ip, 0)
        cooldown = float(self.settings.get("switch_cooldown_seconds", 15))
        return time.monotonic() - last_switch >= cooldown

    def _idle_target(
        self,
        states: list,
        current_name: str,
        wan_loads: dict[str, float],
    ):
        candidates = self.available(states)
        current = next(
            (state for state in candidates if state.name == current_name),
            None,
        )
        if not candidates:
            return None

        capacities = {
            provider.get("name"): max(
                1.0,
                float(provider.get("capacity_mbps", 100)),
            )
            for provider in self.providers
        }

        def utilization(state) -> float:
            capacity = capacities.get(state.name, 100.0)
            return float(wan_loads.get(state.name, 0.0)) / capacity

        target = min(candidates, key=utilization)
        if current is None or target.name == current_name:
            return None

        current_score = float(current.scores.get("score", 0))
        target_score = float(target.scores.get("score", 0))
        maximum_score_loss = float(
            self.settings.get("rebalance_max_score_loss", 10)
        )
        if target_score < current_score - maximum_score_loss:
            return None

        difference = (utilization(current) - utilization(target)) * 100
        minimum_difference = float(
            self.settings.get("rebalance_min_difference_percent", 15)
        )
        if difference < minimum_difference:
            return None

        return target

    def decide(
        self,
        client_ip: str,
        states: list,
        traffic_mbps: float | None = None,
        wan_loads: dict[str, float] | None = None,
        traffic_available: bool = True,
    ):
        current_name = self.client_wan.get(client_ip)
        current = next(
            (state for state in states if state.name == current_name),
            None,
        )
        best = self.best(states)
        if best is None:
            return None, "Нет доступных WAN"

        if current is None or not current.online:
            self.bad_counts[client_ip] = 0
            return best, "Текущий WAN недоступен"

        guard_enabled = bool(
            self.settings.get("traffic_guard_enabled", False)
        )
        threshold = float(
            self.settings.get("traffic_switch_block_mbps", 20)
        )

        if guard_enabled and not traffic_available:
            return (
                current,
                "Защита активного клиента: статистика трафика недоступна, "
                "переключение отложено",
            )

        if (
            guard_enabled
            and traffic_mbps is not None
            and traffic_mbps >= threshold
        ):
            self.idle_counts[client_ip] = 0
            return (
                current,
                f"Клиент активен: {traffic_mbps:.1f} Мбит/с "
                f"(порог {threshold:.1f})",
            )

        idle_rebalance = bool(
            self.settings.get("idle_rebalance_enabled", True)
        )
        if guard_enabled and idle_rebalance:
            self.idle_counts[client_ip] = (
                self.idle_counts.get(client_ip, 0) + 1
            )
            required_cycles = max(
                1,
                int(self.settings.get("idle_cycles_before_rebalance", 3)),
            )
            if (
                self.idle_counts[client_ip] >= required_cycles
                and self._cooldown_ok(client_ip)
            ):
                target = self._idle_target(
                    states,
                    current_name,
                    wan_loads or {},
                )
                if target is not None:
                    return (
                        target,
                        "Перераспределение неактивного клиента "
                        "для разгрузки провайдера",
                    )
        else:
            self.idle_counts[client_ip] = 0

        if best.name == current.name:
            self.bad_counts[client_ip] = 0
            return current, "Текущий WAN лучший"

        difference = float(best.scores.get("score", 0)) - float(
            current.scores.get("score", 0)
        )
        if difference <= 0:
            self.bad_counts[client_ip] = 0
            return current, "Текущий WAN не хуже"

        self.bad_counts[client_ip] = self.bad_counts.get(client_ip, 0) + 1
        mode = self.settings.get("switching_mode", "both")
        margin_reached = difference >= float(
            self.settings.get("switch_margin", 5)
        )
        cycles_reached = self.bad_counts[client_ip] >= max(
            1,
            int(self.settings.get("bad_cycles_before_switch", 3)),
        )
        conditions = {
            "margin": margin_reached,
            "bad_cycles": cycles_reached,
            "both": margin_reached and cycles_reached,
        }
        if not conditions.get(mode, False):
            return (
                current,
                f"Ожидание: +{difference:.1f}; "
                f"проигрыши {self.bad_counts[client_ip]}",
            )

        if not self._cooldown_ok(client_ip):
            return current, "Cooldown"

        return (
            best,
            f"Переключение: +{difference:.1f}; "
            f"проигрыши {self.bad_counts[client_ip]}",
        )

    def apply(self, client_ip: str, provider: dict) -> dict:
        result = self.router.set_client_wan(client_ip, provider)
        if self.router.dry_run:
            return {
                "applied": False,
                "dry_run": True,
                "result": result,
            }

        self.client_wan[client_ip] = provider["name"]
        self.last_switch[client_ip] = time.monotonic()
        self.bad_counts[client_ip] = 0
        self.idle_counts[client_ip] = 0
        return {
            "applied": True,
            "dry_run": False,
            "result": result,
        }
