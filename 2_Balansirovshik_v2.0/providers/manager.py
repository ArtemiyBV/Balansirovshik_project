from dataclasses import dataclass
from analyzer.metrics import ping_host, measure_throughput
from analyzer.scoring import calculate_score

@dataclass
class ProviderState:
    name: str
    interface: str
    gateway: str
    table: int
    metric: int
    target: str
    metrics: dict
    scores: dict
    online: bool = False

class ProviderManager:
    def __init__(self, providers, scoring_cfg, ping_targets):
        self.providers = providers
        self.scoring_cfg = scoring_cfg
        self.ping_targets = ping_targets

    def test_provider(self, p):
        target = p.get("target") or self.ping_targets[0]
        ping = ping_host(target)

        down, up = measure_throughput(p["interface"], interval=1.0)

        metrics = {
            "ping_ms": ping.avg_ms,
            "jitter_ms": ping.jitter_ms,
            "loss_percent": ping.loss_percent,
            "download_mbps": down,
            "upload_mbps": up,
        }

        scores = calculate_score(metrics, self.scoring_cfg)
        return ProviderState(
            name=p["name"],
            interface=p["interface"],
            gateway=p["gateway"],
            table=int(p["table"]),
            metric=int(p.get("metric", 100)),
            target=target,
            metrics=metrics,
            scores=scores,
            online=ping.loss_percent < 100.0,
        )

    def test_all(self):
        states = []
        for provider in self.providers:
            try:
                states.append(self.test_provider(provider))
            except Exception as exc:
                print(f"[WARN] {provider['name']}: {exc}")
        return states
