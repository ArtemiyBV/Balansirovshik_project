import time
class RouteController:
    def __init__(self,router,providers,settings): self.router=router; self.providers=providers; self.settings=settings; self.client_wan={}; self.bad_counts={}; self.last_switch={}
    def available(self,states): return [s for s in states if s.online and float(s.scores.get('score',0))>=float(self.settings.get('minimum_score',30))]
    def best(self,states):
        a=self.available(states); return max(a,key=lambda s:float(s.scores.get('score',0))) if a else None
    def decide(self,ip,states):
        best=self.best(states); cur_name=self.client_wan.get(ip); cur=next((s for s in states if s.name==cur_name),None)
        if best is None:return None,'Нет доступных WAN'
        if cur is None or not cur.online: self.bad_counts[ip]=0; return best,'Текущий WAN недоступен'
        if best.name==cur.name: self.bad_counts[ip]=0; return cur,'Текущий WAN лучший'
        diff=float(best.scores.get('score',0))-float(cur.scores.get('score',0))
        if diff<=0:self.bad_counts[ip]=0; return cur,'Текущий WAN не хуже'
        self.bad_counts[ip]=self.bad_counts.get(ip,0)+1; mode=self.settings.get('switching_mode','both')
        margin_ok=diff>=float(self.settings.get('switch_margin',5)); cycles_ok=self.bad_counts[ip]>=max(1,int(self.settings.get('bad_cycles_before_switch',3)))
        allowed={'margin':margin_ok,'bad_cycles':cycles_ok,'both':margin_ok and cycles_ok}.get(mode,False)
        if not allowed:return cur,f'Ожидание: +{diff:.1f}; проигрыши {self.bad_counts[ip]}'
        if time.monotonic()-self.last_switch.get(ip,0)<float(self.settings.get('switch_cooldown_seconds',15)): return cur,'Cooldown'
        return best,f'Переключение: +{diff:.1f}; проигрыши {self.bad_counts[ip]}'
    def apply(self,ip,provider):
        result=self.router.set_client_wan(ip,provider)
        if self.router.dry_run:return {'applied':False,'dry_run':True,'result':result}
        self.client_wan[ip]=provider['name']; self.last_switch[ip]=time.monotonic(); self.bad_counts[ip]=0
        return {'applied':True,'dry_run':False,'result':result}
