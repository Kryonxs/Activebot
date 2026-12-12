"""Consistent SQLite backups without blocking the bot's event loop."""
import os, sqlite3
from datetime import datetime, timezone
from pathlib import Path

def backup_database(source, destination, keep=7):
    folder=Path(destination); folder.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y-%m-%d-%H%M%S-%f')
    target=folder/f'activebot-{stamp}.sqlite3'
    src=sqlite3.connect(str(source)); dst=sqlite3.connect(str(target))
    try: src.backup(dst)
    finally: dst.close(); src.close()
    backups=sorted(folder.glob('activebot-*.sqlite3'),reverse=True)
    for file in backups[keep:]: file.unlink()
    return target
