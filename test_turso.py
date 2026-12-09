"""Pruebas de la conexión a Turso contra un servidor libSQL LOCAL (`turso dev --port 8090`).

Se omiten sin `pip install libsql` y sin TURSO_TEST_URL=http://127.0.0.1:8090.
Solo aceptan 127.0.0.1/localhost: cada prueba vacía esa base.
"""
import contextlib
import copy
import importlib.util
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core

URL = os.environ.get('TURSO_TEST_URL', '')
LOCAL = URL.startswith(('http://127.0.0.1:', 'http://localhost:'))


@unittest.skipUnless(LOCAL and importlib.util.find_spec('libsql'), 'requiere libsql y TURSO_TEST_URL=http://127.0.0.1:PUERTO')
class TursoTests(unittest.TestCase):
    def setUp(self):
        import turso
        self.turso = turso
        with turso.connect(URL, '') as db:  # base local desechable
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
                db.execute(f'DROP TRIGGER "{name}"')
            tables = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
            while tables:  # libSQL siempre exige llaves foráneas: caen primero las tablas hijas
                for name in list(tables):
                    with contextlib.suppress(sqlite3.IntegrityError):
                        db.execute(f'DROP TABLE "{name}"')
                        tables.remove(name)
        patcher = patch.object(core, 'TURSO_URL', URL)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_rows_errors_and_transactions_behave_like_sqlite3(self):
        with core.connect() as db:
            db.executescript("CREATE TABLE k(id INTEGER PRIMARY KEY, n TEXT UNIQUE);"
                             "CREATE TRIGGER k_keep BEFORE UPDATE ON k BEGIN SELECT RAISE(ABORT,'Este registro no se modifica.'); END;")
            self.assertEqual(db.execute("INSERT INTO k(n) VALUES('a')").lastrowid, 1)
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT id, n FROM k').fetchone()
            self.assertEqual((row['n'], row[0], dict(row)), ('a', 1, {'id': 1, 'n': 'a'}))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO k(n) VALUES('a')")
            with self.assertRaisesRegex(sqlite3.IntegrityError, r'^Este registro no se modifica\.$'):
                db.execute("UPDATE k SET n='b'")
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('SELECT * FROM nope')
        with self.assertRaises(RuntimeError), core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("INSERT INTO k(n) VALUES('perdido')")
            raise RuntimeError
        with core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("INSERT INTO k(n) VALUES('guardado')")
        with core.connect() as db:
            self.assertEqual([n for (n,) in db.execute('SELECT n FROM k ORDER BY id')], ['a', 'guardado'])

    def test_unreachable_server_is_a_database_error_not_bad_input(self):
        # server.py responde 400 a ValueError; sin conexión el resultado es incierto y debe ser 500.
        with self.assertRaises(sqlite3.OperationalError):
            self.turso.connect('http://127.0.0.1:1', '').execute('SELECT 1')

    def test_app_initializes_changes_stock_and_backs_up_on_turso(self):
        import database
        import orders
        database.initialize()
        database.initialize()  # idempotente: no vuelve a sembrar
        with core.LOCK, core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            s = database.read(db)
            before = copy.deepcopy(s)
            stock = s['products'][0]['s']
            orders.action(s, dict(action='stock', id=s['products'][0]['id'], delta=5), 'admin', None)
            database.write(db, s, before)
        with core.connect() as db:
            s = database.read(db)
            payload = db.execute('SELECT payload FROM products WHERE id=?', (s['products'][0]['id'],)).fetchone()[0]
            schema = db.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
            self.assertEqual(db.execute('SELECT count(*) FROM meta').fetchone()[0], 1)
        self.assertEqual(s['products'][0]['s'], stock + 5)
        with tempfile.TemporaryDirectory() as data:
            env = dict(os.environ, HORNO_DATA_DIR=data, TURSO_DATABASE_URL=URL, TURSO_AUTH_TOKEN='')
            out = subprocess.run([sys.executable, 'backup.py'], cwd=Path(__file__).parent, env=env,
                                 capture_output=True, text=True, check=True).stdout.strip()
            with sqlite3.connect(out) as backup:
                self.assertEqual(backup.execute('SELECT payload FROM products WHERE id=?',
                                                (s['products'][0]['id'],)).fetchone()[0], payload)
                self.assertEqual(backup.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                                                "ORDER BY name").fetchall(), schema)  # tablas, índices y triggers


if __name__ == '__main__':
    unittest.main()
