"""Pruebas aisladas de asistencia diaria: estados, permisos, requestId, turnos, correcciones y migración."""
import json
import secrets
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import attendance
import core
import database
import staff
import server
from testkit import ADMIN, TZ

core.TURSO_URL = ''  # las pruebas nunca usan la base real de Turso


def local(day, hour, minute, second=0):
    return datetime(2026, 12, day, hour, minute, second, tzinfo=TZ)


class AttendanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        core.DB = Path(self.tmp.name) / 'test.sqlite3'
        database.initialize()
        self.addCleanup(self.tmp.cleanup)

    # -- ayudantes ----------------------------------------------------------- #
    def hire(self, name, role='caja', username=None):
        with core.connect() as db:
            data = dict(action='hire', name=name, role=role)
            if role != 'produccion':
                data |= dict(username=username or name.lower().replace(' ', '.'), password='clave-de-prueba-12')
            staff.staff_action(db, data)
            return db.execute('SELECT id FROM employees WHERE name=?', (name,)).fetchone()[0]

    def actor(self, employee, username, role='caja'):
        return {'role': role, 'label': username, 'employee': employee}

    def shift(self, employee, starts, ends):
        with core.connect() as db:
            staff.staff_action(db, dict(action='shift', employee=employee, starts=starts, ends=ends))

    def at(self, when):
        return patch.object(attendance, 'utcnow', lambda: when.astimezone(timezone.utc))

    def punch(self, actor, kind, when, request_id=None, **extra):
        with self.at(when), core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return attendance.record_punch(db, dict(kind=kind, requestId=request_id or secrets.token_hex(8), **extra), actor)

    def day(self, day_text, now=None):
        with self.at(now or local(9, 12, 0)), core.connect() as db:
            return attendance.attendance_day(db, day_text)

    def correct(self, actor, **data):
        with self.at(local(9, 12, 0)), core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return attendance.correct_attendance(db, data, actor)

    def count(self, table):
        with core.connect() as db:
            return db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]

    # -- jornada y tiempo trabajado ------------------------------------------ #
    def test_day_shift_worked_time_keeps_scheduled_hours(self):
        ana = self.hire('Ana Caja')
        who = self.actor(ana, 'ana.caja')
        self.shift(ana, '2026-12-07T08:00', '2026-12-07T16:00')
        for kind, hour, minute in [('in', 8, 3), ('break_start', 12, 0), ('break_end', 12, 30), ('out', 16, 7)]:
            self.punch(who, kind, local(7, hour, minute))
        row = self.day('2026-12-07')['rows'][0]
        self.assertEqual((row['workedSeconds'], row['breakSeconds']), (7 * 3600 + 34 * 60, 30 * 60))
        self.assertEqual(row['shift'], {'id': row['shift']['id'], 'starts': '2026-12-07T08:00', 'ends': '2026-12-07T16:00'})
        self.assertEqual((row['entry'], row['exit']), ('2026-12-07T08:03:00-06:00', '2026-12-07T16:07:00-06:00'))
        self.assertEqual(row['flags'], [])

    def test_night_shift_is_one_journey_on_the_day_it_started(self):
        luis = self.hire('Luis Noche', 'produccion')
        self.shift(luis, '2026-12-07T22:00', '2026-12-08T06:00')
        for kind, when in [('in', local(7, 22, 0)), ('break_start', local(8, 2, 0)),
                           ('break_end', local(8, 2, 20)), ('out', local(8, 6, 0))]:
            self.punch(ADMIN, kind, when, employee=luis)
        started = self.day('2026-12-07')
        self.assertEqual(len(started['rows']), 1)
        self.assertEqual((started['rows'][0]['workedSeconds'], started['rows'][0]['shift']['starts']),
                         (7 * 3600 + 40 * 60, '2026-12-07T22:00'))
        self.assertEqual(self.day('2026-12-08')['rows'], [])

    def test_open_journey_is_pending_and_stays_visible_later(self):
        ana = self.hire('Ana Caja')
        self.shift(ana, '2026-12-07T08:00', '2026-12-07T16:00')
        self.punch(self.actor(ana, 'ana.caja'), 'in', local(7, 8, 0))
        row = self.day('2026-12-07')['rows'][0]
        self.assertEqual((row['open'], row['workedSeconds'], row['exit']), (True, None, None))
        self.assertIn('open', row['flags'])
        later = self.day('2026-12-09')
        self.assertEqual(later['rows'], [])
        self.assertEqual([r['employee']['name'] for r in later['review']], ['Ana Caja'])

    def test_open_journey_is_not_linked_to_a_shift_that_has_not_started(self):
        ana = self.hire('Ana Caja')
        self.shift(ana, '2026-12-08T08:00', '2026-12-08T16:00')    # solo tiene turno mañana
        self.punch(self.actor(ana, 'ana.caja'), 'in', local(7, 20, 0))
        today = self.day('2026-12-07', now=local(7, 20, 30))
        self.assertEqual([r['employee']['name'] for r in today['rows']], ['Ana Caja'])
        self.assertEqual(today['rows'][0]['flags'], ['open', 'no_shift'])
        tomorrow = self.day('2026-12-08', now=local(7, 20, 30))['rows']    # su turno sigue ahí, pero sin la jornada de hoy
        self.assertEqual([r['entry'] for r in tomorrow], [None])

    def test_journey_without_shift_is_marked_for_review(self):
        ana = self.hire('Ana Caja')
        who = self.actor(ana, 'ana.caja')
        self.punch(who, 'in', local(7, 8, 0))
        self.punch(who, 'out', local(7, 9, 0))
        view = self.day('2026-12-07')
        self.assertEqual(view['rows'][0]['flags'], ['no_shift'])
        self.assertEqual(len(view['review']), 1)

    def test_journey_links_to_the_overlapping_shift_that_starts_closest(self):
        ana = self.hire('Ana Caja')
        self.shift(ana, '2026-12-07T08:00', '2026-12-07T12:00')
        self.shift(ana, '2026-12-07T12:00', '2026-12-07T16:00')
        who = self.actor(ana, 'ana.caja')
        self.punch(who, 'in', local(7, 11, 30))
        self.punch(who, 'out', local(7, 14, 0))
        rows = self.day('2026-12-07')['rows']
        self.assertEqual([r['shift']['starts'] for r in rows if r['entry']], ['2026-12-07T12:00'])
        self.assertEqual([r['shift']['starts'] for r in rows if not r['entry']], ['2026-12-07T08:00'])

    # -- reglas de estado ---------------------------------------------------- #
    def test_state_rules_reject_with_clear_messages_and_change_nothing(self):
        ana = self.hire('Ana Caja')
        who = self.actor(ana, 'ana.caja')
        for kind, message in [('break_start', 'entrada primero'), ('break_end', 'entrada primero'), ('out', 'entrada primero')]:
            with self.assertRaisesRegex(core.Invalid, message):
                self.punch(who, kind, local(7, 8, 0))
        self.punch(who, 'in', local(7, 8, 0))
        with self.assertRaisesRegex(core.Invalid, 'jornada abierta'):
            self.punch(who, 'in', local(7, 8, 5))
        with self.assertRaisesRegex(core.Invalid, 'No hay un descanso abierto'):
            self.punch(who, 'break_end', local(7, 8, 5))
        self.punch(who, 'break_start', local(7, 10, 0))
        with self.assertRaisesRegex(core.Invalid, 'Termina el descanso'):
            self.punch(who, 'out', local(7, 10, 5))
        with self.assertRaisesRegex(core.Invalid, 'ya está iniciado'):
            self.punch(who, 'break_start', local(7, 10, 5))
        self.assertEqual(self.count('attendance_events'), 2)
        self.punch(who, 'break_end', local(7, 10, 15))
        self.punch(who, 'break_start', local(7, 12, 0))  # puede haber varios descansos
        self.punch(who, 'break_end', local(7, 12, 30))
        self.punch(who, 'out', local(7, 16, 0))
        self.assertEqual(self.day('2026-12-07')['rows'][0]['breakSeconds'], 45 * 60)

    def test_status_reports_state_last_confirmed_movement_and_next_action(self):
        ana = self.hire('Ana Caja')
        who = self.actor(ana, 'ana.caja')
        with core.connect() as db:
            self.assertEqual((first := attendance.attendance_status(db, ana))['next'], ['in'])
            self.assertIsNone(first['last'])
        result = self.punch(who, 'in', local(7, 8, 3, 27))
        self.assertEqual((result['state'], result['next']), ('working', ['break_start', 'out']))
        self.assertEqual(result['last']['local'], '2026-12-07T08:03:27-06:00')
        self.assertEqual(self.punch(who, 'break_start', local(7, 10, 0))['next'], ['break_end'])

    # -- requestId ----------------------------------------------------------- #
    def test_same_request_id_returns_original_movement_without_duplicating(self):
        ana, luis = self.hire('Ana Caja'), self.hire('Luis Caja')
        who = self.actor(ana, 'ana.caja')
        first = self.punch(who, 'in', local(7, 8, 0), 'solicitud-estable-1')
        retry = self.punch(who, 'in', local(7, 8, 9), 'solicitud-estable-1')
        self.assertEqual((first['replayed'], retry['replayed']), (False, True))
        self.assertEqual(retry['movement'], first['movement'])
        self.assertEqual(retry['movement']['local'], '2026-12-07T08:00:00-06:00')
        self.assertEqual(self.count('attendance_events'), 1)
        with self.assertRaisesRegex(core.Invalid, 'ya se usó'):
            self.punch(who, 'out', local(7, 8, 9), 'solicitud-estable-1')
        with self.assertRaisesRegex(core.Invalid, 'ya se usó'):
            self.punch(self.actor(luis, 'luis.caja'), 'in', local(7, 8, 9), 'solicitud-estable-1')
        with self.assertRaisesRegex(core.Invalid, 'identificador'):
            self.punch(who, 'out', local(7, 9, 0), 'corto')
        self.assertEqual(self.count('attendance_events'), 1)

    def test_two_movements_in_the_same_second_keep_their_order(self):
        ana = self.hire('Ana Caja')
        who = self.actor(ana, 'ana.caja')
        self.punch(who, 'in', local(7, 8, 0))
        self.assertEqual(self.punch(who, 'break_start', local(7, 8, 0))['state'], 'break')
        with self.assertRaisesRegex(core.Invalid, 'posterior a esta hora'):
            self.punch(who, 'break_end', local(7, 7, 59))

    # -- hora del servidor y hora manual ------------------------------------- #
    def test_employee_device_time_is_discarded_and_only_admin_writes_times(self):
        ana, luis = self.hire('Ana Caja'), self.hire('Luis Producción', 'produccion')
        sent = '2000-01-01T00:00'
        stored = self.punch(self.actor(ana, 'ana.caja'), 'in', local(7, 8, 3, 12), at=sent)['movement']
        self.assertEqual(stored['local'], '2026-12-07T08:03:12-06:00')
        manual = self.punch(ADMIN, 'in', local(7, 9, 0), employee=luis, at='2026-12-07T07:45')['movement']
        self.assertEqual(manual['local'], '2026-12-07T07:45:00-06:00')
        self.assertEqual(manual['at'], '2026-12-07T13:45:00+00:00')
        with self.assertRaisesRegex(core.Invalid, 'futuro'):
            self.punch(ADMIN, 'break_start', local(7, 9, 0), employee=luis, at='2026-12-07T10:00')
        with self.assertRaisesRegex(core.Invalid, 'posterior a esta hora'):
            self.punch(ADMIN, 'break_start', local(7, 9, 0), employee=luis, at='2026-12-07T07:00')
        with core.connect() as db:
            rows = db.execute('SELECT employee_id,manual,captured_by,captured_by_employee FROM attendance_events ORDER BY id').fetchall()
        self.assertEqual(rows, [(ana, 0, 'ana.caja', ana), (luis, 1, 'admin', None)])

    def test_production_without_account_is_recorded_by_admin_with_both_identities(self):
        luis = self.hire('Luis Producción', 'produccion')
        boss = self.hire('Jefa Admin', 'admin')
        self.punch(self.actor(boss, 'jefa.admin', 'admin'), 'in', local(7, 6, 0), employee=luis)
        with core.connect() as db:
            self.assertEqual(db.execute('SELECT employee_id,captured_by,captured_by_employee FROM attendance_events').fetchone(),
                             (luis, 'jefa.admin', boss))

    # -- correcciones -------------------------------------------------------- #
    def test_correction_requires_reason_keeps_original_and_records_who_and_when(self):
        ana = self.hire('Ana Caja')
        who = self.actor(ana, 'ana.caja')
        self.punch(who, 'in', local(7, 8, 3))
        out = self.punch(who, 'out', local(7, 16, 7))['movement']
        with self.assertRaisesRegex(core.Invalid, 'motivo'):
            self.correct(ADMIN, event=out['id'], at='2026-12-07T16:00', reason=' ')
        with self.assertRaises(core.Invalid):
            self.correct(ADMIN, event=out['id'], at='2026-12-07T07:00', reason='Antes de la entrada')
        with self.assertRaises(core.Forbidden):
            self.correct(self.actor(ana, 'ana.caja'), event=out['id'], at='2026-12-07T16:00', reason='Me quedé más')
        self.assertEqual(self.count('attendance_corrections'), 0)
        boss = self.actor(self.hire('Jefa Admin', 'admin'), 'jefa.admin', 'admin')
        status = self.correct(boss, event=out['id'], at='2026-12-07T15:30', reason='Salió antes; olvidó checar')
        self.assertEqual(status['last']['local'], '2026-12-07T15:30:00-06:00')
        with core.connect() as db:
            self.assertEqual(db.execute('SELECT at FROM attendance_events WHERE id=?', (out['id'],)).fetchone()[0], out['at'])
            correction = db.execute('SELECT old_at,new_at,reason,corrected_by,corrected_at FROM attendance_corrections').fetchone()
        self.assertEqual(correction, (out['at'], '2026-12-07T21:30:00+00:00', 'Salió antes; olvidó checar',
                                      'jefa.admin', '2026-12-09T18:00:00+00:00'))
        row = self.day('2026-12-07')['rows'][0]
        self.assertIn('corrected', row['flags'])
        self.assertEqual(row['workedSeconds'], 7 * 3600 + 27 * 60)
        detail = row['events'][-1]
        self.assertEqual((detail['originalLocal'], detail['corrections'][0]['reason']),
                         ('2026-12-07T16:07:00-06:00', 'Salió antes; olvidó checar'))

    def test_forgotten_exit_is_visible_then_closed_by_admin_without_losing_history(self):
        ana = self.hire('Ana Caja')
        who = self.actor(ana, 'ana.caja')
        self.punch(who, 'in', local(7, 8, 0))
        self.assertTrue(self.day('2026-12-08', now=local(8, 9, 0))['review'][0]['open'])
        with self.assertRaisesRegex(core.Invalid, 'jornada abierta'):
            self.punch(who, 'in', local(8, 8, 0))
        self.punch(ADMIN, 'out', local(8, 9, 0), employee=ana, at='2026-12-07T16:00')
        self.punch(who, 'in', local(8, 9, 30))
        self.assertEqual(self.count('attendance_events'), 3)

    def test_original_records_cannot_be_rewritten_or_deleted(self):
        ana = self.hire('Ana Caja')
        event = self.punch(self.actor(ana, 'ana.caja'), 'in', local(7, 8, 0))['movement']
        self.correct(ADMIN, event=event['id'], at='2026-12-07T07:55', reason='Llegó antes')
        with core.connect() as db:
            for statement in ('UPDATE attendance_events SET at=at', 'DELETE FROM attendance_events',
                              'UPDATE attendance_corrections SET reason=reason', 'DELETE FROM attendance_corrections'):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

    # -- permisos por HTTP --------------------------------------------------- #
    def test_http_permissions_each_person_only_sees_and_changes_their_own_attendance(self):
        http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        base = f'http://127.0.0.1:{http.server_port}'
        admin, ana, luis, shared, anonymous = [build_opener(HTTPCookieProcessor()) for _ in range(5)]

        def call(client, path, payload=None):
            data = json.dumps(payload).encode() if payload is not None else None
            try:
                with client.open(Request(base + '/api/' + path, data=data, headers={'Content-Type': 'application/json'})) as r:
                    return r.status, json.load(r)
            except HTTPError as error:
                with error:
                    return error.code, json.load(error)

        self.assertEqual(call(admin, 'login', dict(role='admin', password=core.CREDENTIALS['admin']))[0], 200)
        ids = {}
        for name, username in [('Ana Caja', 'ana.http'), ('Luis Caja', 'luis.http')]:
            hired = call(admin, 'staff', dict(action='hire', name=name, role='caja', username=username, password='clave-de-prueba-12'))[1]
            ids[username] = next(e['id'] for e in hired['employees'] if e['username'] == username)
            self.assertEqual(call({'ana.http': ana, 'luis.http': luis}[username], 'login',
                                  dict(role=username, password='clave-de-prueba-12'))[0], 200)
        call(shared, 'login', dict(role='caja', password=core.CREDENTIALS['caja']))
        ana_id, luis_id = ids['ana.http'], ids['luis.http']

        with self.at(local(7, 8, 3)):
            status, body = call(ana, 'attendance', dict(action='punch', kind='in', requestId='http-ana-0001', at='2001-01-01T00:00'))
            self.assertEqual((status, body['movement']['local']), (200, '2026-12-07T08:03:00-06:00'))
            self.assertEqual(call(luis, 'attendance', dict(action='punch', kind='in', requestId='http-luis-001'))[0], 200)
            self.assertEqual(call(ana, 'attendance')[1]['employee']['id'], ana_id)
            self.assertEqual(call(ana, f'attendance?employee={ana_id}')[0], 200)
            for client, path, payload in [
                (ana, f'attendance?employee={luis_id}', None),
                (ana, 'attendance', dict(action='punch', kind='out', requestId='http-ana-0002', employee=luis_id)),
                (ana, 'attendance', dict(action='correct', event=1, at='2026-12-07T07:00', reason='Intento ajeno')),
                (ana, 'attendance/day?date=2026-12-07', None),
            ]:
                with self.subTest(path=path, payload=payload):
                    self.assertEqual(call(client, path, payload)[0], 403)
            self.assertEqual(call(shared, 'attendance', dict(action='punch', kind='in', requestId='http-shared-01'))[0], 400)
            self.assertEqual(call(anonymous, 'attendance')[0], 401)
            self.assertEqual(call(anonymous, 'attendance', dict(action='punch', kind='in', requestId='http-anon-0001'))[0], 401)
            status, body = call(admin, 'attendance/day?date=2026-12-07')
            self.assertEqual((status, sorted(r['employee']['name'] for r in body['rows'])), (200, ['Ana Caja', 'Luis Caja']))
            self.assertEqual(call(admin, f'attendance?employee={luis_id}')[1]['state'], 'working')
        self.assertEqual(self.count('attendance_events'), 2)

    # -- migración ----------------------------------------------------------- #
    def table_columns(self, db, table):
        return db.execute(f'PRAGMA table_info({table})').fetchall()

    def test_migration_adds_only_new_tables_and_keeps_existing_staff_data(self):
        legacy = Path(self.tmp.name) / 'legacy.sqlite3'
        old_schema = database.SCHEMA.split('-- Asistencia diaria')[0]
        with sqlite3.connect(legacy) as db:
            db.executescript(old_schema)
            db.execute("INSERT INTO employees(id,name,role,username) VALUES(1,'Ana Caja','caja','ana.caja'),(2,'Luis Producción','produccion',NULL)")
            db.execute("INSERT INTO shifts(employee_id,starts,ends) VALUES(2,'2026-12-07T22:00','2026-12-08T06:00')")
            db.execute("INSERT INTO payroll(employee_id,starts,ends,gross_cents,deductions_cents,paid_at) VALUES(1,'2026-12-01','2026-12-07',100005,20004,'2026-12-08T09:00:00')")
            before = {t: self.table_columns(db, t) for t in ('employees', 'shifts', 'payroll')}
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'attendance%'").fetchone()[0], 0)
        core.DB = legacy
        database.initialize()
        database.initialize()  # idempotente
        with core.connect() as db:
            self.assertEqual(before, {t: self.table_columns(db, t) for t in before})
            records = staff.staff_records(db)
            self.assertEqual([e['name'] for e in records['employees']], ['Ana Caja', 'Luis Producción'])
            self.assertEqual((records['shifts'][0]['starts'], records['shifts'][0]['ends']), ('2026-12-07T22:00', '2026-12-08T06:00'))
            self.assertEqual((records['payroll'][0]['gross_cents'], records['payroll'][0]['deductions_cents'],
                              records['payroll'][0]['paid_at']), (100005, 20004, '2026-12-08T09:00:00'))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM attendance_events').fetchone()[0], 0)
        self.punch(ADMIN, 'in', local(7, 22, 0), employee=2)
        self.punch(ADMIN, 'out', local(8, 6, 0), employee=2)
        row = self.day('2026-12-07')['rows'][0]
        self.assertEqual((row['employee']['name'], row['workedSeconds'], row['shift']['starts']),
                         ('Luis Producción', 8 * 3600, '2026-12-07T22:00'))
        with core.connect() as db:
            self.assertEqual(staff.staff_records(db)['payroll'][0]['gross_cents'], 100005)

    def test_fresh_database_has_attendance_tables(self):
        with core.connect() as db:
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual({'attendance_events', 'attendance_corrections', 'employees', 'shifts', 'payroll'}, names)


if __name__ == '__main__':
    unittest.main(verbosity=2)
