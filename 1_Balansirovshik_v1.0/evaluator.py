def clamp(value, low, high):
    return max(low, min(high, value))

def score_connection(data):
    ping_score = clamp(100 - data["ping"] * 1.5, 0, 100)
    jitter_score = clamp(100 - data["jitter"] * 3.0, 0, 100)
    loss_score = clamp(100 - data["loss"] * 10.0, 0, 100)
    speed_score = clamp(
        (data["download"] + data["upload"]) / 4.0, 0, 100
    )

    score = (
        ping_score * 0.40
        + jitter_score * 0.20
        + loss_score * 0.25
        + speed_score * 0.15
    )

    return round(clamp(score, 0, 100), 1)

def evaluate_all(items):
    result = []
    for item in items:
        item = dict(item)
        item["score"] = score_connection(item)
        result.append(item)

    result.sort(key=lambda x: x["score"], reverse=True)
    return result
