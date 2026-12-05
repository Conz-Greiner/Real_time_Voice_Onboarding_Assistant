"""Create the SQLite database and seed the three demo profiles.

Usage (from project root):
    .venv-backend/bin/python server/scripts/init_db.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db.database import connect, seed  # noqa: E402
from config import settings  # noqa: E402


async def main() -> None:
    print(f"Initializing database at {settings.db_path} ...")
    db = await connect(settings.db_path)
    await seed(db)
    async with db.execute("SELECT id, full_name, balance, last_order FROM users") as cur:
        for row in await cur.fetchall():
            print(f"  user {row['id']}: {row['full_name']} | ${row['balance']:,.2f} | {row['last_order']}")
    await db.close()
    print("Done.")


if __name__ == "__main__":
    asyncio.run(main())
