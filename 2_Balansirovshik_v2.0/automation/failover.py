class RouteController:
    def __init__(self, router, providers, margin=5.0, minimum_score=30.0):
        self.router = router
        self.providers = providers
        self.margin = margin
        self.minimum_score = minimum_score
        self.client_wan = {}

    def best_provider(self, states):
        available = [
            s for s in states
            if s.online and s.scores["score"] >= self.minimum_score
        ]
        if not available:
            return None
        return max(available, key=lambda s: s.scores["score"])

    def choose_for_client(self, client_ip, states):
        best = self.best_provider(states)
        if best is None:
            return None, "нет доступных WAN"

        current_name = self.client_wan.get(client_ip)
        current = next(
            (s for s in states if s.name == current_name),
            None,
        )

        if current and current.online:
            if best.name != current.name:
                improvement = best.scores["score"] - current.scores["score"]
                if improvement < self.margin:
                    return current, "текущий WAN оставлен: разница меньше порога"
            else:
                return current, "текущий WAN уже лучший"
        return best, "выбран лучший доступный WAN"

    def apply(self, client_ip, provider):
        self.router.set_client_wan(client_ip, {
            "table": provider.table,
        })
        self.client_wan[client_ip] = provider.name
