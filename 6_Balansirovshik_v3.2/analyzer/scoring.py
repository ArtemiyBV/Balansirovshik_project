

from __future__ import annotations

WEIGHT_NAMES = ("ping", "jitter", "loss", "download", "upload")

def clamp(value: float) -> float:
    return max(0.0, min(100.0, float(value)))

def validate_weights(config: dict) -> dict[str, float]:
    weights = {}
    for name in WEIGHT_NAMES:
        try:
            value = float(config.get(f"{name}_weight", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Вес {name} должен быть числом") from exc

        if not 0 <= value <= 100:
            raise ValueError(f"Вес {name} должен быть от 0 до 100")
        weights[name] = value

    if sum(weights.values()) <= 0:
        raise ValueError("Сумма весов должна быть больше нуля")

    return weights

def score_metric(value: float | None, maximum: float) -> float | None:
    if value is None or float(maximum) <= 0:
        return None
    return clamp(100 * (1 - float(value) / float(maximum)))

def calculate_score(
    metrics: dict,
    config: dict,
) -> tuple[float, dict[str, float | None]]:
    weights = validate_weights(config)
    loss = metrics.get("loss_percent")

    if loss is None:
        loss_score = None
    elif float(loss) == 0:
        loss_score = 100.0
    else:
        loss_score = clamp(
            100 * (1 - (max(0, min(100, float(loss))) / 100) ** 0.5)
        )

    download = metrics.get("download_mbps")
    max_download = float(config.get("max_download_mbps", 1000))
    download_score = (
        clamp(100 * float(download) / max_download)
        if download is not None and max_download > 0
        else None
    )

    upload = metrics.get("upload_mbps")
    max_upload = float(config.get("max_upload_mbps", 1000))
    upload_score = (
        clamp(100 * float(upload) / max_upload)
        if upload is not None and max_upload > 0
        else None
    )

    parts = {
        "ping": score_metric(
            metrics.get("ping_ms"),
            config.get("max_ping_ms", 100),
        ),
        "jitter": score_metric(
            metrics.get("jitter_ms"),
            config.get("max_jitter_ms", 50),
        ),
        "loss": loss_score,
        "download": download_score,
        "upload": upload_score,
    }

    available_weight = sum(
        weights[name]
        for name, score in parts.items()
        if score is not None
    )
    if available_weight <= 0:
        return 0.0, parts

    weighted_score = sum(
        score * weights[name]
        for name, score in parts.items()
        if score is not None
    ) / available_weight

    return clamp(weighted_score), parts
