"""Pruebas aisladas de negocio, concurrencia, persistencia y acceso HTTP."""
import base64
import concurrent.futures
import copy
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import public_contact
import core
import database
import orders
import sessions
import staff
import server

core.TURSO_URL = ''  # las pruebas nunca usan la base real de Turso


class HornoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();core.DB=Path(self.tmp.name)/'test.sqlite3';database.initialize()
    def tearDown(self):self.tmp.cleanup()
    def state(self):
        with core.connect() as db:return database.read(db)
    def transact(self,action,role='admin',driver=None):
        with core.LOCK,core.connect() as db:
            db.execute('BEGIN IMMEDIATE');s=database.read(db);before=copy.deepcopy(s);result=orders.action(s,action,role,driver);database.write(db,s,before);return result
    def order(self,typ='delivery',qty=1):
        tomorrow=time.localtime(time.time()+86400);at=int(time.mktime((tomorrow.tm_year,tomorrow.tm_mon,tomorrow.tm_mday,12,0,0,0,0,-1))*1000)
        return {'action':'place','order':dict(type=typ,cart={'p0':qty},expectedPrices={'p0':self.state()['products'][0]['p']},name='Prueba aislada',phone='5551234567',addr='Calle de pruebas 123',pay='cash',received=100,slot='Mañana 12:00',scheduledAt=at)}
    def test_server_computes_total_and_stock(self):
        before=self.state();a=self.order();a['order']['total']=1;result=self.transact(a,None);after=self.state();self.assertEqual(result['total'],63);self.assertEqual(after['products'][0]['s'],before['products'][0]['s']-1)
    def test_retry_does_not_duplicate_order(self):
        a=self.order();a['order']['requestId']='isolated-retry-key';before=self.state();first=self.transact(a,None);second=self.transact(a,None);after=self.state();self.assertEqual(first,second);self.assertEqual(len(after['orders']),len(before['orders'])+1);self.assertEqual(after['products'][0]['s'],before['products'][0]['s']-1)
    def test_stale_status_does_not_advance_twice(self):
        oid=self.transact(self.order(),None)['id'];a=dict(action='progress',id=oid,expectedStatus='new');self.transact(a)
        with self.assertRaises(core.Invalid):self.transact(a)
    def test_changed_price_is_rejected(self):
        a=self.order();a['order']['expectedPrices']={'p0':1}
        with self.assertRaises(core.Invalid):self.transact(a,None)
    def test_delivery_end_to_end(self):
        oid=self.transact(self.order(),None)['id']
        for op in ['progress','progress','accept','pickup']:
            self.transact(dict(action=op,id=oid),'repartidor' if op in ['accept','pickup'] else 'admin')
        with self.assertRaises(core.Invalid):self.transact(dict(action='deliver',id=oid),'repartidor')
        self.transact(dict(action='deliver',id=oid,confirmPayment=True),'repartidor');o=next(o for o in self.state()['orders'] if o['id']==oid);self.assertEqual(o['status'],'done');self.assertTrue(o['paid']);self.assertIn('completedAt',o)
    def test_transfer_requires_manual_payment_confirmation(self):
        action = self.order('pickup')
        action['order']['pay'] = 'transfer'
        oid = self.transact(action, None)['id']
        order = next(o for o in self.state()['orders'] if o['id'] == oid)
        self.assertEqual(order['pay'], 'transfer')
        self.assertEqual(order['paymentStatus'], 'pendiente')
        self.assertFalse(order['paid'])

        for _ in range(2):
            self.transact(dict(action='progress', id=oid))
        with self.assertRaises(core.Invalid):
            self.transact(dict(action='progress', id=oid))
        self.transact(dict(action='progress', id=oid, confirmPayment=True))
        order = next(o for o in self.state()['orders'] if o['id'] == oid)
        self.assertEqual(order['paymentStatus'], 'pagado')
        self.assertTrue(order['paid'])

    def test_checkout_rejects_simulated_payment_and_card(self):
        before = self.state()
        for method in ('online', 'card'):
            with self.subTest(method=method):
                action = self.order()
                action['order']['pay'] = method
                with self.assertRaises(core.Invalid):
                    self.transact(action, None)
        self.assertEqual(self.state(), before)

    def test_rollback_on_short_stock(self):
        before=self.state()
        with self.assertRaises(core.Invalid):self.transact(self.order(qty=1000),None)
        self.assertEqual(self.state(),before)
    def test_cancel_returns_stock_once(self):
        before=self.state()['products'][0]['s'];oid=self.transact(self.order(),None)['id'];self.transact(dict(action='cancel',id=oid));self.assertEqual(self.state()['products'][0]['s'],before)
        with self.assertRaises(core.Invalid):self.transact(dict(action='cancel',id=oid))
        self.assertEqual(self.state()['products'][0]['s'],before)
    def test_public_contact_email_is_optional_and_safe_for_a_mailto_link(self):
        base = {'whatsapp': '+52 555 000 0000', 'address': 'Dirección de prueba', 'maps': 'https://maps.app.goo.gl/ejemplo'}
        self.assertEqual(public_contact.validate_contact(base), base)    # sin correo, igual que antes
        self.assertEqual(public_contact.validate_contact(base | {'email': ' ceo@elhornopanaderia.com.mx '})['email'], 'ceo@elhornopanaderia.com.mx')
        self.assertNotIn('email', public_contact.validate_contact(base | {'email': ''}))    # vacío lo quita
        for bad in ('sin-arroba', 'a@b', 'a@b.mx?cc=otro@x.mx', 'a b@c.mx', '<x>@c.mx', 'a@b.mx&bcc=z', 'a' * 70 + '@c.mx'):
            with self.assertRaises(public_contact.ContactError, msg=bad):
                public_contact.validate_contact(base | {'email': bad})

    def test_role_enforcement(self):
        for role in [None,'caja','repartidor']:
            with self.assertRaises(core.Invalid):self.transact(dict(action='price',id='p0',value=1),role)
        with self.assertRaises(core.Invalid):self.transact(self.order('pos'),None)
    def test_cash_shortage(self):
        a=self.order('pos');a['order']['received']=1
        with self.assertRaises(core.Invalid):self.transact(a,'caja')
    def test_empty_cart_and_fractional_stock(self):
        a=self.order();a['order']['cart']={}
        with self.assertRaises(core.Invalid):self.transact(a,None)
        a=self.order(qty=1.5)
        with self.assertRaises(core.Invalid):self.transact(a,None)
    def test_competing_sales_last_piece(self):
        self.transact(dict(action='stock',id='p0',delta=1-self.state()['products'][0]['s']))
        def sale(_):
            try:return self.transact(self.order('pos'),'caja')
            except core.Invalid:return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:results=list(ex.map(sale,range(2)))
        self.assertEqual(sum(x is not None for x in results),1);self.assertEqual(self.state()['products'][0]['s'],0)
    def test_pickup_confirmation_and_persistence(self):
        oid=self.transact(self.order('pickup'),None)['id']
        for _ in range(2):self.transact(dict(action='progress',id=oid))
        with self.assertRaises(core.Invalid):self.transact(dict(action='progress',id=oid))
        self.transact(dict(action='progress',id=oid,confirmPayment=True));database.initialize();self.assertEqual(next(o for o in self.state()['orders'] if o['id']==oid)['status'],'done')
    def test_schedule_and_settings(self):
        a=self.order();a['order']['scheduledAt']=0
        with self.assertRaises(core.Invalid):self.transact(a,None)
        with self.assertRaises(core.Invalid):self.transact(dict(action='site',key='open',value=23))
    def test_money_uses_decimal_and_rejects_invalid_values(self):
        self.assertEqual(core.money(0.29)*3, Decimal('0.87'))
        for value in [True, '1.00', -1, 0.001, float('nan'), float('inf'), 100000.01]:
            with self.subTest(value=value), self.assertRaises(core.Invalid):
                core.money(value)

    def test_fractional_prices_fee_and_exact_cash(self):
        self.transact(dict(action='price',id='p0',value=0.1))
        self.transact(dict(action='site',key='fee',value=0.2))
        a=self.order('pos',qty=3);a['order']['received']=0.3
        result=self.transact(a,'caja')
        self.assertEqual(result['total'],0.3)
        self.assertEqual(self.transact(self.order(),None)['total'],0.3)
        self.assertEqual(self.state()['products'][0]['p'],0.1)

    def test_free_delivery_threshold_is_decimal(self):
        self.transact(dict(action='price',id='p0',value=0.1))
        self.transact(dict(action='site',key='freeFrom',value=0.3))
        self.assertEqual(self.transact(self.order(qty=3),None)['total'],0.3)

    def test_cashier_cannot_cancel_or_restore_inventory(self):
        oid=self.transact(self.order(),None)['id'];before=self.state()
        with self.assertRaises(core.Invalid):
            self.transact(dict(action='cancel',id=oid),'caja')
        self.assertEqual(self.state(),before)
        self.transact(dict(action='cancel',id=oid),'admin')
        self.assertEqual(self.state()['products'][0]['s'],before['products'][0]['s']+1)

    def test_nested_invalid_payloads_do_not_mutate_state(self):
        before=self.state()
        for payload in [dict(action='place',order=[]),dict(action='product',product=None)]:
            with self.assertRaises(core.Invalid):self.transact(payload)
        self.assertEqual(self.state(),before)
    def test_web_order_requires_expected_prices(self):
        a=self.order();del a['order']['expectedPrices']
        with self.assertRaises(core.Invalid):self.transact(a,None)
    def test_phone_active_order_and_piece_caps(self):
        for _ in range(orders.MAX_ACTIVE_PER_PHONE):self.transact(self.order(),None)
        with self.assertRaises(core.Invalid):self.transact(self.order(),None)
        with self.assertRaises(core.Invalid):
            a=self.order(qty=orders.MAX_ONLINE_PIECES+1);a['order']['phone']='5559876543';self.transact(a,None)
    def test_unattended_web_order_expires_and_restocks(self):
        before=self.state()['products'][0]['s'];oid=self.transact(self.order(),None)['id']
        with core.LOCK,core.connect() as db:
            db.execute('BEGIN IMMEDIATE');s=database.read(db);read_state=copy.deepcopy(s);o=next(o for o in s['orders'] if o['id']==oid);o['scheduledAt']=1;database.write(db,s,read_state)
        self.transact(dict(action='stock',id='p0',delta=0));after=self.state()
        self.assertEqual(next(o for o in after['orders'] if o['id']==oid)['status'],'cancel');self.assertEqual(after['products'][0]['s'],before)
        self.assertTrue(all(o['status']!='cancel' for o in after['orders'] if o.get('demo')))
    def test_role_views_limit_personal_data(self):
        self.transact(self.order(),None);s=self.state();oid=s['orders'][0]['id']
        self.assertEqual(orders.view_for(s,None)['orders'],[])
        self.assertTrue(all(o['type']=='pos' for o in orders.view_for(s,'caja')['orders']))
        courier=orders.view_for(s,'repartidor');self.assertTrue(courier['waiting']>=1)
        self.assertNotIn(oid,[o['id'] for o in courier['orders']])
        offer=next(o for o in courier['orders'] if o['status']=='ready')
        self.assertTrue(offer['approx']);self.assertTrue(all(k not in offer for k in ('phone','name','note')))
        self.assertIn(oid,[o['id'] for o in orders.view_for(s,'admin')['orders']])
    def test_five_drivers_are_isolated(self):
        self.assertEqual(len(core.DRIVERS),5);self.assertEqual(len({core.CREDENTIALS[f'repartidor{i}'] for i in range(1,6)}),5)
        def ready():
            oid=self.transact(self.order(),None)['id']
            for op in ('progress','progress'):self.transact(dict(action=op,id=oid),'caja')
            return oid
        a,b=ready(),ready();d1,d2='Repartidor 1','Repartidor 2'
        self.transact(dict(action='accept',id=a),'repartidor',d1);self.transact(dict(action='accept',id=b),'repartidor',d2)
        with self.assertRaises(core.Invalid):self.transact(dict(action='pickup',id=a),'repartidor',d2)
        self.transact(dict(action='pickup',id=a),'repartidor',d1)
        s=self.state();v2=orders.view_for(s,'repartidor',d2)
        self.assertEqual(v2['me'],d2);self.assertNotIn(a,[o['id'] for o in v2['orders']]);self.assertIn(b,[o['id'] for o in v2['orders']])
    def test_status_changes_are_audited(self):
        oid=self.transact(self.order(),None)['id'];self.transact(dict(action='progress',id=oid),'caja')
        log=next(o for o in self.state()['orders'] if o['id']==oid)['log'];self.assertEqual([(x['by'],x['op']) for x in log],[('cliente','place'),('caja','progress')])
    def test_throttle_blocks_and_recovers(self):
        for _ in range(3):sessions.strike('t:x')
        with self.assertRaises(core.TooMany):sessions.check_limit('t:x',3,60)
        sessions.forgive('t:x');sessions.check_limit('t:x',3,60)
    def test_static_whitelist_decodes_before_validating(self):
        for bad in ['/server.py','/data/accesos.json','/assets/..%2fserver.py','/assets/%2e%2e/server.py','/assets/../server.py','/assets/..%5cserver.py','/%2e%2e/server.py']:
            self.assertFalse(server.static_ok(bad),bad)
        self.assertTrue(server.static_ok('/index.html'));self.assertTrue(server.static_ok('/assets/logo.jpeg'))
    def test_staff_access_with_individual_account_and_deactivation(self):
        with server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as http:
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(http.shutdown)
            base = f'http://127.0.0.1:{http.server_port}'
            admin, cashier = [build_opener(HTTPCookieProcessor()) for _ in range(2)]

            def request(client, path, payload=None):
                data = json.dumps(payload).encode() if payload is not None else None
                request = Request(base + '/api/' + path, data=data, headers={'Content-Type': 'application/json'})
                with client.open(request) as response:
                    return json.load(response)

            def forbidden(client, payload=None):
                with self.assertRaises(HTTPError) as result:
                    request(client, 'staff', payload)
                self.assertEqual(result.exception.code, 403)
                result.exception.close()

            forbidden(cashier)
            request(admin, 'login', dict(role='admin', password=core.CREDENTIALS['admin']))
            credential = 'prueba-individual-aislada'
            result = request(admin, 'staff', dict(action='hire', name='Prueba Caja', role='caja',
                                                   username='prueba.caja', password=credential))
            employee = result['employees'][0]
            self.assertEqual(set(employee), {'id', 'name', 'role', 'username', 'active'})
            self.assertEqual(request(cashier, 'login', dict(role='prueba.caja', password=credential))['role'], 'caja')
            forbidden(cashier)
            forbidden(cashier, dict(action='deactivate', employee=employee['id']))
            request(admin, 'staff', dict(action='deactivate', employee=employee['id']))
            self.assertIsNone(request(cashier, 'state')['role'])
            self.assertEqual(request(admin, 'staff')['employees'][0]['active'], 0)

    def test_shift_and_payroll_records_persist_without_overlap(self):
        with core.connect() as db:
            staff.staff_action(db, dict(action='hire', name='Prueba Producción', role='produccion'))
            employee = db.execute('SELECT id FROM employees').fetchone()[0]
            shift = dict(action='shift', employee=employee, starts='2026-12-07T22:00', ends='2026-12-08T06:00')
            staff.staff_action(db, shift)
            with self.assertRaises(core.Invalid):
                staff.staff_action(db, shift | {'starts': '2026-12-08T05:00', 'ends': '2026-12-08T07:00'})
            payroll = dict(action='payroll', employee=employee, starts='2026-12-01', ends='2026-12-07',
                           gross=1000.05, deductions=200.04)
            staff.staff_action(db, payroll)
            with self.assertRaises(core.Invalid):
                staff.staff_action(db, payroll | {'starts': '2026-12-07', 'ends': '2026-12-14'})
        database.initialize()
        with core.connect() as db:
            records = staff.staff_records(db)
            self.assertEqual(records['shifts'][0]['ends'], '2026-12-08T06:00')
            entry = records['payroll'][0]
            self.assertEqual(entry['gross_cents'] - entry['deductions_cents'], 80001)
            self.assertIsNone(entry['paid_at'])
            staff.staff_action(db, dict(action='pay', id=entry['id']))
            with self.assertRaises(core.Invalid):
                staff.staff_action(db, dict(action='pay', id=entry['id']))
        with core.connect() as db:
            self.assertIsNotNone(staff.staff_records(db)['payroll'][0]['paid_at'])

    def test_stalled_request_is_dropped(self):
        self.assertEqual(server.Handler.timeout,15)
        http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        try:
            with patch.object(server.Handler,'timeout',1),socket.create_connection(('127.0.0.1',http.server_port),timeout=5) as sock:
                sock.sendall(b'POST /api/login HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 500\r\n\r\n{')
                self.assertIn(b' 400 ',sock.recv(4096).split(b'\r\n')[0])  # responde y cierra en vez de retener el hilo
        finally:http.shutdown();http.server_close()
    def test_action_writes_only_changed_rows_and_unchanged_poll_reads_one_row(self):
        # Con una base remota (Turso) cada fila viaja por internet: un clic no reescribe todo y un sondeo sin cambios no lee todo.
        oid = self.transact(self.order(), None)['id']
        with core.connect() as db:
            db.executescript('CREATE TABLE writes(t TEXT);' + ''.join(
                f"CREATE TRIGGER w_{t}_{op} AFTER {op} ON {t} BEGIN INSERT INTO writes VALUES('{t}'); END;"
                for t in ('meta', 'products', 'orders', 'settings') for op in ('INSERT', 'UPDATE')))
        statements = []

        def traced():
            db = core.connect()
            db.set_trace_callback(statements.append)
            return db

        with server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as http, patch.object(server, 'connect', traced):
            threading.Thread(target=http.serve_forever, daemon=True).start()
            self.addCleanup(http.shutdown)
            client = build_opener(HTTPCookieProcessor())

            def call(path, payload=None):
                data = None if payload is None else json.dumps(payload).encode()
                request = Request(f'http://127.0.0.1:{http.server_port}/api/{path}', data=data,
                                  headers={'Content-Type': 'application/json'})
                with client.open(request) as response:
                    return json.load(response)

            call('login', dict(role='admin', password=core.CREDENTIALS['admin']))
            call('action', dict(action='progress', id=oid, expectedStatus='new'))
            with core.connect() as db:
                self.assertEqual(sorted(t for (t,) in db.execute('SELECT t FROM writes')), ['meta', 'orders'])
            rev = call('state')['rev']
            statements.clear()
            self.assertTrue(call(f'state?since={rev}')['unchanged'])
            self.assertEqual([s for s in statements if 'orders' in s or 'products' in s], [])
    def test_http_privacy_login_and_tracking(self):
        http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start();base='http://127.0.0.1:'+str(http.server_port)
        client=build_opener(HTTPCookieProcessor())
        def get(path):
            try:
                with client.open(base+path) as response:return json.load(response)
            except HTTPError as e:e.close();raise
        def post(path,a):
            try:
                with client.open(Request(base+path,data=json.dumps(a).encode(),headers={'Content-Type':'application/json'})) as response:return json.load(response)
            except HTTPError as e:e.close();raise
        try:
            self.assertEqual(get('/api/state')['orders'],[]);self.assertTrue(get('/api/state?since='+str(get('/api/state')['rev']))['unchanged'])
            for path in ['/data/accesos.json','/server.py']:
                with self.assertRaises(HTTPError) as ctx:client.open(Request(base+path,method='HEAD'))
                self.assertEqual(ctx.exception.code,404);ctx.exception.close()
            with client.open(Request(base+'/index.html',method='HEAD')) as r:self.assertIn("script-src 'self'",r.headers['Content-Security-Policy'])
            for path in ('/admin.html', '/pos.html', '/repartidor.html'):
                with client.open(base + path) as r:
                    self.assertEqual(r.url, base + '/personal.html?modulo=' + path[1:])
                    self.assertEqual(r.headers['Cache-Control'], 'no-store')
                    self.assertIn('noindex', r.headers['X-Robots-Tag'])
            with self.assertRaises(HTTPError) as ctx:
                get('/api/public-contact')
            self.assertEqual(ctx.exception.code, 403)
            post('/api/login', dict(role='caja', password=core.CREDENTIALS['caja']))
            with self.assertRaises(HTTPError) as ctx:
                post('/api/public-contact', {})
            self.assertEqual(ctx.exception.code, 403)
            with client.open(base + '/pos.html') as r:
                self.assertEqual(r.url, base + '/pos.html')
            with client.open(base + '/%61dmin.html') as r:
                self.assertEqual(r.url, base + '/personal.html?modulo=admin.html')
            post('/api/logout', {})
            for path in ['/data/accesos.json','/data/elhorno.sqlite3','/server.py','/seed.json','/../server.py']:
                with self.assertRaises(HTTPError) as ctx:get(path)
                self.assertEqual(ctx.exception.code,404)
            with self.assertRaises(HTTPError):post('/api/action',dict(action='stock',id='p0',delta=1))
            post('/api/login',dict(role='admin',password=core.CREDENTIALS['admin']));self.assertEqual(get('/api/state')['role'],'admin')
            contact = {
                'whatsapp': '+52 555 000 0000',
                'address': 'Dirección de prueba',
                'maps': 'https://maps.app.goo.gl/ejemplo',
            }
            old_sha = 'a' * 40
            with patch.dict(os.environ, {public_contact.TOKEN_NAME: 'test-token'}):
                with patch.object(public_contact, 'github_file') as github:
                    github.side_effect = [
                        {'content': base64.b64encode(json.dumps(contact).encode()), 'sha': old_sha},
                        {'content': {'sha': 'b' * 40}},
                    ]
                    self.assertEqual(get('/api/public-contact')['sha'], old_sha)
                    with self.assertRaises(HTTPError):
                        post('/api/public-contact', contact | {'maps': 'https://example.org/', 'sha': old_sha})
                    self.assertEqual(post('/api/public-contact', contact | {'sha': old_sha})['sha'], 'b' * 40)
                    payload = github.call_args.args[1]
                    self.assertEqual(payload['sha'], old_sha)
                    self.assertEqual(payload['branch'], 'main')
                    self.assertEqual(json.loads(base64.b64decode(payload['content'])), contact)
            oid=post('/api/action',self.order())['id'];post('/api/logout',{})
            with self.assertRaises(HTTPError):post('/api/track',dict(id=oid,phone='0000000000'))
            self.assertEqual(post('/api/track',dict(id=oid,phone='5551234567'))['status'],'new')
            with self.assertRaises(HTTPError) as ctx:client.open(Request(base+'/api/login',data=b'{}',headers={'Content-Type':'application/json','Origin':'http://evil.test'}))
            self.assertEqual(ctx.exception.code,403);ctx.exception.close()
        finally:http.shutdown();http.server_close()

if __name__=='__main__':unittest.main(verbosity=2)
