
import argparse
import yaml
from pathlib import Path
from backend.main import analyze_once
import asyncio

if __name__ == "__main__":
    p=argparse.ArgumentParser(); p.add_argument("--once",action="store_true"); p.add_argument("--dry-run",action="store_true")
    args=p.parse_args()
    asyncio.run(analyze_once())
