"""Pruebas aisladas de prenómina: tarifa con vigencia, permisos, comisión por entrega sin duplicar y desglose aprobado."""
import json
import secrets
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import attendance
import core
import database
import prepayroll
import staff
from testkit import ADMIN, TZ, ms

core.TURSO_URL = ''  # las pruebas nunca usan la base real de Turso

CAJA = {'role': 'caja', 'label': 'ana', 'employee': 1}


class PrepayrollTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        core.DB = Path(self.tmp.name) / 'test.sqlite3'
        database.initialize()
        self.addCleanup(self.tmp.cleanup)
        self.rider = self.hire('Rita Reparto', 'repartidor', 'rita.reparto')
        self.rate(self.rider, '120.00', '2026-12-01')
        # Jornada diurna 08:03–16:07 con descanso 12:00–12:30 = 7 h 34 min trabajados
        self.shift(self.rider, '2026-12-02T08:00', '2026-12-02T16:00')
        self.shift(self.rider, '2026-12-03T08:00', '2026-12-03T16:00')
        for kind, day, hour, minute in [('in', 2, 8, 3), ('break_start', 2, 12, 0), ('break_end', 2, 12, 30), ('out', 2, 16, 7)]:
            self.punch(kind, datetime(2026, 12, day, hour, minute, tzinfo=TZ))

    # -- ayudantes ----------------------------------------------------------- #
    def hire(self, name, role, username):
        with core.connect() as db:
            staff.staff_action(db, dict(action='hire', name=name, role=role, username=username, password='clave-de-prueba-12'))
            return db.execute('SELECT id FROM employees WHERE name=?', (name,)).fetchone()[0]

    def shift(self, employee, starts, ends):
        with core.connect() as db:
            staff.staff_action(db, dict(action='shift', employee=employee, starts=starts, ends=ends))

    def punch(self, kind, when, employee=None):
        who = {'role': 'repartidor', 'label': 'rita.reparto', 'employee': employee or self.rider}
        with patch.object(attendance, 'utcnow', lambda: when.astimezone(timezone.utc)), core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            attendance.record_punch(db, dict(kind=kind, requestId=secrets.token_hex(8)), who)

    def act(self, actor=ADMIN, **data):
        with core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return prepayroll.prepayroll_action(db, data, actor)

    def rate(self, employee, hourly, since):
        return self.act(action='rate', employee=employee, hourly=float(hourly), **{'from': since})

    def leave(self, day, paid, reason='Trámite personal'):
        return self.act(action='absence', employee=self.rider, day=day, paid=paid, reason=reason)

    def delivery(self, order_id, day, pay=35.0, driver='rita.reparto', demo=False):
        o = dict(id=order_id, type='delivery', status='done', driver=driver, driverPay=pay, completedAt=ms(day), at=ms(day), demo=demo)
        with core.connect() as db:
            db.execute('INSERT INTO orders VALUES(?,?)', (order_id, json.dumps(o)))

    def view(self, starts='2026-12-01', ends='2026-12-07', **extra):
        with core.connect() as db:
            return prepayroll.prepayroll_view(db, dict(employee=self.rider, starts=starts, ends=ends, **extra))

    def test_approving_with_an_id_that_breaks_the_shared_rule_is_refused(self):
        for bad in ('corto', 'con espacios 123'):
            with self.assertRaisesRegex(core.Invalid, 'identificador'):
                self.approve(request_id=bad, starts='2026-12-01', ends='2026-12-07')

    def approve(self, request_id=None, digest=..., include=None, **period):
        window = {'starts': '2026-12-01', 'ends': '2026-12-07'} | period
        extra = {'include': include} if include is not None else {}
        if digest is ...:    # como la pantalla: primero calcula el periodo y luego aprueba lo que vio
            digest = self.view(window['starts'], window['ends'], **extra)['digest']
        return self.act(action='approve', employee=self.rider, requestId=request_id or secrets.token_hex(8), digest=digest, **window, **extra)

    # -- caso de aceptación --------------------------------------------------- #
    def test_period_with_known_rate_one_leave_and_one_delivery_explains_each_amount(self):
        self.leave('2026-12-03', True)
        self.delivery('EH-9001', 4)
        view = self.view()
        by_kind = {x['kind']: x for x in view['lines']}
        self.assertEqual(by_kind['worked']['seconds'], 7 * 3600 + 34 * 60)
        self.assertEqual(by_kind['worked']['rateCents'], 12000)
        self.assertEqual(by_kind['worked']['amountCents'], 90800)       # 27 240 s × $120.00/h
        self.assertEqual(by_kind['leave_paid']['seconds'], 8 * 3600)    # horas del turno programado
        self.assertEqual(by_kind['leave_paid']['amountCents'], 96000)
        self.assertEqual(by_kind['delivery']['amountCents'], 3500)
        self.assertEqual(view['totalCents'], 90800 + 96000 + 3500)
        self.assertEqual(view['blockers'], [])

    def test_unpaid_leave_is_shown_with_zero_amount(self):
        self.leave('2026-12-03', False)
        line = next(x for x in self.view()['lines'] if x['kind'] == 'leave_unpaid')
        self.assertEqual((line['amountCents'], line['reason']), (0, 'Trámite personal'))

    def test_money_rounding_is_half_up_per_line_without_float(self):
        self.assertEqual(prepayroll.pay_cents(10000, 1), 3)    # 2.777… centavos → 3
        self.assertEqual(prepayroll.pay_cents(10000, 1296), 3600)
        self.assertEqual(prepayroll.pay_cents(1, 1800), 1)      # 0.5 centavo → 1

    # -- tarifa con vigencia ---------------------------------------------------- #
    def test_rate_applies_from_its_effective_date_and_the_latest_one_wins(self):
        self.rate(self.rider, '150.00', '2026-12-03')
        self.shift(self.rider, '2026-12-04T08:00', '2026-12-04T16:00')
        for kind, hour in [('in', 8), ('out', 16)]:
            self.punch(kind, datetime(2026, 12, 4, hour, 0, tzinfo=TZ))
        worked = {x['day']: x for x in self.view()['lines'] if x['kind'] == 'worked'}
        self.assertEqual(worked['2026-12-02']['rateCents'], 12000)
        self.assertEqual(worked['2026-12-04']['rateCents'], 15000)
        self.assertEqual(worked['2026-12-04']['amountCents'], 120000)

    def test_missing_rate_blocks_approval_with_a_clear_message(self):
        other = self.hire('Sin Tarifa', 'caja', 'sin.tarifa')
        for kind, hour in [('in', 8), ('out', 16)]:
            self.punch(kind, datetime(2026, 12, 2, hour, 0, tzinfo=TZ), employee=other)
        with core.connect() as db:
            view = prepayroll.prepayroll_view(db, dict(employee=other, starts='2026-12-01', ends='2026-12-07'))
        self.assertEqual(view['blockers'], ['No hay tarifa vigente para el 2026-12-02.'])
        with self.assertRaisesRegex(core.Invalid, 'tarifa vigente'):
            self.act(action='approve', employee=other, requestId='abcdefgh', starts='2026-12-01', ends='2026-12-07')

    def test_nothing_to_pay_is_not_approved(self):
        with self.assertRaisesRegex(core.Invalid, 'nada que pagar'):
            self.approve(starts='2026-12-20', ends='2026-12-21')

    # -- pendientes que impiden aprobar ---------------------------------------- #
    def test_open_journey_blocks_approval_and_changes_nothing(self):
        self.punch('in', datetime(2026, 12, 5, 9, 0, tzinfo=TZ))
        self.assertIn('Jornada abierta del 2026-12-05: falta la salida.', self.view()['blockers'])
        with self.assertRaisesRegex(core.Invalid, 'Resuelve los pendientes'):
            self.approve()
        self.assertEqual(self.count('prepayrolls'), 0)

    def test_leave_and_attendance_on_the_same_day_is_a_blocker(self):
        self.leave('2026-12-03', True)
        for kind, hour in [('in', 8), ('out', 16)]:
            self.punch(kind, datetime(2026, 12, 3, hour, 0, tzinfo=TZ))
        self.assertTrue(any('permiso y asistencia' in b for b in self.view()['blockers']))

    def test_leave_rules_reason_unique_day_shift_and_existing_attendance(self):
        with self.assertRaisesRegex(core.Invalid, 'motivo'):
            self.leave('2026-12-03', True, reason='  ')
        with self.assertRaisesRegex(core.Invalid, 'turno programado'):
            self.leave('2026-12-06', True)
        with self.assertRaisesRegex(core.Invalid, 'asistencia registrada'):
            self.leave('2026-12-02', False)
        self.leave('2026-12-03', False)
        with self.assertRaisesRegex(core.Invalid, 'ya tiene un permiso'):
            self.leave('2026-12-03', True)

    def test_repeating_a_saved_rate_or_leave_after_a_lost_response_is_a_replay_not_an_error(self):
        first = self.rate(self.rider, '150.00', '2026-12-03')
        again = self.rate(self.rider, '150.00', '2026-12-03')               # la respuesta se perdió y se reintenta
        self.assertEqual((again['rate'], again.get('replayed')), (first['rate'], True))
        self.assertEqual(self.count('pay_rates'), 2)                        # la de setUp y esta: no se duplicó
        with self.assertRaisesRegex(core.Invalid, 'Ya hay una tarifa'):     # otro importe con la misma fecha sí es un conflicto
            self.rate(self.rider, '175.00', '2026-12-03')
        left = self.leave('2026-12-03', False, reason='Trámite personal')
        again = self.leave('2026-12-03', False, reason='Trámite personal')
        self.assertEqual((again['absence'], again.get('replayed')), (left['absence'], True))
        self.assertEqual(self.count('absences'), 1)
        with self.assertRaisesRegex(core.Invalid, 'ya tiene un permiso'):
            self.leave('2026-12-03', True, reason='Trámite personal')
        with self.assertRaisesRegex(core.Invalid, 'ya tiene un permiso'):
            self.leave('2026-12-03', False, reason='Otro motivo')

    # -- comisión por entrega ---------------------------------------------------- #
    def test_delivery_commission_is_counted_once_and_never_in_two_prepayrolls(self):
        self.delivery('EH-9001', 7)
        self.delivery('EH-9002', 8)
        first = self.approve()
        self.assertEqual([x['order'] for x in first['lines'] if x['kind'] == 'delivery'], ['EH-9001'])
        with core.connect() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT order_id FROM prepayroll_deliveries')], ['EH-9001'])
            with self.assertRaises(sqlite3.IntegrityError):  # la base lo impide aunque falle el código
                db.execute('INSERT INTO prepayroll_deliveries VALUES(?,?)', ('EH-9001', first['id']))
        second = self.view('2026-12-08', '2026-12-14')
        self.assertEqual([x['order'] for x in second['lines']], ['EH-9002'])
        with self.assertRaisesRegex(core.Invalid, 'se traslapa'):
            self.view('2026-12-07', '2026-12-10')

    def test_demo_orders_and_other_drivers_do_not_pay_commission(self):
        self.delivery('EH-9003', 4, demo=True)
        self.delivery('EH-9004', 4, driver='Repartidor 1')    # lo que se guarda con un perfil integrado
        self.assertEqual([x for x in self.view()['lines'] if x['kind'] == 'delivery'], [])

    def test_administration_can_choose_to_pay_deliveries_of_a_shared_profile_in_this_prepayroll(self):
        self.delivery('EH-9001', 4)                                       # de Rita: se paga siempre
        self.delivery('EH-9004', 4, pay=40.0, driver='Repartidor 1')
        self.delivery('EH-9005', 5, pay=25.5, driver='Repartidor 2')
        plain = self.view()
        self.assertEqual(plain['unlinked']['count'], 2)
        self.assertEqual([(o['id'], o['driver'], o['cents'], o['included']) for o in plain['unlinked']['orders']],
                         [('EH-9004', 'Repartidor 1', 4000, False), ('EH-9005', 'Repartidor 2', 2550, False)])
        chosen = self.view(include=['EH-9004'])
        deliveries = [x for x in chosen['lines'] if x['kind'] == 'delivery']
        self.assertEqual([(x['order'], x['amountCents'], x.get('driver')) for x in deliveries],
                         [('EH-9001', 3500, None), ('EH-9004', 4000, 'Repartidor 1')])
        self.assertEqual(chosen['totalCents'], plain['totalCents'] + 4000)
        self.assertEqual(chosen['included'], ['EH-9004'])
        self.assertEqual((chosen['unlinked']['count'], chosen['unlinked']['cents'], chosen['unlinked']['drivers']), (1, 2550, ['Repartidor 2']))
        self.assertEqual([o['included'] for o in chosen['unlinked']['orders']], [True, False])
        self.assertNotEqual(chosen['digest'], plain['digest'])            # la huella cubre lo que se eligió
        done = self.approve('c580-0001', digest=chosen['digest'], include=['EH-9004'])
        self.assertEqual(done['totalCents'], chosen['totalCents'])
        self.assertEqual(self.count('prepayroll_deliveries'), 2)          # EH-9001 y EH-9004 quedan reclamadas
        other = self.hire('Otro Reparto', 'repartidor', 'otro.reparto')
        self.rate(other, '100.00', '2026-12-01')
        with core.connect() as db:
            theirs = prepayroll.prepayroll_view(db, dict(employee=other, starts='2026-12-01', ends='2026-12-07'))
        self.assertEqual([o['id'] for o in theirs['unlinked']['orders']], ['EH-9005'])   # EH-9004 ya no se ofrece a nadie más

    def test_choosing_deliveries_is_bound_to_the_reviewed_calculation_and_only_accepts_real_candidates(self):
        self.delivery('EH-9001', 4)
        self.delivery('EH-9004', 4, pay=40.0, driver='Repartidor 1')
        self.delivery('EH-9006', 4, driver='Repartidor 3', demo=True)
        chosen = self.view(include=['EH-9004'])
        with self.assertRaisesRegex(core.Invalid, 'cambió desde que lo revisaste'):     # aprobar sin lo elegido, con la huella de lo elegido
            self.approve('c580-0002', digest=chosen['digest'])
        with self.assertRaisesRegex(core.Invalid, 'cambió desde que lo revisaste'):     # y al revés
            self.approve('c580-0003', digest=self.view()['digest'], include=['EH-9004'])
        for bad in (['EH-9001'], ['EH-9006'], ['EH-0000'], [7]):                       # propia, demo, inexistente, tipo inválido
            with self.assertRaisesRegex(core.Invalid, 'no es una entrega sin empleado'):
                self.view(include=bad)
        self.assertEqual(self.view(include='EH-9004,')['included'], ['EH-9004'])        # la URL manda la lista separada por comas
        self.assertEqual(self.count('prepayrolls'), 0)

    def test_deliveries_by_drivers_without_an_employee_are_flagged_not_silently_left_out(self):
        other = self.hire('Otro Reparto', 'repartidor', 'otro.reparto')
        self.delivery('EH-9001', 4)                                       # de Rita: se paga
        self.delivery('EH-9004', 4, pay=40.0, driver='Repartidor 1')      # perfil integrado: ningún empleado tiene ese usuario
        self.delivery('EH-9005', 5, pay=25.5, driver='Repartidor 2')
        self.delivery('EH-9006', 4, driver='Repartidor 3', demo=True)     # demo: no cuenta
        self.delivery('EH-9007', 4, driver='otro.reparto')                # de otra persona con cuenta: va en su prenómina, no es aviso
        view = self.view()
        self.assertEqual([x['order'] for x in view['lines'] if x['kind'] == 'delivery'], ['EH-9001'])
        self.assertEqual({k: view['unlinked'][k] for k in ('count', 'cents', 'drivers')},
                         {'count': 2, 'cents': 6550, 'drivers': ['Repartidor 1', 'Repartidor 2']})
        with core.connect() as db:
            theirs = prepayroll.prepayroll_view(db, dict(employee=other, starts='2026-12-01', ends='2026-12-07'))
        self.assertEqual([x['order'] for x in theirs['lines'] if x['kind'] == 'delivery'], ['EH-9007'])

    # -- aprobación y desglose conservado ------------------------------------------ #
    def test_approved_breakdown_is_kept_when_rates_or_deliveries_change_later(self):
        self.delivery('EH-9001', 4)
        approved = self.approve()
        total = approved['totalCents']
        self.rate(self.rider, '300.00', '2026-12-02')
        self.delivery('EH-9005', 5)
        again = self.view()
        self.assertTrue(again['approved'])
        self.assertEqual((again['totalCents'], again['lines']), (total, approved['lines']))
        self.assertEqual(again['approvedBy'], 'admin')

    def test_approved_records_cannot_be_rewritten_or_deleted(self):
        self.delivery('EH-9001', 4)
        self.approve()
        with core.connect() as db:
            for sql in ('UPDATE prepayrolls SET total_cents=1', 'DELETE FROM prepayrolls',
                        'UPDATE pay_rates SET hourly_cents=1', 'DELETE FROM pay_rates', 'DELETE FROM prepayroll_deliveries'):
                with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                    db.execute(sql)

    def test_a_period_reads_the_attendance_once_not_once_per_day(self):
        with patch.object(attendance, 'load_attendance', wraps=attendance.load_attendance) as load:
            view = self.view('2026-12-01', '2026-12-30')
        self.assertEqual(load.call_count, 1)
        self.assertEqual([x['day'] for x in view['lines'] if x['kind'] == 'worked'], ['2026-12-02'])

    def test_same_request_id_returns_the_original_approval(self):
        first = self.approve('retry-0001')
        again = self.approve('retry-0001')
        self.assertEqual((again['id'], again['replayed']), (first['id'], True))
        self.assertEqual(self.count('prepayrolls'), 1)
        spaced = self.approve('retry-0001', starts=' 2026-12-01', ends='2026-12-07 ')    # misma operación con espacios sobrantes
        self.assertEqual((spaced['id'], spaced['replayed']), (first['id'], True))
        with self.assertRaisesRegex(core.Invalid, 'otra operación'):
            self.approve('retry-0001', digest='sin-calcular', starts='2026-12-01', ends='2026-12-09')
        with self.assertRaisesRegex(core.Invalid, 'ya está aprobado'):
            self.approve('retry-0002')

    def attend(self, actor=ADMIN, **data):
        now = datetime(2026, 12, 10, 12, 0, tzinfo=TZ).astimezone(timezone.utc)
        with patch.object(attendance, 'utcnow', lambda: now), core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return attendance.attendance_action(db, data, actor)

    def test_attendance_inside_an_approved_period_cannot_be_changed_so_the_approved_hours_stay_true(self):
        self.approve('c611-0001')                                          # 01–07/12 con la jornada del 02/12
        with core.connect() as db:
            out = db.execute("SELECT id FROM attendance_events WHERE kind='out'").fetchone()[0]
        with self.assertRaisesRegex(core.Invalid, 'prenómina aprobada del 2026-12-01 al 2026-12-07'):
            self.attend(action='correct', event=out, at='2026-12-02T18:07', reason='salida olvidada')
        with self.assertRaisesRegex(core.Invalid, 'prenómina aprobada'):                       # historial capturado a mano en un día aprobado
            self.attend(action='punch', kind='in', employee=self.rider, at='2026-12-05T08:00', requestId='c611-manual-1')
        self.shift(self.rider, '2026-12-08T08:00', '2026-12-08T16:00')                         # el 08/12 queda fuera del periodo: se puede capturar
        entered = self.attend(action='punch', kind='in', employee=self.rider, at='2026-12-08T08:00', requestId='c611-manual-2')
        self.attend(action='punch', kind='out', employee=self.rider, at='2026-12-08T16:00', requestId='c611-manual-3')
        with self.assertRaisesRegex(core.Invalid, 'prenómina aprobada'):                       # pero no se puede mover hacia un día aprobado
            self.attend(action='correct', event=entered['movement']['id'], at='2026-12-07T22:00', reason='mal capturada')
        self.assertEqual(self.count('attendance_corrections'), 0)
        self.assertEqual(self.view()['totalCents'], 90800)                  # lo aprobado sigue siendo lo que se pagó

    def test_attendance_outside_the_approved_period_and_of_other_people_is_still_allowed(self):
        self.approve('c611-0002')
        other = self.hire('Otra Persona', 'repartidor', 'otra.persona')
        done = self.attend(action='punch', kind='in', employee=other, at='2026-12-05T08:00', requestId='c611-other-1')
        self.assertFalse(done['replayed'])                                  # otro empleado, mismos días: sin aprobar
        done = self.attend(action='punch', kind='in', employee=self.rider, at='2026-12-09T08:00', requestId='c611-after-1')
        self.assertFalse(done['replayed'])                                  # el mismo empleado, día fuera del periodo
        self.punch('out', datetime(2026, 12, 9, 16, 0, tzinfo=TZ))          # y el empleado sigue checando él mismo

    def test_two_simultaneous_approvals_of_the_same_period_leave_one_prepayroll(self):
        digest = self.view()['digest']
        both, results = threading.Barrier(2), []
        def approve(n):
            both.wait()
            try:
                with core.LOCK, core.connect() as db:        # igual que Handler.write_as_actor
                    db.execute('BEGIN IMMEDIATE')
                    results.append(prepayroll.prepayroll_action(db, dict(action='approve', employee=self.rider, starts='2026-12-01',
                                                                        ends='2026-12-07', digest=digest, requestId=f'race-000{n}'), ADMIN))
            except core.Invalid as error:
                results.append(error)
        threads = [threading.Thread(target=approve, args=(n,)) for n in (1, 2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(type(r).__name__ for r in results), ['Invalid', 'dict'], results)
        self.assertEqual(self.count('prepayrolls'), 1)
        self.assertEqual(self.count('prepayroll_deliveries'), 0)

    def test_approval_refuses_a_calculation_that_changed_after_it_was_reviewed(self):
        reviewed = self.view()
        self.assertIn('digest', reviewed)
        self.delivery('EH-9002', 5)    # llega entre la revisión y el clic en Aprobar
        with self.assertRaisesRegex(core.Invalid, 'cambió'):
            self.approve(digest=reviewed['digest'])
        self.assertEqual(self.count('prepayrolls'), 0)
        fresh = self.view()
        self.assertEqual(self.approve(digest=fresh['digest'])['totalCents'], fresh['totalCents'])

    def test_approval_without_the_reviewed_digest_is_refused(self):
        with self.assertRaisesRegex(core.Invalid, 'cálculo'):
            self.approve(digest=None)
        self.assertEqual(self.count('prepayrolls'), 0)

    def test_the_server_gives_the_screen_todays_date_in_the_business_zone_not_in_utc(self):
        late = int(datetime(2026, 12, 31, 19, 0, tzinfo=TZ).timestamp() * 1000)    # en UTC ya es 2027-01-01
        with patch.object(core, 'now_ms', lambda: late), core.connect() as db:
            self.assertEqual(staff.staff_records(db).get('today'), '2026-12-31')

    def test_only_admin_can_read_or_change_prepayroll(self):
        for data in (dict(action='rate', employee=self.rider, hourly=100.0, **{'from': '2026-12-09'}),
                     dict(action='absence', employee=self.rider, day='2026-12-03', paid=False, reason='x y z'),
                     dict(action='approve', employee=self.rider, requestId='abcdefgh', starts='2026-12-01', ends='2026-12-07')):
            with self.assertRaises(core.Forbidden):
                self.act(CAJA, **data)
        self.assertEqual(self.count('absences'), 0)

    def test_period_limits_and_validation(self):
        with self.assertRaisesRegex(core.Invalid, '31 días'):
            self.view('2026-12-01', '2027-01-31')
        with self.assertRaisesRegex(core.Invalid, 'posterior'):
            self.view('2026-12-07', '2026-12-01')
        with self.assertRaisesRegex(core.Invalid, 'tarifa'):
            self.rate(self.rider, '0.00', '2026-12-09')
        with self.assertRaisesRegex(core.Invalid, 'misma fecha|esa fecha'):
            self.rate(self.rider, '130.00', '2026-12-01')

    # -- migración ------------------------------------------------------------------ #
    def test_migration_adds_only_new_tables_and_keeps_manual_payroll(self):
        legacy = database.SCHEMA.split('-- Prenómina')[0]
        path = Path(self.tmp.name) / 'legacy.sqlite3'
        with sqlite3.connect(path) as db:
            db.executescript(legacy)
            db.execute("INSERT INTO employees(id,name,role) VALUES(1,'Ana','produccion')")
            db.execute("INSERT INTO payroll(employee_id,starts,ends,gross_cents,deductions_cents) VALUES(1,'2026-11-01','2026-11-15',500000,45000)")
            before = {t: db.execute(f'PRAGMA table_info({t})').fetchall() for t in ('employees', 'shifts', 'payroll')}
        with patch.object(core, 'DB', path):
            database.initialize()
            database.initialize()  # idempotente
        with sqlite3.connect(path) as db:
            self.assertEqual(before, {t: db.execute(f'PRAGMA table_info({t})').fetchall() for t in before})
            self.assertEqual(db.execute('SELECT gross_cents,deductions_cents FROM payroll').fetchone(), (500000, 45000))
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual({'pay_rates', 'absences', 'prepayrolls', 'prepayroll_deliveries'}, names)

    def count(self, table):
        with core.connect() as db:
            return db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]


if __name__ == '__main__':
    unittest.main()
