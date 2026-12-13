import time

class RouteController:
    def __init__(self, router, providers, settings):
        self.router = router
        self.providers = providers
        self.settings = settings
        self.client_wan = {}
        self.bad_counts = {}
        self.last_switch = {}
        self.idle_counts = {}

    def available(self, states):
        return [s for s in states if s.online and float(s.scores.get('score', 0)) >= float(self.settings.get('minimum_score', 30))]

    def best(self, states):
        available = self.available(states)
        return max(available, key=lambda s: float(s.scores.get('score', 0))) if available else None

    def _cooldown_ok(self, ip):
        return time.monotonic() - self.last_switch.get(ip, 0) >= float(self.settings.get('switch_cooldown_seconds', 15))

    def _idle_target(self, states, current_name, wan_loads):

        candidates = self.available(states)
        current = next((s for s in candidates if s.name == current_name), None)
        if not candidates:
            return None
        capacities = {w.get('name'): max(1.0, float(w.get('capacity_mbps', 100))) for w in self.providers}
        def utilization(item):
            return float(wan_loads.get(item.name, 0.0)) / capacities.get(item.name, 100.0)
        target = min(candidates, key=utilization)
        if current is None or target.name == current_name:
            return None
        current_score = float(current.scores.get('score', 0))
        target_score = float(target.scores.get('score', 0))
        if target_score < current_score - float(self.settings.get('rebalance_max_score_loss', 10)):
            return None
        gap = (utilization(current) - utilization(target)) * 100.0
        if gap < float(self.settings.get('rebalance_min_difference_percent', 15)):
            return None
        return target

    def decide(self, ip, states, traffic_mbps=None, wan_loads=None, traffic_available=True):
        current_name = self.client_wan.get(ip)
        cur = next((s for s in states if s.name == current_name), None)
        best = self.best(states)
        if best is None:
            return None, 'Нет доступных WAN'
        if cur is None or not cur.online:
            self.bad_counts[ip] = 0
            return best, 'Текущий WAN недоступен'

        guard_enabled = bool(self.settings.get('traffic_guard_enabled', False))
        threshold = float(self.settings.get('traffic_switch_block_mbps', 20))
        if guard_enabled and not traffic_available:
            return cur, 'Защита активного клиента: статистика трафика недоступна, переключение отложено'
        if guard_enabled and traffic_mbps is not None and traffic_mbps >= threshold:
            self.idle_counts[ip] = 0
            return cur, 'Клиент активен: %.1f Мбит/с (порог %.1f)' % (traffic_mbps, threshold)

        if guard_enabled and bool(self.settings.get('idle_rebalance_enabled', True)):
            self.idle_counts[ip] = self.idle_counts.get(ip, 0) + 1
            idle_cycles = max(1, int(self.settings.get('idle_cycles_before_rebalance', 3)))
            if self.idle_counts[ip] >= idle_cycles and self._cooldown_ok(ip):
                target = self._idle_target(states, current_name, wan_loads or {})
                if target is not None:
                    return target, 'Перераспределение неактивного клиента для разгрузки провайдера'
        else:
            self.idle_counts[ip] = 0

        if best.name == cur.name:
            self.bad_counts[ip] = 0
            return cur, 'Текущий WAN лучший'
        diff = float(best.scores.get('score', 0)) - float(cur.scores.get('score', 0))
        if diff <= 0:
            self.bad_counts[ip] = 0
            return cur, 'Текущий WAN не хуже'
        self.bad_counts[ip] = self.bad_counts.get(ip, 0) + 1
        mode = self.settings.get('switching_mode', 'both')
        margin_ok = diff >= float(self.settings.get('switch_margin', 5))
        cycles_ok = self.bad_counts[ip] >= max(1, int(self.settings.get('bad_cycles_before_switch', 3)))
        allowed = {'margin': margin_ok, 'bad_cycles': cycles_ok, 'both': margin_ok and cycles_ok}.get(mode, False)
        if not allowed:
            return cur, 'Ожидание: +%.1f; проигрыши %s' % (diff, self.bad_counts[ip])
        if not self._cooldown_ok(ip):
            return cur, 'Cooldown'
        return best, 'Переключение: +%.1f; проигрыши %s' % (diff, self.bad_counts[ip])

    def apply(self, ip, provider):
        result = self.router.set_client_wan(ip, provider)
        if self.router.dry_run:
            return {'applied': False, 'dry_run': True, 'result': result}
        self.client_wan[ip] = provider['name']
        self.last_switch[ip] = time.monotonic()
        self.bad_counts[ip] = 0
        self.idle_counts[ip] = 0
        return {'applied': True, 'dry_run': False, 'result': result}
