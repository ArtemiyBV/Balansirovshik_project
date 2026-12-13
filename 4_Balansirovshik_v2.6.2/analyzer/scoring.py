def clamp(value):
    return max(0.0, min(100.0, float(value)))

def score_metric(value, max_value):
    if value is None or max_value <= 0:
        return None
    return clamp(100.0 * (1.0 - float(value) / float(max_value)))

def calculate_score(metrics, cfg):
    weights = {
        key: max(0.0, float(cfg.get(key + '_weight', 0)))
        for key in ('ping', 'jitter', 'loss', 'download', 'upload')
    }
    parts = {
        'ping': score_metric(metrics.get('ping_ms'), cfg.get('max_ping_ms', 100)),
        'jitter': score_metric(metrics.get('jitter_ms'), cfg.get('max_jitter_ms', 50)),
        'loss': score_metric(metrics.get('loss_percent'), 100),
        'download': (clamp(100.0 * float(metrics['download_mbps']) / float(cfg.get('max_download_mbps', 1000)))
                     if metrics.get('download_mbps') is not None and float(cfg.get('max_download_mbps', 1000)) > 0 else None),
        'upload': (clamp(100.0 * float(metrics['upload_mbps']) / float(cfg.get('max_upload_mbps', 1000)))
                   if metrics.get('upload_mbps') is not None and float(cfg.get('max_upload_mbps', 1000)) > 0 else None),
    }
    available_weight = sum(weights[k] for k, value in parts.items() if value is not None)
    if available_weight <= 0:
        return 0.0, parts
    score = sum(value * weights[key] for key, value in parts.items() if value is not None) / available_weight
    return clamp(score), parts
