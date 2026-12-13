import uvicorn
from backend.main import app
if __name__ == "__main__":
    import yaml
    from pathlib import Path
    cfg=yaml.safe_load((Path(__file__).resolve().parents[1]/"config.yaml").read_text(encoding="utf-8"))
    uvicorn.run(app,host=cfg["app"].get("host","0.0.0.0"),port=int(cfg["app"].get("port",8080)))
