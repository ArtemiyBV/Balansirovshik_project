from dataclasses import dataclass
from analyzer.metrics import ping_host, measure_throughput
from analyzer.scoring import calculate_score

@dataclass
class ProviderState:
    name:str; interface:str; gateway:str; table:int; metric:int; target:str; metrics:dict; scores:dict; online:bool=False

class ProviderManager:
    def __init__(self,providers,scoring_cfg): self.providers=providers; self.cfg=scoring_cfg
    def test_provider(self,p):
        targets=p.get("targets") or self.cfg.get("ping_targets") or ["1.1.1.1"]
        ping=None
        for target in targets:
            r=ping_host(target,count=3,interface=p["interface"])
            ping=r
            if r.loss_percent<100: break
        down,up=measure_throughput(p["interface"],0.5)
        metrics={"ping_ms":ping.avg_ms,"jitter_ms":ping.jitter_ms,"loss_percent":ping.loss_percent,"download_mbps":down,"upload_mbps":up}
        return ProviderState(p["name"],p["interface"],p.get("gateway","auto"),int(p["table"]),int(p.get("metric",100)),targets[0],metrics,calculate_score(metrics,self.cfg),ping.loss_percent<100)
    def test_all(self):
        out=[]
        for p in self.providers:
            try: out.append(self.test_provider(p))
            except Exception as e: out.append(ProviderState(p.get("name","WAN"),p.get("interface",""),p.get("gateway",""),int(p.get("table",100)),int(p.get("metric",100)),p.get("target",""),{"ping_ms":None,"jitter_ms":None,"loss_percent":100,"download_mbps":0,"upload_mbps":0},{"score":0},False))
        return out
