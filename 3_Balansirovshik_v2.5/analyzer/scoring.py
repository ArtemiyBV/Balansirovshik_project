def clamp(value, low=0.0, high=100.0):
    return max(low, min(high, value))

def inverse_score(value, maximum):
    if value is None or maximum <= 0:
        return 0.0
    return clamp(100.0 * (1.0 - value / maximum))

def direct_score(value, maximum):
    if value is None or maximum <= 0:
        return 0.0
    return clamp(100.0 * value / maximum)

def calculate_score(metrics: dict, cfg: dict) -> dict:
    parts = {
        "ping": inverse_score(metrics.get("ping_ms"), float(cfg["max_ping_ms"])),
        "jitter": inverse_score(metrics.get("jitter_ms"), float(cfg["max_jitter_ms"])),
        "loss": inverse_score(metrics.get("loss_percent"), 100.0),
        "download": direct_score(metrics.get("download_mbps"), float(cfg["max_download_mbps"])),
        "upload": direct_score(metrics.get("upload_mbps"), float(cfg["max_upload_mbps"])),
    }
    weights = {k: float(cfg[f"{k}_weight"]) for k in parts}
    total = sum(weights.values())
    if abs(total - 100) > 0.001:
        raise ValueError(f"Сумма весов scoring должна быть 100, сейчас {total}")
    score = sum(parts[k] * weights[k] for k in parts) / 100.0
    return {**{f"{k}_score": v for k, v in parts.items()}, "score": round(score, 2)}
