def clamp(value):
    return max(0.0,min(100.0,float(value)))

def validate_weights(cfg):
    keys=('ping','jitter','loss','download','upload')
    weights={}
    for key in keys:
        try: value=float(cfg.get(key+'_weight',0))
        except (TypeError,ValueError): raise ValueError('Вес %s должен быть числом'%key)
        if not 0<=value<=100: raise ValueError('Вес %s должен быть от 0 до 100'%key)
        weights[key]=value
    if sum(weights.values())<=0: raise ValueError('Сумма весов должна быть больше нуля')
    return weights

def score_metric(value,max_value):
    if value is None or float(max_value)<=0:return None
    return clamp(100*(1-float(value)/float(max_value)))

def calculate_score(metrics,cfg):
    weights=validate_weights(cfg)
    loss=metrics.get('loss_percent')
    parts={
      'ping':score_metric(metrics.get('ping_ms'),cfg.get('max_ping_ms',100)),
      'jitter':score_metric(metrics.get('jitter_ms'),cfg.get('max_jitter_ms',50)),
      'loss':(100.0 if float(loss)==0 else clamp(100*(1-(max(0,min(100,float(loss)))/100)**0.5))) if loss is not None else None,
      'download':clamp(100*float(metrics['download_mbps'])/float(cfg.get('max_download_mbps',1000))) if metrics.get('download_mbps') is not None and float(cfg.get('max_download_mbps',1000))>0 else None,
      'upload':clamp(100*float(metrics['upload_mbps'])/float(cfg.get('max_upload_mbps',1000))) if metrics.get('upload_mbps') is not None and float(cfg.get('max_upload_mbps',1000))>0 else None,
    }
    available=sum(weights[k] for k,v in parts.items() if v is not None)
    if available<=0:return 0.0,parts
    score=sum(v*weights[k] for k,v in parts.items() if v is not None)/available
    return clamp(score),parts
