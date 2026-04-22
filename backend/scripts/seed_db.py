"""Seed SQLite DB with 2014 WC data. Idempotent."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.data.seed_2014 import seed_all

if __name__ == "__main__":
    seed_all()
    print("✅ Seeded 2014 WC data (NED, ESP + coaches)")
