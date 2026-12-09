#!/usr/bin/env python3
"""Copia consistente de SQLite o de Turso (y de accesos.json) sin detener el servidor.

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
turso_url = os.environ.get("TURSO_DATABASE_URL")
if not turso_url and not source.exists():
    raise SystemExit("No existe la base de datos. Inicia primero el servidor.")

dest = data / "backups"
dest.mkdir(exist_ok=True)
dest.chmod(0o700)
stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
path = dest / f"elhorno-{stamp}.sqlite3"


def export_turso(target: sqlite3.Connection) -> None:
    """La base vive en Turso: se copian esquema y filas a un archivo SQLite local."""
    import turso

    with turso.connect(turso_url, os.environ.get("TURSO_AUTH_TOKEN", "")) as origin:
        schema = origin.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'").fetchall()
        tables = [name for kind, name, _ in schema if kind == "table"]
        for kind, _, sql in schema:
            if kind == "table":
                target.execute(sql)
        for name in tables:
            rows = origin.execute(f'SELECT * FROM "{name}"').fetchall()
            if rows:
                target.executemany(f'INSERT INTO "{name}" VALUES({",".join("?" * len(rows[0]))})', rows)
        if target.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
            target.execute("DELETE FROM sqlite_sequence")  # contadores AUTOINCREMENT tal como están en Turso
            target.executemany("INSERT INTO sqlite_sequence VALUES(?,?)",
                               origin.execute("SELECT name, seq FROM sqlite_sequence").fetchall())
        for kind, _, sql in schema:
            if kind != "table":  # índices y triggers después de los datos
                target.execute(sql)
        target.commit()


try:
    with closing(sqlite3.connect(path)) as target:
        if turso_url:
            export_turso(target)
        else:
            with closing(sqlite3.connect(source)) as origin:
                origin.backup(target)
        if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("La copia no pasó integrity_check; se descartó.")
except BaseException:
    path.unlink(missing_ok=True)  # una copia a medias no debe contar como respaldo
    raise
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
