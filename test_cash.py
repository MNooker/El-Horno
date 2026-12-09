"""Pruebas aisladas de corte de caja y conciliación: cálculo, cierre idempotente, verificación por pedido y permisos."""
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import cash
import core
import database
import server
from testkit import ADMIN, ms

core.TURSO_URL = ''  # las pruebas nunca usan la base real de Turso

CAJA = {'role': 'caja', 'label': 'caja', 'employee': None}
RIDER = {'role': 'repartidor', 'label': 'repartidor1', 'employee': None}


class CashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        core.DB = Path(self.tmp.name) / 'test.sqlite3'
        database.initialize()
        self.addCleanup(self.tmp.cleanup)
        self.clock = ms(8, 20)
        patcher = patch.object(core, 'now_ms', lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- ayudantes ----------------------------------------------------------- #
    def sale(self, order_id, typ, pay, total, at=None, **extra):
        o = dict(id=order_id, type=typ, status='done', pay=pay, total=total, paid=True, at=at or ms(8, 10),
                 completedAt=at or ms(8, 10)) | extra
        with core.connect() as db:
            db.execute('INSERT INTO orders VALUES(?,?)', (order_id, json.dumps(o)))

    def view(self, actor=CAJA, **data):
        with core.connect() as db:
            return cash.cash_view(db, data, actor)

    def close(self, actor=CAJA, **data):
        with core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return cash.cash_action(db, dict(action='close', windowEnd=self.clock) | data, actor)

    def verify(self, closing, orders, actor=ADMIN):
        with core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return cash.cash_action(db, dict(action='verify', closing=closing, orders=orders), actor)

    def closed_with_card_and_transfers(self):
        self.sale('EH-1', 'pos', 'cash', 50.00)
        self.sale('EH-7', 'pos', 'card', 120.50)
        self.sale('EH-8', 'delivery', 'transfer', 60.00)
        self.sale('EH-9', 'pickup', 'transfer', 25.00)
        return self.close(float=0, counted=50.00, requestId='req-00000001')['id']

    # -- seam 1: cálculo del corte --------------------------------------------- #
    def test_expected_cash_is_float_plus_counter_cash_sales_exact_to_the_cent(self):
        self.sale('EH-1', 'pos', 'cash', 10.10)
        self.sale('EH-2', 'pickup', 'cash', 20.20)
        view = self.view(float=100.00)
        self.assertEqual(view['cashSalesCents'], 3030)
        self.assertEqual(view['expectedCents'], 13030)

    def test_only_real_finished_sales_in_the_window_count_and_courier_cash_is_reported_apart(self):
        self.sale('EH-1', 'pos', 'cash', 50.00)
        self.sale('EH-2', 'pos', 'cash', 999.00, demo=True)
        self.sale('EH-3', 'pickup', 'cash', 999.00, status='cancel')
        self.sale('EH-4', 'pickup', 'cash', 999.00, status='ready')
        self.sale('EH-5', 'pos', 'cash', 999.00, at=ms(8, 21))      # después del momento del corte
        self.sale('EH-6', 'delivery', 'cash', 80.00)                # lo cobra el repartidor, no el cajón
        self.sale('EH-7', 'pos', 'card', 120.50)
        self.sale('EH-8', 'delivery', 'transfer', 60.00)
        view = self.view(float=0)
        self.assertEqual(view['cashSalesCents'], 5000)
        self.assertEqual(view['courierCashCents'], 8000)
        self.assertEqual(view['byMethod'], {'cash': {'count': 2, 'cents': 13000},
                                            'card': {'count': 1, 'cents': 12050},
                                            'transfer': {'count': 1, 'cents': 6000}})

    # -- seam 2: cierre del corte ---------------------------------------------- #
    def test_closing_records_the_difference_and_the_next_cut_starts_where_it_ended(self):
        self.sale('EH-1', 'pos', 'cash', 50.00)
        closed = self.close(float=100.00, counted=148.00, note='Faltó cambio', requestId='req-00000001')
        self.assertEqual((closed['expectedCents'], closed['countedCents'], closed['differenceCents']), (15000, 14800, -200))
        self.clock = ms(8, 22)
        self.sale('EH-2', 'pos', 'cash', 30.00, at=ms(8, 21))
        self.assertEqual(self.view(float=148.00)['cashSalesCents'], 3000)   # EH-1 no se cuenta dos veces

    def test_a_difference_needs_a_reason_and_a_rejected_closing_stores_nothing(self):
        self.sale('EH-1', 'pos', 'cash', 50.00)
        with self.assertRaisesRegex(core.Invalid, 'motivo'):
            self.close(float=100.00, counted=148.00, requestId='req-00000001')
        self.assertEqual(self.view(float=100.00)['cashSalesCents'], 5000)    # la ventana sigue abierta
        exact = self.close(float=100.00, counted=150.00, requestId='req-00000002')    # sin diferencia no pide motivo
        self.assertEqual(exact['differenceCents'], 0)

    def test_replaying_a_closing_returns_the_original_and_a_reused_id_with_other_data_is_refused(self):
        self.sale('EH-1', 'pos', 'cash', 50.00)
        first = self.close(float=100.00, counted=150.00, requestId='req-00000001')
        self.clock = ms(8, 22)
        again = self.close(float=100.00, counted=150.00, requestId='req-00000001')
        self.assertEqual((again['id'], again['replayed'], again['windowEnd']), (first['id'], True, first['windowEnd']))
        with core.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cash_closings').fetchone()[0], 1)
        with self.assertRaisesRegex(core.Invalid, 'ya se usó'):
            self.close(float=100.00, counted=151.00, note='otro conteo', requestId='req-00000001')

    def test_closing_without_an_operation_id_is_refused(self):
        with self.assertRaisesRegex(core.Invalid, 'identificador'):
            self.close(float=0, counted=0)

    def test_the_operation_id_rule_is_the_same_one_every_write_uses(self):
        for bad in (None, '', 'corto', 'con espacios 123', 'raro/../id1', 'ñandú-0001'):
            with self.assertRaisesRegex(core.Invalid, 'identificador'):
                core.request_id({'requestId': bad})
            with self.assertRaisesRegex(core.Invalid, 'identificador'):
                self.close(float=0, counted=0, requestId=bad)
        self.assertEqual(core.request_id({'requestId': ' abc_DEF-123 '}), 'abc_DEF-123')    # recorta espacios del borde

    # -- revisión del PR: ventana del corte ------------------------------------ #
    def test_the_first_cut_starts_at_local_midnight_not_at_the_beginning_of_time(self):
        self.sale('EH-0', 'pos', 'cash', 999.00, at=ms(7, 12))     # historial anterior: no es del cajón de hoy
        self.sale('EH-1', 'pos', 'cash', 50.00)
        view = self.view(float=0)
        self.assertEqual((view['windowStart'], view['cashSalesCents']), (ms(8, 0), 5000))

    def test_closing_is_refused_when_sales_arrived_after_the_cut_the_person_saw(self):
        self.sale('EH-1', 'pos', 'cash', 50.00)
        seen = self.view(float=0)['windowEnd']
        self.clock = ms(8, 20, 5)
        self.sale('EH-2', 'pos', 'cash', 85.00, at=ms(8, 20, 3))
        with self.assertRaisesRegex(core.Invalid, 'ventas nuevas'):
            self.close(float=0, counted=50.00, requestId='req-00000001', windowEnd=seen)
        with core.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cash_closings').fetchone()[0], 0)
        fresh = self.view(float=0)
        closed = self.close(float=0, counted=135.00, requestId='req-00000002', windowEnd=fresh['windowEnd'])
        self.assertEqual(closed['differenceCents'], 0)

    def test_a_screen_that_saw_the_cut_before_another_closing_cannot_close_it_again(self):
        self.sale('EH-1', 'pos', 'cash', 50.00)
        seen = self.view(float=0)['windowEnd']                           # dos cajas ven el mismo corte abierto
        self.clock = ms(8, 20, 5)
        self.close(float=0, counted=50.00, requestId='req-00000001', windowEnd=seen)
        self.clock = ms(8, 21)
        with self.assertRaisesRegex(core.Invalid, 'ya se cerró'):
            self.close(float=0, counted=50.00, note='cierre repetido', requestId='req-00000002', windowEnd=seen)
        with core.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cash_closings').fetchone()[0], 1)
        fresh = self.view(float=0)['windowEnd']                          # con la pantalla actualizada sí se puede cerrar el siguiente
        self.assertEqual(self.close(float=0, counted=0, requestId='req-00000003', windowEnd=fresh)['differenceCents'], 0)

    def test_closing_must_say_which_cut_was_seen(self):
        with self.assertRaisesRegex(core.Invalid, 'Actualiza'):
            with core.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                cash.cash_action(db, dict(action='close', float=0, counted=0, requestId='req-00000001'), CAJA)

    def test_a_clock_behind_the_last_cut_blocks_closing_but_not_reading_the_history(self):
        self.sale('EH-1', 'pos', 'cash', 50.00)
        self.close(float=0, counted=50.00, requestId='req-00000001')
        self.clock = ms(8, 19)
        self.assertEqual(len(self.view(actor=ADMIN)['closings']), 1)
        with self.assertRaisesRegex(core.Invalid, 'reloj'):
            self.close(float=0, counted=0, requestId='req-00000002')

    def test_cents_rounds_instead_of_truncating(self):
        self.assertEqual((cash.cents(19.999999999999996), cash.cents(150.5), cash.cents(0.29)), (2000, 15050, 29))

    # -- seam 3: conciliación -------------------------------------------------- #
    def test_card_and_transfer_sales_are_verified_one_by_one_and_the_rest_stays_pending(self):
        closing = self.closed_with_card_and_transfers()
        start = self.view(actor=ADMIN, closing=closing)
        self.assertEqual(start['byMethod']['card'], {'soldCents': 12050, 'verifiedCents': 0, 'pendingCents': 12050})
        self.assertFalse(start['complete'])
        partial = self.verify(closing, ['EH-7', 'EH-8'])
        self.assertEqual(partial['byMethod']['card']['pendingCents'], 0)
        self.assertEqual(partial['byMethod']['transfer'], {'soldCents': 8500, 'verifiedCents': 6000, 'pendingCents': 2500})
        self.assertEqual([x['id'] for x in partial['pending']], ['EH-9'])
        self.assertFalse(partial['complete'])
        done = self.verify(closing, ['EH-9', 'EH-8'])      # EH-8 ya estaba verificado: se conserva la verificación original
        self.assertEqual((done['pending'], done['complete']), ([], True))
        self.assertEqual(done['byMethod']['transfer']['verifiedCents'], 8500)

    def test_verifying_cash_unknown_or_malformed_ids_is_refused_without_verifying_the_others(self):
        closing = self.closed_with_card_and_transfers()
        for bad in ('EH-1', 'EH-404', 7, ['EH-7']):
            with self.assertRaisesRegex(core.Invalid, 'no es una venta con tarjeta o transferencia'):
                self.verify(closing, ['EH-7', bad])
        with self.assertRaisesRegex(core.Invalid, 'Corte no encontrado'):
            self.verify(closing + 1, ['EH-7'])
        self.assertEqual(self.view(actor=ADMIN, closing=closing)['verified'], [])

    def test_admin_lists_recent_closings_newest_first_with_their_pending_reconciliation(self):
        first = self.closed_with_card_and_transfers()
        self.verify(first, ['EH-7', 'EH-8', 'EH-9'])
        self.clock = ms(8, 22)
        self.sale('EH-10', 'pos', 'cash', 30.00, at=ms(8, 21))
        self.sale('EH-11', 'pos', 'card', 10.00, at=ms(8, 21))
        second = self.close(float=0, counted=29.00, note='Billete roto', requestId='req-00000002')['id']
        self.clock = ms(8, 23)
        closings = self.view(actor=ADMIN)['closings']
        self.assertEqual([(c['id'], c['pendingCount'], c['pendingCents']) for c in closings], [(second, 1, 1000), (first, 0, 0)])
        self.assertEqual((closings[0]['expectedCents'], closings[0]['countedCents'], closings[0]['differenceCents']), (3000, 2900, -100))
        self.assertEqual(closings[0]['closedBy'], 'caja')
        self.assertNotIn('closings', self.view(actor=CAJA))

    def test_history_pending_counts_each_closing_on_its_own_and_follow_partial_verification(self):
        first = self.closed_with_card_and_transfers()    # EH-7 tarjeta 120.50, EH-8 transferencia 60.00, EH-9 transferencia 25.00
        self.clock = ms(8, 22)
        self.sale('EH-10', 'pos', 'transfer', 40.00, at=ms(8, 21))
        second = self.close(float=0, counted=0, requestId='req-00000002')['id']
        self.verify(first, ['EH-8'])
        self.verify(second, ['EH-10'])
        self.clock = ms(8, 23)
        pending = {c['id']: (c['pendingCount'], c['pendingCents']) for c in self.view(actor=ADMIN)['closings']}
        self.assertEqual(pending, {first: (2, 14550), second: (0, 0)})    # lo verificado en un corte no cuenta en el otro

    def test_the_view_tells_the_client_which_time_zone_to_show(self):
        self.assertEqual(self.view()['timeZone'], core.TZ_NAME)

    # -- seam 4: permisos ------------------------------------------------------ #
    def test_caja_closes_its_cut_admin_reconciles_and_couriers_have_no_access(self):
        closing = self.closed_with_card_and_transfers()                  # lo cierra caja
        self.clock = ms(8, 21)
        self.assertEqual(self.view(actor=CAJA)['floatCents'], 0)         # caja ve su corte abierto
        self.close(actor=ADMIN, float=0, counted=0, requestId='req-00000002')   # Administración también puede cerrar
        self.clock = ms(8, 22)
        with self.assertRaises(core.Forbidden):
            self.verify(closing, ['EH-7'], actor=CAJA)
        with self.assertRaises(core.Forbidden):
            self.view(actor=CAJA, closing=closing)
        for call in (lambda: self.view(actor=RIDER), lambda: self.view(actor=RIDER, closing=closing),
                     lambda: self.close(actor=RIDER, float=0, counted=0, requestId='req-00000003'),
                     lambda: self.verify(closing, ['EH-7'], actor=RIDER)):
            with self.assertRaises(core.Forbidden):
                call()
        self.assertEqual(self.view(actor=ADMIN, closing=closing)['verified'], [])

    def test_closings_and_verifications_are_append_only(self):
        closing = self.closed_with_card_and_transfers()
        self.verify(closing, ['EH-7'])
        with core.connect() as db:
            for sql in ('UPDATE cash_closings SET counted_cents=0', 'DELETE FROM cash_closings',
                        "UPDATE cash_verifications SET verified_by='x'", 'DELETE FROM cash_verifications'):
                with self.assertRaises(sqlite3.IntegrityError, msg=sql):
                    db.execute(sql)


class CashHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        core.DB = Path(self.tmp.name) / 'test.sqlite3'
        database.initialize()
        self.addCleanup(self.tmp.cleanup)
        http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (http.shutdown(), http.server_close()))
        self.base, self.client = f'http://127.0.0.1:{http.server_port}', build_opener(HTTPCookieProcessor())

    def call(self, path, data=None):
        request = Request(self.base + path, data=json.dumps(data).encode() if data is not None else None,
                          headers={'Content-Type': 'application/json'})
        try:
            with self.client.open(request) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def login(self, profile):
        self.assertEqual(self.call('/api/login', dict(role=profile, password=core.CREDENTIALS[profile]))[0], 200)

    def test_cash_endpoint_enforces_session_roles_validation_and_idempotency(self):
        self.assertEqual(self.call('/api/cash?float=0')[0], 401)
        self.assertEqual(self.call('/api/cash', dict(action='close'))[0], 401)
        self.login('caja')
        status, view = self.call('/api/cash?float=100.00')
        self.assertEqual((status, view['expectedCents']), (200, 10000))
        self.assertEqual(self.call('/api/cash?float=abc')[0], 400)
        close = dict(action='close', float=100.00, counted=100.00, requestId='http-req-0001', windowEnd=view['windowEnd'])
        status, closed = self.call('/api/cash', close)
        self.assertEqual((status, closed['replayed']), (200, False))
        self.assertEqual(self.call('/api/cash', close)[1]['id'], closed['id'])
        self.assertEqual(self.call('/api/cash', dict(action='verify', closing=closed['id'], orders=['EH-1']))[0], 403)
        self.assertEqual(self.call(f"/api/cash?closing={closed['id']}")[0], 403)
        self.login('admin')
        status, detail = self.call(f"/api/cash?closing={closed['id']}")
        self.assertEqual((status, detail['complete']), (200, True))
        self.login('repartidor1')
        self.assertEqual(self.call('/api/cash?float=0')[0], 403)

    def test_two_boxes_closing_the_same_cut_at_once_leave_a_single_closing(self):
        self.login('caja')
        view = self.call('/api/cash?float=0')[1]
        both, results = threading.Barrier(2), []
        def close(n):
            both.wait()
            results.append(self.call('/api/cash', dict(action='close', float=0, counted=0, requestId=f'http-race-{n:04d}', windowEnd=view['windowEnd'])))
        threads = [threading.Thread(target=close, args=(n,)) for n in (1, 2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(status for status, _ in results), [200, 400], results)
        with core.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cash_closings').fetchone()[0], 1)

    def test_every_endpoint_is_in_the_route_tables_and_unknown_ones_are_refused(self):
        self.assertEqual(set(server.POST_ROUTES), {'/api/login', '/api/logout', '/api/track', '/api/public-contact', '/api/staff',
                                                   '/api/attendance', '/api/prepayroll', '/api/cash', '/api/action'})
        self.assertEqual(set(server.GET_ROUTES), {'/api/state', '/api/staff', '/api/public-contact', '/api/attendance',
                                                  '/api/attendance/day', '/api/prepayroll', '/api/cash'})
        self.assertEqual(self.call('/api/nada', dict(action='x'))[0], 400)
        self.assertEqual(self.call('/api/nada')[0], 404)
        self.assertEqual(self.call('/api/attendance', dict(action='nada'))[0], 401)     # sin sesión, antes de mirar la operación
        self.login('admin')
        self.assertEqual(self.call('/api/attendance', dict(action='nada')),
                         (400, {'error': 'Operación de asistencia desconocida.'}))


if __name__ == '__main__':
    unittest.main()
