#!/usr/bin/env python3
"""Copia consistente de SQLite (y de accesos.json) sin detener el servidor.

Conserva las últimas KEEP copias, verifica integridad y cierra las conexiones.
"""

import os
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

KEEP = int(os.environ.get("HORNO_BACKUP_KEEP", "14"))
root = Path(__file__).resolve().parent
data = Path(os.environ.get("HORNO_DATA_DIR", root / "data"))
source = data / "elhorno.sqlite3"
if not source.exists():
    raise SystemExit("No existe la base de datos. Inicia primero el servidor.")

dest = data / "backups"
dest.mkdir(exist_ok=True)
dest.chmod(0o700)
stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
path = dest / f"elhorno-{stamp}.sqlite3"
with closing(sqlite3.connect(source)) as origin, closing(sqlite3.connect(path)) as target:
    origin.backup(target)
    if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        path.unlink()
        raise SystemExit("La copia no pasó integrity_check; se descartó.")
path.chmod(0o600)

keys = data / "accesos.json"
if keys.exists():
    copy = dest / f"accesos-{stamp}.json"
    shutil.copy2(keys, copy)
    copy.chmod(0o600)

for pattern in ("elhorno-*.sqlite3", "accesos-*.json"):
    for old in sorted(dest.glob(pattern))[:-KEEP]:
        old.unlink()
print(path)
