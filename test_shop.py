import base64
import datetime as dt
import http.cookiejar
import json
import secrets
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import store
from app import ROOT, make_server


def delivery_details(phone='+7 (900) 000-00-00'):
    return {
        'recipient': 'Тестовый покупатель', 'phone': phone, 'city': 'Москва',
        'destination': 'Тестовый адрес', 'delivery': 'pickup', 'payment': 'sbp',
    }


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path = Path(self.temp.name) / 'shop.sqlite3'
        store.initialize(path)
        self.db = store.connect(path)
        self.addCleanup(self.db.close)

    def test_price_uses_exact_cents(self):
        self.assertEqual(store.price_units('123,45'), 12345)
        for value in ['NaN', 'Infinity', '-1', '1.001', 'abc']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                store.price_units(value)

    def test_search_and_combined_filters(self):
        rows = store.catalog(self.db, {
            'q': ['air амортизац'], 'category': ['Городские', 'Беговые'],
            'brand': ['Nike'], 'min': ['15000'], 'max': ['16000'], 'sort': ['cheap'],
        })
        self.assertEqual([row['id'] for row in rows], [1, 5])
        preorder = store.catalog(self.db, {'availability': ['preorder']})
        self.assertIn(4, [row['id'] for row in preorder])
        self.assertTrue(all(row['brand'] in ('Nike', 'Jordan') and row['stock'] == 0 for row in preorder))
        self.assertEqual([row['id'] for row in store.catalog(self.db, {'q': ['air max'], 'size': ['43']})], [5])

    def test_demo_catalog_has_womens_models_and_size_49(self):
        rows = store.catalog(self.db, {})
        self.assertEqual(len({(row['brand'], row['name'], row['color']) for row in rows}), 28)
        women = store.catalog(self.db, {'audience': ['women']})
        men = store.catalog(self.db, {'audience': ['men']})
        self.assertEqual({row['name'] for row in women if row['audience'] == 'women'},
                         {'Air Jordan 1 Low', 'P-6000', 'V2K Run'})
        self.assertTrue(all(row['audience'] != 'women' for row in men))
        self.assertTrue(all(row['audience'] != 'men' for row in women))
        self.assertEqual(women[0]['audience'], 'women')
        self.assertTrue(all(any(row['name'] == 'Samba OG' for row in group) for group in (women, men)))
        available = store.catalog(self.db, {'size': ['49'], 'availability': ['stock']})
        self.assertEqual({row['name'] for row in available}, {'Pegasus Premium', 'Air Jordan 4 Retro OG Bred'})

    def test_price_sort_orders_cards_by_the_displayed_in_stock_variant(self):
        example = json.loads(store.export_products(self.db, 'json'))[0]
        variants = [
            {**example, 'id': None, 'name': name, 'price': price, 'size': size, 'stock': stock}
            for name, price, size, stock in [
                ('Проверочная A', '100', '41', 0),
                ('Проверочная A', '300', '42', 2),
                ('Проверочная A', '400', '43', 1),
                ('Проверочная B', '200', '43', 2),
                ('Проверочная C', '900', '43', 0),
            ]
        ]
        with self.db:
            self.assertEqual(store.import_products(self.db, json.dumps(variants), 'json')['created'], 5)

        def card_prices(sort, **filters):
            cards = {}
            for row in store.catalog(self.db, {'q': ['проверочная'], 'sort': [sort], **filters}):
                cards.setdefault(row['name'], None)
                if row['stock'] and cards[row['name']] is None:
                    cards[row['name']] = row['price']
            return list(cards.items())

        self.assertEqual(card_prices('cheap'),
                         [('Проверочная B', 20000), ('Проверочная A', 30000), ('Проверочная C', None)])
        self.assertEqual(card_prices('expensive'),
                         [('Проверочная A', 40000), ('Проверочная B', 20000), ('Проверочная C', None)])
        self.assertEqual(card_prices('cheap', size=['43']),
                         [('Проверочная B', 20000), ('Проверочная A', 40000), ('Проверочная C', None)])

    def test_import_updates_index_and_skips_invalid_rows(self):
        def upload(file):
            with self.db:
                return store.import_products(self.db, (ROOT / 'examples' / file).read_text(encoding='utf-8'), 'csv')
        self.assertEqual(upload('products-valid.csv')['created'], 2)
        result = upload('products-errors.csv')
        self.assertEqual((result['created'], result['updated']), (0, 1))
        self.assertEqual([e['row'] for e in result['errors']], [3, 4, 5, 6])
        row, = store.catalog(self.db, {'q': ['palermo'], 'size': ['42']})
        self.assertEqual((row['price'], row['stock']), (1149000, 8))
        self.assertEqual(result['stock_preserved'], 1)
        with self.db:
            exported = store.export_products(self.db, 'json').decode()
            self.assertEqual(store.import_products(self.db, exported, 'json')['updated'], len(json.loads(exported)))
        existing = next(row for row in json.loads(exported) if row['audience'] == 'women')
        del existing['audience']
        with self.db:
            self.assertEqual(store.import_products(self.db, json.dumps([existing]), 'json')['updated'], 1)
        self.assertEqual(self.db.execute('SELECT audience FROM products WHERE id=?', (existing['id'],)).fetchone()[0], 'women')

    def test_import_matches_normalized_sizes_and_reports_conflicting_ids(self):
        example = json.loads(store.export_products(self.db, 'json'))[0]
        variant = {**example, 'id': None, 'name': 'Проверочный размер', 'size': '42,5', 'stock': 3}
        with self.db:
            self.assertEqual(store.import_products(self.db, json.dumps([variant]), 'json')['created'], 1)
        updated = {**variant, 'name': '  проверочный   размер ', 'brand': 'nike', 'color': 'Белый/серый',
                   'size': '42.50', 'price': '9990', 'stock': 50}
        with self.db:
            result = store.import_products(self.db, json.dumps([updated, updated]), 'json')
        self.assertEqual((result['created'], result['updated'], result['stock_preserved']), (0, 1, 1))
        self.assertEqual([error['row'] for error in result['errors']], [2])
        position, = store.catalog(self.db, {'q': ['проверочный размер']})
        self.assertEqual((position['size'], position['stock'], position['price']), ('42,5', 3, 999000))
        with self.db:
            result = store.import_products(self.db, json.dumps([{**updated, 'id': 1000}]), 'json')
        self.assertEqual((result['created'], result['updated']), (0, 0))
        self.assertIn('другим ID', result['errors'][0]['message'])
        self.assertEqual([row['id'] for row in store.catalog(self.db, {'q': ['проверочный размер']})], [position['id']])

    def test_import_preserves_reservations_deliveries_and_released_stock(self):
        example = json.loads(store.export_products(self.db, 'json'))[0]
        before_order = {**example, 'price': '14000'}

        def current():
            return self.db.execute('SELECT price,stock FROM products WHERE id=1').fetchone()

        with self.db:
            order = store.create_order(self.db, 3, {'1': 2}, delivery_details())['id']
        self.assertEqual(current()['stock'], 10)
        with self.db:
            result = store.import_products(self.db, json.dumps([before_order]), 'json')
        self.assertEqual((result['stock_preserved'], current()['stock'], current()['price']), (1, 10, 1400000))
        self.assertEqual(store.order_details(self.db, 3, order)['lines'][0]['unit_price'], 1590000)
        with self.db:
            renamed = {**before_order, 'size': '48'}
            self.assertIn('с резервом', store.import_products(self.db, json.dumps([renamed]), 'json')['errors'][0]['message'])
        with self.db:
            store.receive_inventory(self.db, 1, 5)
        with self.db:
            store.cancel_order(self.db, 3, order)
        with self.db:
            self.assertIsNone(store.cancel_order(self.db, 3, order))
        self.assertEqual(current()['stock'], 17)
        with self.db:
            snapshot_during_reserve = {**before_order, 'id': None, 'stock': 10}
            result = store.import_products(self.db, json.dumps([snapshot_during_reserve]), 'json')
        self.assertEqual((result['updated'], result['stock_preserved'], current()['stock']), (1, 1, 17))
        with self.db:
            unpaid = store.create_order(self.db, 3, {'1': 1}, delivery_details())['id']
        deadline = store.order_details(self.db, 3, unpaid)['payment_deadline']
        with self.db:
            store.import_products(self.db, json.dumps([before_order]), 'json')
            self.db.execute('UPDATE orders SET payment_deadline=? WHERE id=4', (deadline + 1000,))
        with self.db:
            self.assertEqual(store.expire_unpaid_orders(self.db, deadline), 1)
        self.assertEqual(current()['stock'], 17)
        log = self.db.execute('''SELECT reason,quantity_delta FROM stock_movements
                                 WHERE product_id=1 ORDER BY id''').fetchall()
        self.assertEqual([tuple(row) for row in log], [
            ('initial', 12), ('reservation', -2), ('delivery', 5), ('cancelled', 2),
            ('reservation', -1), ('expired', 1),
        ])

    def test_order_rolls_back_if_later_item_is_invalid(self):
        with self.assertRaises(ValueError), self.db:
            store.create_order(self.db, 3, {'1': 2, '2': 99}, delivery_details())
        stock = self.db.execute('SELECT stock FROM products WHERE id=1').fetchone()[0]
        self.assertEqual(stock, 12)

    def test_phone_formats_normalize_and_reject_invalid_input(self):
        for phone in ('+7 (900) 000-00-00', '8 900 000 00 00', '9000000000', '79000000000'):
            with self.subTest(phone=phone):
                self.assertEqual(store.validate_checkout(delivery_details(phone))[1], '+79000000000')
        for phone in ('', '+1 900 000-00-00', '+7 900 00-00', '8 (900 000-00-00', '900-000-00-00 доб. 12', '0000000000'):
            with self.subTest(phone=phone), self.assertRaises(ValueError):
                store.validate_checkout(delivery_details(phone))

    def test_legacy_demo_order_migration_reserves_only_once(self):
        with self.db:
            for table in ('checkout_details', 'checkout_line_titles', 'order_events', 'stock_movements'):
                self.db.execute(f'DELETE FROM {table} WHERE order_id=4')
            self.db.execute('UPDATE orders SET payment_deadline=NULL WHERE id=4')
            self.db.execute('UPDATE products SET stock=stock+1 WHERE id=5')
        path = Path(self.temp.name) / 'shop.sqlite3'
        store.initialize(path)
        activated = store.order_details(self.db, 4, 4)
        store.initialize(path)
        current = store.order_details(self.db, 4, 4)
        self.assertEqual(current['payment_deadline'], activated['payment_deadline'])
        self.assertEqual(current['delivery'], 'pickup')
        self.assertEqual(self.db.execute('SELECT stock FROM products WHERE id=5').fetchone()[0], 6)
        reservations = self.db.execute('SELECT quantity_delta FROM stock_movements WHERE order_id=4').fetchall()
        self.assertEqual([row[0] for row in reservations], [-1])

    def test_order_expiry_releases_stock_and_never_reuses_order_number(self):
        with self.db:
            paid = store.create_order(self.db, 3, {'1': 1}, delivery_details())['id']
        with self.db:
            self.assertEqual(store.demo_payment(self.db, 3, paid)['paid'], 1)
        with self.db:
            unpaid = store.create_order(self.db, None, {'1': 2, '2': 1}, delivery_details(), guest_token='a' * 64)['id']
        guest = store.order_owner(self.db, unpaid, None, 'a' * 64)
        deadline = store.order_details(self.db, guest, unpaid)['payment_deadline']
        self.assertLessEqual(deadline - store.timestamp_ms(), 600000)
        with self.db:
            self.db.execute('UPDATE orders SET payment_deadline=? WHERE id=4', (deadline + 1000,))
            self.assertEqual(store.expire_unpaid_orders(self.db, deadline - 1), 0)
        with self.db:
            self.db.execute('UPDATE orders SET payment_deadline=? WHERE id=?', (store.timestamp_ms(), unpaid))
        with self.db:
            self.assertIsNone(store.demo_payment(self.db, guest, unpaid))
        with self.db:
            self.assertEqual(store.expire_unpaid_orders(self.db, deadline), 1)
        self.assertIsNone(store.order_owner(self.db, unpaid, None, 'a' * 64))
        self.assertIsNone(store.order_details(self.db, guest, unpaid))
        self.assertEqual([event['action'] for event in store.order_history(self.db, unpaid)], ['expired', 'created'])
        self.assertEqual(store.order_details(self.db, guest, unpaid, include_expired=True)['status'], 'истёк')
        self.assertEqual(store.order_details(self.db, 3, paid)['paid'], 1)
        self.assertEqual([row['stock'] for row in self.db.execute('SELECT stock FROM products WHERE id IN (1,2) ORDER BY id')],
                         [11, 3])
        with self.db:
            self.assertGreater(store.create_order(self.db, 3, {'1': 1}, delivery_details())['id'], unpaid)

    def test_reports_sum_only_paid_non_cancelled_orders(self):
        end = store.day()
        start = (dt.date.today() - dt.timedelta(days=2)).isoformat()
        data = store.reports(self.db, start, end, 'month')
        self.assertEqual(sum(row['revenue'] for row in data['sales']), 4370000)
        self.assertEqual(sum(row['cancelled'] for row in data['sales']), 1)
        self.assertEqual(data['statuses']['доставлен'], 1)
        self.assertEqual(data['new_clients'], {'registered': 2, 'first_order': 2})
        self.assertEqual(data['top'][0]['purchases'], 1)
        self.assertTrue(data['stock'][0]['low'])


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.server = make_server('127.0.0.1', 0, Path(cls.temp.name) / 'shop.sqlite3')
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.stop_server)

    @classmethod
    def stop_server(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def api(self, path, data=None, expected=200, headers=None, *, client=None):
        mime = 'application/octet-stream' if isinstance(data, bytes) else 'application/json'
        if data is not None and not isinstance(data, bytes):
            data = json.dumps(data).encode()
        request = Request(self.url + path, data=data, headers={'Content-Type': mime, **(headers or {})})
        try:
            response = (client or self.client).open(request, timeout=5)
        except HTTPError as error:
            response = error
        with closing(response):
            self.assertEqual(response.code, expected)
            raw = response.read()
            return json.loads(raw) if response.headers.get_content_type() == 'application/json' else raw

    def login(self, name, password):
        self.api('/api/login', {'email': f'{name}@demo.local', 'password': password})

    def place_order(self, payload, expected=201):
        self.api('/api/checkout')
        return self.api('/api/orders', {**payload, 'attempt': secrets.token_hex(32)}, expected=expected)

    def test_admin_summary_and_journal(self):
        summary = '/api/management/summary'
        journal = '/api/management/journal'
        self.assertIn(b'loadAdminJournal', self.api('/admin_ui.js'))
        self.api(summary, expected=401)
        self.api(journal, expected=401)
        self.login('admin', 'DemoAdmin2026')
        before = self.api(summary)
        self.assertGreater(before['low_stock_count'], 0)
        self.assertEqual(len(before['low_stock']), min(8, before['low_stock_count']))
        self.assertTrue(all(row['stock'] < before['stock_threshold'] for row in before['low_stock']))
        self.assertFalse(self.api(journal + '?from=2099-01-01T00%3A00%3A00Z')['entries'])
        self.api(journal + '?from=2026-02-30T00%3A00%3A00Z', expected=400)
        self.api(journal + '?from=2026-03-01T00%3A00%3A00Z&until=2026-02-01T00%3A00%3A00Z', expected=400)
        self.api(journal + '?kind=invalid', expected=400)

        request = {'model': 'Nike Air Max 90', 'size': '44', 'contact': 'journal@example.com',
                   'reference': 'https://www.nike.com/t/air-max-90/CN8490-100'}
        new = self.api('/api/sourcing', request, expected=201)
        source_path = f"/api/sourcing/{new['id']}"
        self.assertEqual(self.api(summary)['new_requests'], before['new_requests'] + 1)
        self.login('buyer', 'DemoBuyer2026')
        self.api(summary, expected=403)
        self.api(journal, expected=403)
        order = self.place_order({'items': {'3': 1}, 'checkout': delivery_details()})
        self.api(f"/api/orders/{order['id']}/demo-payment", {})
        self.login('admin', 'DemoAdmin2026')
        self.assertEqual(self.api(summary)['orders_to_pack'], before['orders_to_pack'] + 1)

        self.login('manager', 'DemoManager2026')
        self.api(summary, expected=403)
        self.api(journal, expected=403)
        self.api(source_path + '/advance', {'previous': 'received'})
        self.api(source_path + '/advance', {'previous': 'checking', 'quote': '24900', 'estimate': '2–4 недели'})
        self.api(source_path + '/advance', {'previous': 'agreed'})
        self.api(f"/api/management/orders/{order['id']}/ship", {})
        self.login('admin', 'DemoAdmin2026')
        self.api(source_path + '/edit', {**request, 'size': '43', 'quote': '24900', 'estimate': '2–4 недели',
                                         'revision': 0})
        after = self.api(summary)
        self.assertEqual(after['orders_to_pack'], before['orders_to_pack'])
        self.assertEqual(after['new_requests'], before['new_requests'])
        entries = self.api(journal)['entries']
        self.assertTrue(any(e['kind'] == 'order' and e['reference'] == order['id'] and e['action'] == 'ship'
                            for e in entries))
        sourcing = self.api(journal + '?kind=sourcing')['entries']
        edits = [e for e in sourcing if e['reference'] == new['id']]
        self.assertEqual([e['action'] for e in edits], ['sourcing_edit', 'sourcing_stage', 'sourcing_stage', 'sourcing_stage'])
        self.assertEqual(edits[0]['changes'], {'size': {'before': '44', 'after': '43'}})
        self.assertEqual(edits[0]['actor'], 'admin@demo.local')
        self.assertEqual(edits[1]['status'], 'purchased')
        found = self.api(journal + '?actor=MANAGER%40DEMO.LOCAL')['entries']
        self.assertTrue(any(e['reference'] == order['id'] and e['action'] == 'ship' for e in found))
        self.assertTrue(any(e['reference'] == new['id'] and e['action'] == 'sourcing_stage' for e in found))
        self.assertTrue(all(e['actor_email'] == 'manager@demo.local' for e in found))

    def test_admin_import_export_and_reports(self):
        self.login('admin', 'DemoAdmin2026')
        for example, expected in [('products-valid.csv', 0), ('products-errors.csv', 4)]:
            payload = (ROOT / 'examples' / example).read_bytes()
            result = self.api('/api/import?format=csv', payload)
            self.assertEqual(len(result['errors']), expected)
        self.assertTrue(any(row['id'] == 101 for row in self.api('/api/export?format=json')))
        self.assertEqual(len(self.api('/api/reports')['statuses']), 6)

    def test_admin_order_history_tracks_shipping_and_status_corrections(self):
        collection = '/api/management/orders'
        self.login('buyer', 'DemoBuyer2026')
        buyer = self.client
        checkout = {**delivery_details(), 'phone': '+7 921 456-78-90'}
        order = self.place_order({'items': {'3': 1}, 'checkout': checkout})
        staff_path = f"{collection}/{order['id']}"
        buyer_path = f"/api/orders/{order['id']}"
        self.api(staff_path, expected=403)
        self.api(staff_path + '/tracking', {}, expected=403)
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.login('admin', 'DemoAdmin2026')
        admin = self.client
        listed = next(row for row in self.api(collection) if row['id'] == order['id'])
        self.assertEqual((listed['status'], listed['phone']), ('новый', '+79214567890'))
        self.assertEqual([event['action'] for event in self.api(staff_path)['history']], ['created'])
        self.api(staff_path + '/correct', {
            'previous_status': 'новый', 'status': 'в доставке', 'reason': 'Исправление',
        }, expected=400)
        self.client = buyer
        self.api(buyer_path + '/demo-payment', {})
        self.api(buyer_path + '/demo-payment', {})
        self.client = admin
        self.api(staff_path + '/ship', {'carrier': 'СДЭК'}, expected=400)
        self.api(staff_path + '/ship', {'carrier': 'СДЭК', 'tracking_number': 'https://example.com'}, expected=400)
        self.assertEqual(self.api(staff_path)['status'], 'в обработке')
        shipment = {'carrier': 'СДЭК', 'tracking_number': 'RU-12345678'}
        sent = self.api(staff_path + '/ship', shipment)
        self.assertEqual((sent['status'], sent['tracking_number']), ('в доставке', shipment['tracking_number']))
        self.assertEqual([entry['action'] for entry in sent['history']], ['tracking', 'ship', 'paid', 'created'])
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.api(buyer_path, expected=404)
        self.login('manager', 'DemoManager2026')
        self.assertNotIn('history', self.api(staff_path))
        updated = self.api(staff_path + '/tracking', {**shipment, 'tracking_number': 'RU-87654321'})
        self.assertEqual(updated['tracking_number'], 'RU-87654321')
        self.api(staff_path + '/deliver', {})
        correction = {'previous_status': 'доставлен', 'status': 'в доставке', 'reason': 'Посылка ещё в пункте выдачи'}
        self.api(staff_path + '/correct', correction, expected=403)
        self.client = admin
        self.api(staff_path + '/correct', {**correction, 'reason': '  '}, expected=400)
        self.api(staff_path + '/correct', {**correction, 'status': 'отменён'}, expected=400)
        self.assertEqual(self.api(staff_path)['status'], 'доставлен')
        corrected = self.api(staff_path + '/correct', correction)
        self.api(staff_path + '/correct', correction, expected=400)
        self.assertEqual((corrected['status'], corrected['paid']), ('в доставке', 1))
        self.assertEqual([entry['action'] for entry in corrected['history']],
                         ['correct', 'deliver', 'tracking', 'tracking', 'ship', 'paid', 'created'])
        last = corrected['history'][0]
        self.assertEqual((last['previous_status'], last['status'], last['details']),
                         ('доставлен', 'в доставке', correction['reason']))
        self.assertIn('Админ', last['actor'])
        self.assertIsNotNone(dt.datetime.fromisoformat(last['created_at']).tzinfo)
        self.assertIn('RU-12345678 → СДЭК · RU-87654321', corrected['history'][2]['details'])
        self.client = buyer
        receipt = self.api(buyer_path)
        self.assertEqual((receipt['status'], receipt['carrier'], receipt['tracking_number']),
                         ('в доставке', 'СДЭК', 'RU-87654321'))
        self.assertNotIn('history', receipt)

    def test_manual_inventory_creation_photo_and_additive_delivery(self):
        photo = (ROOT / 'products' / 'air-max-90.jpg').read_bytes()
        product = {'brand': 'Test Brand', 'name': 'Manual Arrival', 'color': 'Белый', 'size': '42.5',
                   'category': 'Городские', 'audience': 'unisex', 'price': '12500', 'stock': '2',
                   'description': 'Ручная поставка', 'active': True}
        self.api('/api/inventory', expected=401)
        self.login('manager', 'DemoManager2026')
        self.api('/api/inventory', expected=403)
        self.api('/api/inventory', {'action': 'create', 'product': product}, expected=403)
        self.login('admin', 'DemoAdmin2026')
        self.api('/api/inventory', {'action': 'create', 'product': product, 'photo': 'aGVsbG8='}, expected=400)
        self.assertEqual(self.api('/api/catalog?q=Manual+Arrival')['products'], [])
        created = self.api('/api/inventory', {'action': 'create', 'product': product,
                           'photo': base64.b64encode(photo).decode('ascii')}, expected=201)
        self.api('/api/inventory', {'action': 'create', 'product': product}, expected=400)
        self.api('/api/inventory', {'action': 'receive', 'id': created['id'], 'quantity': -1}, expected=400)
        delivery = self.api('/api/inventory', {'action': 'receive', 'id': created['id'], 'quantity': 5})
        self.assertEqual(delivery['stock'], 7)
        row, = self.api('/api/catalog?q=Manual+Arrival')['products']
        self.assertEqual((row['id'], row['stock'], row['size']), (created['id'], 7, '42,5'))
        self.assertEqual(self.api(row['image']), photo)
        self.assertTrue(any(item['id'] == row['id'] for item in self.api('/api/inventory')['items']))

    def test_catalog_search_and_order_through_http(self):
        self.assertIn(b'ICYSOLE', self.api('/'))
        variant, = self.api('/api/catalog?id=1')['products']
        family = self.api(f"/api/catalog?model={variant['model_id']}")['products']
        self.assertEqual({item['id'] for item in family}, {1, 5})
        suggestions = self.api('/api/suggestions?q=Max')
        self.assertIn({'name': 'Air Max 90'}, suggestions)
        self.assertEqual(len({item['name'] for item in suggestions}), len(suggestions))
        self.api('/api/register', {'email': 'new@demo.local', 'password': 'ExamplePassword',
                                   'phone': '+7 900 000-00-00', 'city': 'Москва'})
        self.api('/api/import?format=csv', b'example', expected=403)
        self.api('/api/orders', {'4': 1}, expected=400)
        before = self.api('/api/catalog?q=Samba&size=41')['products'][0]['stock']
        order = self.place_order({'items': {'2': 1}, 'checkout': delivery_details()})
        self.assertEqual(self.api('/api/orders')[0]['id'], order['id'])
        self.assertEqual(self.api('/api/catalog?q=Samba&size=41')['products'][0]['stock'], before - 1)

    def test_checkout_requires_delivery_and_submission_key(self):
        self.login('buyer', 'DemoBuyer2026')
        initial = self.api('/api/orders')
        stock = self.api('/api/catalog?id=3')['products'][0]['stock']
        payload = {'attempt': secrets.token_hex(32), 'items': {'3': 1}, 'checkout': delivery_details()}
        self.api('/api/orders', {'3': 1}, expected=400)
        self.api('/api/orders', {**payload, 'checkout': {}}, expected=400)
        self.api('/api/orders', {**payload, 'checkout': {**delivery_details(), 'delivery': ''}}, expected=400)
        self.api('/api/orders', {**payload, 'attempt': None}, expected=400)
        self.assertEqual(self.api('/api/orders'), initial)
        self.assertEqual(self.api('/api/catalog?id=3')['products'][0]['stock'], stock)

    def test_guest_concurrent_submissions_only_reserve_once(self):
        payload = {'attempt': secrets.token_hex(32), 'items': {'1': 1}, 'checkout': delivery_details()}
        self.api('/api/orders', payload, expected=400)
        cookies = http.cookiejar.CookieJar()
        guest = build_opener(HTTPCookieProcessor(cookies))
        self.api('/api/checkout', client=guest)
        cookie_header = {'Cookie': '; '.join(f'{cookie.name}={cookie.value}' for cookie in cookies)}
        before = self.api('/api/catalog?id=1')['products'][0]['stock']
        barrier = threading.Barrier(2, timeout=5)

        def submit():
            barrier.wait()
            return self.api('/api/orders', payload, expected=201, headers=cookie_header, client=build_opener())

        with ThreadPoolExecutor(max_workers=2) as pool:
            submissions = [pool.submit(submit) for _ in range(2)]
            first, second = [submission.result() for submission in submissions]
        self.assertEqual(first, second)
        self.assertEqual(self.api('/api/catalog?id=1')['products'][0]['stock'], before - 1)
        order = self.api(f"/api/orders/{first['id']}", client=guest)
        self.assertEqual(order['lines'][0]['quantity'], 1)
        self.api('/api/checkout')
        self.api('/api/orders', payload, expected=409)

    def test_registered_retry_after_cancel_does_not_reopen_order(self):
        self.login('buyer', 'DemoBuyer2026')
        payload = {'attempt': secrets.token_hex(32), 'items': {'3': 1}, 'checkout': delivery_details()}
        stock = self.api('/api/catalog?id=3')['products'][0]['stock']
        first = self.api('/api/orders', payload, expected=201)
        self.api('/api/orders', {**payload, 'items': {'3': 2}}, expected=409)
        self.assertEqual(self.api('/api/orders', payload, expected=201), first)
        self.assertEqual(self.api('/api/catalog?id=3')['products'][0]['stock'], stock - 1)
        self.api(f"/api/orders/{first['id']}/cancel", {})
        self.assertEqual(self.api('/api/orders', payload, expected=201), first)
        self.assertEqual(self.api('/api/catalog?id=3')['products'][0]['stock'], stock)
        self.login('client', 'DemoClient2026')
        self.api('/api/orders', payload, expected=409)
        self.assertNotIn(first['id'], [order['id'] for order in self.api('/api/orders')])

    def test_seeded_demo_order_can_be_paid(self):
        self.login('client', 'DemoClient2026')
        path = '/api/orders/4'
        order = self.api(path)
        self.assertEqual((order['delivery'], order['payment'], order['paid']), ('pickup', 'sbp', 0))
        self.assertGreater(order['payment_deadline'], order['server_time'])
        stock = self.api('/api/catalog?id=5')['products'][0]['stock']
        paid = self.api(path + '/demo-payment', {})
        self.assertEqual((paid['paid'], paid['status']), (1, 'в обработке'))
        self.assertEqual(self.api('/api/catalog?id=5')['products'][0]['stock'], stock)

    def test_registration_and_login_preserve_profile_for_checkout(self):
        signup = {'email': 'PROFILE@demo.local', 'password': 'ExamplePassword',
                  'phone': '8 (900) 000-00-00', 'city': '  Казань  ', 'name': '  Алексей  '}
        self.api('/api/register', {**signup, 'phone': '+7 12'}, expected=400)
        self.api('/api/register', {**signup, 'city': '  '}, expected=400)
        self.assertIsNone(self.api('/api/session')['user'])
        self.api('/api/register', signup)
        profile = self.api('/api/session')['user']
        self.assertEqual((profile['email'], profile['phone'], profile['city'], profile['name']),
                         ('profile@demo.local', '+79000000000', 'Казань', 'Алексей'))
        self.api('/api/register', signup, expected=409)
        self.api('/api/logout', {})
        self.assertIsNone(self.api('/api/session')['user'])
        self.api('/api/login', {'email': signup['email'], 'password': 'WrongPassword'}, expected=400)
        self.assertIsNone(self.api('/api/session')['user'])
        self.login('profile', signup['password'])
        self.assertEqual(self.api('/api/session')['user'], profile)
        self.api('/api/profile', {'name': '  '}, expected=400)
        self.assertEqual(self.api('/api/profile', {'name': 'Александр'}), {'name': 'Александр'})
        self.assertEqual(self.api('/api/session')['user'], {**profile, 'name': 'Александр'})
        checkout = {**delivery_details(), 'phone': profile['phone'], 'city': 'Москва'}
        order = self.place_order({'items': {'1': 1}, 'checkout': checkout})
        self.assertEqual(self.api(f"/api/orders/{order['id']}")['city'], 'Москва')
        self.assertEqual(self.api('/api/session')['user'], {**profile, 'name': 'Александр'})

    def test_existing_account_can_sign_in_and_save_defaults_on_first_checkout(self):
        self.login('client', 'DemoClient2026')
        existing = self.api('/api/session')['user']
        self.assertEqual((existing['phone'], existing['city'], existing['name']), ('', '', 'Демо получатель'))
        checkout = {**delivery_details(), 'city': 'Тула'}
        order = self.place_order({'items': {'3': 1}, 'checkout': checkout})
        self.assertEqual(order['profile'],
                         {'phone': '+79000000000', 'city': 'Тула', 'name': checkout['recipient']})
        self.assertEqual(self.api('/api/session')['user']['city'], 'Тула')
        self.assertIn(order['id'], [row['id'] for row in self.api('/api/orders')])

    def test_password_reset_links_expire_are_single_use_and_revoke_sessions(self):
        signup = {'email': 'recovery@demo.local', 'password': 'InitialPassword',
                  'phone': '+7 900 000-00-00', 'city': 'Москва'}
        self.api('/api/register', signup)
        signed_in = self.client
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        database = Path(self.server.db_path)
        mailbox = database.with_name(database.stem + '-reset-mail')
        request = '/api/password-reset/request'
        confirm = '/api/password-reset/confirm'
        generic = self.api(request, {'email': 'unknown@demo.local'})
        self.assertFalse(mailbox.exists())
        self.assertEqual(self.api(request, {'email': signup['email']}), generic)
        letter, = mailbox.glob('*.txt')

        def token_from_letter():
            return letter.read_text(encoding='utf-8').split('#reset-password-')[1].strip()

        expired = token_from_letter()
        self.api(request, {'email': signup['email']})
        self.assertEqual(token_from_letter(), expired)
        self.api(f'/{mailbox.name}/{letter.name}', expected=404)
        with closing(store.connect(database)) as db, db:
            db.execute('UPDATE password_resets SET expires=?', (store.timestamp_ms() - 1,))
        self.api(confirm, {'token': expired, 'password': 'ReplacementPassword'}, expected=400)
        self.api(request, {'email': signup['email']})
        fresh = token_from_letter()
        self.assertNotEqual(fresh, expired)
        self.api(confirm, {'token': fresh, 'password': 'short'}, expected=400)
        self.api(confirm, {'token': fresh, 'password': 'ReplacementPassword'})
        self.api(confirm, {'token': fresh, 'password': 'OtherPassword'}, expected=400)
        self.client = signed_in
        self.assertIsNone(self.api('/api/session')['user'])
        self.api('/api/login', {'email': signup['email'], 'password': signup['password']}, expected=400)
        self.login('recovery', 'ReplacementPassword')

    def test_guest_sourcing_request_and_staff_inbox(self):
        data = {'model': 'Nike Air Max 90', 'size': '44', 'contact': 'test@example.com',
                'reference': 'https://www.nike.com/t/air-max-90-mens-shoes-bAZ6AeHT/CN8490-100'}
        self.login('manager', 'DemoManager2026')
        inbox = self.client
        before = self.api('/api/sourcing')
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.api('/api/sourcing', {**data, 'contact': ''}, expected=400)
        for invalid in ['person@', 'person@example', 'a..b@example.com', '@bad!', 'https://t.me/+invite']:
            with self.subTest(invalid=invalid):
                self.api('/api/sourcing', {**data, 'contact': invalid}, expected=400)
        for invalid in ['', 'https://www.nike.com/w/shoes-y7ok', 'https://www.nike.com/gb/t/0rLt2DHs/DQ8426-405',
                        'https://www.nike.com.evil.example/t/test', 'https://static.nike.com/a/shoe.jpg']:
            with self.subTest(invalid=invalid):
                self.api('/api/sourcing', {**data, 'reference': invalid}, expected=400)
        created = self.api('/api/sourcing', data, expected=201)
        telegram = self.api('/api/sourcing', {**data, 'contact': 'https://t.me/shop_contact/'}, expected=201)
        self.api('/api/sourcing', expected=401)
        self.client = inbox
        refreshed = self.api('/api/sourcing')
        self.assertEqual(refreshed[2:], before)
        self.assertEqual((refreshed[0]['id'], refreshed[0]['contact']), (telegram['id'], '@shop_contact'))
        record = refreshed[1]
        self.assertEqual((record['id'], record['model'], record['size']), (created['id'], data['model'], '44'))
        self.assertEqual(record['reference'], data['reference'])
        self.login('admin', 'DemoAdmin2026')
        self.assertEqual(self.api('/api/sourcing')[1], record)
        self.assertNotIn('access_hash', record)
        path = f"/api/sourcing/{created['id']}"
        headers = {'Authorization': 'Bearer ' + created['token']}
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.api(path, expected=404)
        self.api(path, expected=404, headers={'Authorization': 'Bearer ' + telegram['token']})
        self.assertEqual(self.api(path, headers=headers)['stage'], 'received')
        self.api(path + '/advance', {'previous': 'received'}, expected=401)
        self.client = inbox
        self.assertEqual(self.api(path + '/advance', {'previous': 'received'})['stage'], 'checking')
        self.api(path + '/advance', {'previous': 'received'}, expected=400)
        self.api(path + '/advance', {'previous': 'checking'}, expected=400)
        self.api(path + '/advance', {'previous': 'checking', 'quote': '24900', 'estimate': '2–4 недели'})
        self.assertEqual(self.api(path + '/advance', {'previous': 'agreed'})['stage'], 'purchased')
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        receipt = self.api(path, headers=headers)
        self.assertEqual((receipt['stage'], receipt['quote'], receipt['estimate']), ('purchased', 2490000, '2–4 недели'))
        self.assertNotIn('contact', receipt)

    def test_admin_edits_purchased_sourcing_in_place(self):
        original = {'model': 'Nike Air Max 90', 'size': '44', 'contact': 'test@example.com',
                    'reference': 'https://www.nike.com/t/air-max-90/CN8490-100', 'notes': 'Первый вариант'}
        created = self.api('/api/sourcing', original, expected=201)
        path = f"/api/sourcing/{created['id']}"
        history_path = path + '/history'
        headers = {'Authorization': 'Bearer ' + created['token']}
        changed = {'model': 'Nike Air Max 95', 'size': '43', 'contact': 'https://t.me/pair_contact',
                   'reference': 'https://www.nike.com/t/air-max-95', 'notes': 'Уточнили размер',
                   'quote': '23900,50', 'estimate': 'Три недели', 'revision': 0}
        self.api(path + '/edit', changed, expected=401)
        self.api(history_path, expected=401, headers=headers)
        self.login('admin', 'DemoAdmin2026')
        self.api(path + '/edit', changed, expected=409)
        self.assertEqual(self.api(history_path), [])
        self.api('/api/sourcing/9999999999999999/history', expected=404)
        self.login('manager', 'DemoManager2026')
        self.api(path + '/advance', {'previous': 'received'})
        self.api(path + '/advance', {'previous': 'checking', 'quote': '24900', 'estimate': '2–4 недели'})
        self.api(path + '/advance', {'previous': 'agreed'})
        self.api(path + '/edit', changed, expected=403)
        self.api(history_path, expected=403)
        self.api('/api/logout', {})
        self.login('buyer', 'DemoBuyer2026')
        self.api(path + '/edit', changed, expected=403, headers=headers)
        self.api(history_path, expected=403, headers=headers)
        self.login('admin', 'DemoAdmin2026')
        original_row = next(row for row in self.api('/api/sourcing') if row['id'] == created['id'])
        for patch in ({'contact': 'invalid'}, {'reference': 'https://example.com/t/air-max-95'},
                      {'size': ''}, {'quote': '0'}, {'estimate': ''}, {'revision': True}):
            with self.subTest(patch=patch):
                self.api(path + '/edit', {**changed, **patch}, expected=400)
        self.assertEqual(next(row for row in self.api('/api/sourcing') if row['id'] == created['id']), original_row)
        self.assertEqual(self.api(history_path), [])
        updated = self.api(path + '/edit', {**changed, 'stage': 'received', 'actor': 'other@example.com'})
        self.assertEqual(updated, {'id': created['id'], 'stage': 'purchased', 'revision': 1})
        self.api(path + '/edit', {**changed, 'size': '45'}, expected=409)
        public = self.api(path, headers=headers)
        self.assertEqual((public['model'], public['size'], public['stage'], public['quote'], public['estimate']),
                         (changed['model'], '43', 'purchased', 2390050, 'Три недели'))
        self.assertNotIn('contact', public)
        self.assertNotIn('notes', public)
        self.assertNotIn('revision', public)
        record = next(row for row in self.api('/api/sourcing') if row['id'] == created['id'])
        self.assertEqual((record['contact'], record['reference'], record['notes'], record['created']),
                         ('@pair_contact', changed['reference'], changed['notes'], original_row['created']))
        entry, = self.api(history_path)
        self.assertEqual(entry['actor'], 'admin@demo.local')
        self.assertEqual(dt.datetime.fromisoformat(entry['created_at']).utcoffset(), dt.timedelta())
        self.assertEqual(entry['changes'], {
            'model': {'before': original['model'], 'after': changed['model']},
            'size': {'before': '44', 'after': '43'},
            'reference': {'before': original['reference'], 'after': changed['reference']},
            'contact': {'before': original['contact'], 'after': '@pair_contact'},
            'notes': {'before': original['notes'], 'after': changed['notes']},
            'quote': {'before': 2490000, 'after': 2390050},
            'estimate': {'before': '2–4 недели', 'after': 'Три недели'},
        })
        unchanged = self.api(path + '/edit', {**changed, 'revision': 1, 'quote': '23900.5'})
        self.assertEqual(unchanged['revision'], 1)
        self.assertEqual(self.api(history_path), [entry])
        self.api(path + '/edit', {**changed, 'revision': 1, 'notes': ''})
        latest, earlier = self.api(history_path)
        self.assertEqual(earlier, entry)
        self.assertEqual(latest['changes'], {'notes': {'before': changed['notes'], 'after': ''}})

    def test_cancel_unpaid_guest_order_restores_stock_once_and_cannot_pay(self):
        payload = {'items': {'1': 1}, 'checkout': delivery_details()}
        before = self.api('/api/catalog?q=Air+Max&size=42')['products'][0]['stock']
        order = self.place_order(payload)
        path = f"/api/orders/{order['id']}"
        origin = self.client
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.api(path + '/cancel', {}, expected=404)
        self.client = origin
        self.assertEqual(self.api(path + '/cancel', {})['status'], 'отменён')
        self.api(path + '/cancel', {}, expected=404)
        self.api(path + '/demo-payment', {}, expected=404)
        after = self.api('/api/catalog?q=Air+Max&size=42')['products'][0]['stock']
        self.assertEqual(after, before)
        paid = self.place_order(payload)
        self.api(f"/api/orders/{paid['id']}/demo-payment", {})
        self.api(f"/api/orders/{paid['id']}/cancel", {}, expected=404)
        self.login('buyer', 'DemoBuyer2026')
        own = self.place_order(payload)
        self.assertEqual(self.api(f"/api/orders/{own['id']}/cancel", {})['status'], 'отменён')
        history = {row['id']: row['status'] for row in self.api('/api/orders')}
        self.assertEqual(history[own['id']], 'отменён')

    def test_checkout_details_and_demo_payment_are_owned_by_buyer(self):
        checkout = delivery_details()
        self.login('buyer', 'DemoBuyer2026')
        payload = {'items': {'1': 1}, 'checkout': checkout}
        self.place_order({**payload, 'checkout': {**checkout, 'payment': 'card'}}, expected=400)
        self.place_order({**payload, 'checkout': None}, expected=400)
        order = self.place_order(payload)
        path = f"/api/orders/{order['id']}"
        details = self.api(path)
        self.assertEqual((details['payment_label'], details['delivery_label'], details['paid']),
                         ('СБП', 'Пункт выдачи', 0))
        self.assertEqual(details['grand_total'], order['total'] + 29000)
        self.assertGreater(details['payment_deadline'] - details['server_time'], 590000)
        self.assertEqual(details['lines'][0]['title'], 'Nike Air Max 90 · EU 42')
        self.assertEqual(self.api(path + '/demo-payment', {})['paid'], 1)
        self.assertEqual(self.api(path)['paid'], 1)
        self.api('/api/logout', {})
        self.login('manager', 'DemoManager2026')
        self.api(path, expected=404)
        self.api(path + '/demo-payment', {}, expected=404)

    def test_guest_checkout_and_payment_without_an_account(self):
        checkout = {
            **delivery_details('8 900 000 00 00'), 'recipient': 'Тестовый гость', 'delivery': 'courier',
        }
        payload = {'items': {'1': 1}, 'checkout': checkout}
        self.api('/api/orders', {'1': 1}, expected=400)
        self.place_order({**payload, 'checkout': {**checkout, 'phone': ''}}, expected=400)
        first = self.place_order(payload)
        path = f"/api/orders/{first['id']}"
        receipt = self.api(path)
        self.assertEqual((receipt['guest'], receipt['recipient']), (1, checkout['recipient']))
        self.assertIsNone(self.api('/api/session')['user'])
        self.api('/api/orders', expected=401)
        guest = self.client
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        second = self.place_order(payload)
        self.assertNotEqual(first['id'], second['id'])
        self.api(path, expected=404)
        self.api(path + '/demo-payment', {}, expected=404)
        self.client = guest
        self.assertEqual(self.api(path + '/demo-payment', {})['paid'], 1)
        self.assertEqual(self.api(path)['paid'], 1)
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.login('buyer', 'DemoBuyer2026')
        self.assertNotIn(first['id'], [order['id'] for order in self.api('/api/orders')])
        self.api(path, expected=404)
        self.login('manager', 'DemoManager2026')
        self.assertEqual(self.api(f"/api/management/orders/{first['id']}")['recipient'], checkout['recipient'])

    def test_manager_can_fulfil_paid_orders_and_buyer_sees_current_status(self):
        collection = '/api/management/orders'
        self.api(collection, expected=401)
        self.api('/api/profile', {'name': 'Александр'}, expected=401)
        self.api('/api/register', {
            'email': 'delivery@demo.local', 'password': 'ExamplePassword',
            'phone': '89000000000', 'city': 'Москва', 'name': 'Александр',
        })
        buyer = self.client
        checkout = delivery_details()
        order = self.place_order({'items': {'3': 1}, 'checkout': checkout})
        path = f"{collection}/{order['id']}"
        buyer_path = f"/api/orders/{order['id']}"
        self.api(collection, expected=403)
        self.api(path, expected=403)
        self.api(path + '/ship', {}, expected=403)
        self.client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.login('manager', 'DemoManager2026')
        employee = self.client
        listed = next(row for row in self.api(collection) if row['id'] == order['id'])
        self.assertEqual((listed['status'], listed['paid']), ('новый', 0))
        details = self.api(path)
        self.assertEqual(details['destination'], checkout['destination'])
        self.assertEqual(details['lines'][0]['quantity'], 1)
        self.api(path + '/ship', {}, expected=400)
        self.api(path + '/deliver', {}, expected=400)
        self.client = buyer
        self.assertEqual(self.api(buyer_path + '/demo-payment', {})['status'], 'в обработке')
        self.assertEqual(self.api('/api/orders')[0]['status'], 'в обработке')
        self.client = employee
        self.api(path + '/deliver', {}, expected=400)
        self.assertEqual(self.api(path + '/ship', {})['status'], 'в доставке')
        self.assertGreaterEqual(self.api('/api/reports')['statuses']['в доставке'], 1)
        self.api(path + '/ship', {}, expected=400)
        self.client = buyer
        self.assertEqual(self.api(buyer_path)['status'], 'в доставке')
        self.client = employee
        self.assertEqual(self.api(path + '/deliver', {})['status'], 'доставлен')
        self.api(path + '/deliver', {}, expected=400)
        self.client = buyer
        self.assertEqual(self.api('/api/orders')[0]['status'], 'доставлен')

    def test_role_boundaries(self):
        self.api('/api/reports', expected=401)
        self.login('buyer', 'DemoBuyer2026')
        self.api('/api/reports', expected=403)
        self.api('/api/export', expected=403)
        self.login('manager', 'DemoManager2026')
        self.api('/api/reports')
        self.api('/api/export')
        self.api('/api/import', b'example', expected=403)
        self.api('/api/logout', {})
        self.assertIsNone(self.api('/api/session')['user'])


if __name__ == '__main__':
    unittest.main()
