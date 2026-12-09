"""Conexión a Turso (libSQL remoto) con la parte de la interfaz de sqlite3 que usa la app.

Se activa con TURSO_DATABASE_URL y TURSO_AUTH_TOKEN (ver core.connect). Necesita `pip install libsql`.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

import libsql


def _error(error: ValueError) -> sqlite3.Error:
    """libsql reporta todo como ValueError; se traduce para que el servidor distinga
    una regla de la base (IntegrityError) de una falla de conexión (500, resultado incierto)."""
    text = str(error)
    inner = re.search(r'message: "SQLite error: (.*?)", code', text)
    kind = sqlite3.IntegrityError if 'code: "SQLITE_CONSTRAINT' in text else sqlite3.OperationalError
    return kind(inner.group(1) if inner else text)


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except ValueError as error:
        raise _error(error) from error


class Row(tuple):
    """Fila que se lee por posición o por nombre, como sqlite3.Row."""

    names: tuple[str, ...]

    def __new__(cls, values: tuple, names: tuple[str, ...]) -> Row:
        row = super().__new__(cls, values)
        row.names = names
        return row

    def __getitem__(self, key: Any) -> Any:
        return super().__getitem__(self.names.index(key) if isinstance(key, str) else key)

    def keys(self) -> list[str]:
        return list(self.names)


class Cursor:
    def __init__(self, cursor: Any, rows: bool) -> None:
        self._cursor, self._rows = cursor, rows

    def _row(self, values: Any) -> Any:
        if values is None or not self._rows:
            return values
        return Row(values, tuple(d[0] for d in self._cursor.description))

    def fetchone(self) -> Any:
        return self._row(_call(self._cursor.fetchone))

    def fetchall(self) -> list[Any]:
        return [self._row(values) for values in _call(self._cursor.fetchall)]

    def __iter__(self) -> Any:
        return iter(self.fetchall())

    @property
    def lastrowid(self) -> int | None:
        return self._cursor.lastrowid

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount


class Connection:
    """Autocommit: las operaciones atómicas abren BEGIN IMMEDIATE, como en server.py.
    Al salir de `with` confirma o deshace la transacción abierta y cierra, igual que ClosingConnection."""

    def __init__(self, raw: Any) -> None:
        self._raw = raw
        self.row_factory: Any = None  # cualquier valor (sqlite3.Row) devuelve filas con nombre

    def execute(self, sql: str, params: Any = ()) -> Cursor:
        return Cursor(_call(self._raw.execute, sql, tuple(params)), self.row_factory is not None)

    def executemany(self, sql: str, rows: Any) -> Cursor:
        return Cursor(_call(self._raw.executemany, sql, [tuple(r) for r in rows]), False)

    def executescript(self, script: str) -> None:
        _call(self._raw.executescript, script)

    def commit(self) -> None:
        if self._raw.in_transaction:
            _call(self._raw.execute, "COMMIT")

    def rollback(self) -> None:
        if self._raw.in_transaction:
            _call(self._raw.execute, "ROLLBACK")

    def close(self) -> None:
        self._raw.close()

    def __enter__(self) -> Connection:
        return self

    def __exit__(self, kind: Any, *rest: Any) -> None:
        try:
            self.rollback() if kind else self.commit()
        finally:
            self.close()


def connect(url: str, token: str) -> Connection:
    return Connection(_call(libsql.connect, url, auth_token=token, isolation_level=None))
