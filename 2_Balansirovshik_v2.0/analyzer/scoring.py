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
    ping = inverse_score(metrics.get("ping_ms"), cfg["max_ping_ms"])
    jitter = inverse_score(metrics.get("jitter_ms"), cfg["max_jitter_ms"])
    loss = inverse_score(metrics.get("loss_percent"), 100.0)
    download = direct_score(metrics.get("download_mbps"), cfg["max_download_mbps"])
    upload = direct_score(metrics.get("upload_mbps"), cfg["max_upload_mbps"])

    weights = {
        "ping": cfg["ping_weight"],
        "jitter": cfg["jitter_weight"],
        "loss": cfg["loss_weight"],
        "download": cfg["download_weight"],
        "upload": cfg["upload_weight"],
    }

    total_weight = sum(weights.values())
    if abs(total_weight - 100.0) > 0.001:
        raise ValueError(f"Сумма весов должна быть 100, сейчас {total_weight}")

    score = (
        ping * weights["ping"]
        + jitter * weights["jitter"]
        + loss * weights["loss"]
        + download * weights["download"]
        + upload * weights["upload"]
    ) / 100.0

    return {
        "ping_score": ping,
        "jitter_score": jitter,
        "loss_score": loss,
        "download_score": download,
        "upload_score": upload,
        "score": score,
    }
