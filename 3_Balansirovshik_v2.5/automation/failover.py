import time

class RouteController:
    def __init__(self,router,providers,settings):
        self.router=router; self.providers=providers; self.settings=settings
        self.client_wan={}; self.bad_counts={}; self.last_switch={}
    def _available(self,states):
        minimum=float(self.settings.get("minimum_score",30))
        return [s for s in states if s.online and s.scores["score"]>=minimum]
    def best(self,states):
        a=self._available(states); return max(a,key=lambda s:s.scores["score"]) if a else None
    def decide(self,client_ip,states):
        best=self.best(states)
        if not best: return None,"нет доступных WAN"
        current_name=self.client_wan.get(client_ip)
        current=next((s for s in states if s.name==current_name),None)
        if current is None or not current.online:
            return best,"текущий WAN недоступен"
        if best.name==current.name:
            self.bad_counts[client_ip]=0; return current,"текущий WAN лучший"
        diff=best.scores["score"]-current.scores["score"]
        if diff <= 0:
            self.bad_counts[client_ip]=0; return current,"текущий WAN не хуже"
        self.bad_counts[client_ip]=self.bad_counts.get(client_ip,0)+1
        mode=self.settings.get("switching_mode","both")
        margin_ok=diff>=float(self.settings.get("switch_margin",5))
        cycles_ok=self.bad_counts[client_ip]>=int(self.settings.get("bad_cycles_before_switch",3))
        if mode=="margin": allowed=margin_ok
        elif mode=="bad_cycles": allowed=cycles_ok
        else: allowed=margin_ok and cycles_ok
        if not allowed: return current,f"ожидание: разница {diff:.1f}; проигрыши {self.bad_counts[client_ip]}"
        cooldown=float(self.settings.get("switch_cooldown_seconds",15))
        last=self.last_switch.get(client_ip,0)
        if time.monotonic()-last<cooldown: return current,"защита от частого переключения"
        return best,f"переключение: +{diff:.1f} балла, {self.bad_counts[client_ip]} проигрышей подряд"
    def apply(self,client_ip,provider):
        self.router.set_client_wan(client_ip,provider)
        self.client_wan[client_ip]=provider.name
        self.last_switch[client_ip]=time.monotonic(); self.bad_counts[client_ip]=0
