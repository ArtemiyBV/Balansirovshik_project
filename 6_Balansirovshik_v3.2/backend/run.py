

import uvicorn

from backend.main import app, load_config

def main() -> None:
    config = load_config()
    application = config.get("app", {})
    host = str(application.get("host", "0.0.0.0"))
    port = int(application.get("port", 8080))
    uvicorn.run(app, host=host, port=port)

if __name__ == "__main__":
    main()
