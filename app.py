import argparse
import hashlib
import json
import logging
import sqlite3
import time
from contextlib import closing
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import store
from admin_store import admin_journal, admin_summary


ROOT = Path(__file__).resolve().parent
MAX_UPLOAD = 2 * 1024 * 1024
PRODUCT_ASSETS = {f'/products/{slug}.jpg': (f'products/{slug}.jpg', 'image/jpeg')
                  for slug in store.PRODUCT_IMAGES.values()}
SESSION_CLEAR_HEADER = ('Set-Cookie', 'session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0')


def account_email(value):
    if not isinstance(value, str):
        return None
    email = value.strip().lower()
    if len(email) <= 120 and store.re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        return email


def write_reset_letter(server, email, token):
    database = Path(server.db_path)
    mailbox = database.with_name(database.stem + '-reset-mail')
    mailbox.mkdir(mode=0o700, parents=True, exist_ok=True)
    recipient = hashlib.sha256(email.encode()).hexdigest()[:24]
    letter = mailbox / f'{recipient}.txt'
    pending = letter.with_suffix('.tmp')
    url = f'http://127.0.0.1:{server.server_port}/#reset-password-{token}'
    pending.write_text(f'Восстановление пароля ICYSOLE\nПочта: {email}\n\n'
                       f'Ссылка для нового пароля (действует 15 минут):\n{url}\n', encoding='utf-8')
    pending.replace(letter)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def send_data(self, status, body, content_type, headers=()):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def answer(self, payload, status=200, headers=()):
        self.send_data(status, json.dumps(payload, ensure_ascii=False).encode(),
                       'application/json; charset=utf-8', headers)

    def body(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise ValueError('Некорректный размер запроса.') from None
        if not 0 < length <= MAX_UPLOAD:
            raise ValueError('Размер файла или запроса должен быть от 1 байта до 2 МиБ.')
        return self.rfile.read(length).decode('utf-8-sig')

    def object_body(self):
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            raise ValueError('Ожидается JSON.')
        payload = json.loads(self.body())
        if not isinstance(payload, dict):
            raise ValueError('Ожидается объект JSON.')
        return payload

    def cookies(self):
        try:
            return SimpleCookie(self.headers.get('Cookie', ''))
        except CookieError:
            return SimpleCookie()

    def identity(self, db, cookie):
        token = cookie['session'].value if 'session' in cookie else None
        user = db.execute('''
            SELECT u.id,u.email,u.role,coalesce(p.phone,'') AS phone,coalesce(p.city,'') AS city,
                   coalesce(nullif(p.display_name,''),(
                       SELECT substr(d.recipient,1,80) FROM orders o JOIN checkout_details d ON d.order_id=o.id
                       WHERE o.user_id=u.id ORDER BY o.id DESC LIMIT 1
                   ),'') AS name
            FROM users u JOIN sessions s ON u.id=s.user_id LEFT JOIN user_profiles p ON p.user_id=u.id
            WHERE s.token=? AND s.expires>?
        ''', (token, store.dt.datetime.utcnow().isoformat())).fetchone()
        return dict(user) if user else None, token

    def dispatch(self):
        url = urlsplit(self.path)
        try:
            if len(url.query) >= 8000:
                raise ValueError
            query = parse_qs(url.query, max_num_fields=300)
        except ValueError:
            self.answer({'error': 'Слишком много параметров запроса.'}, 400)
            return
        static = {
            '/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
            '/ui.js': ('ui.js', 'text/javascript'),
            '/examples/products-valid.csv': ('examples/products-valid.csv', 'text/csv'),
            '/examples/products-errors.csv': ('examples/products-errors.csv', 'text/csv'),
            '/icy-hero.png': ('icy-hero.png', 'image/png'),
            **{f'/{name}_ui.js': (f'{name}_ui.js', 'text/javascript')
               for name in ('core', 'catalog', 'sourcing', 'orders', 'admin')},
            **PRODUCT_ASSETS,
        }
        if self.command == 'GET' and url.path in static:
            file, mime = static[url.path]
            if not (ROOT / file).is_file():
                self.answer({'error': 'Файл не найден.'}, 404)
                return
            self.send_data(200, (ROOT / file).read_bytes(), mime if mime.startswith('image/') else mime + '; charset=utf-8')
            return
        if self.command == 'POST' and self.headers.get('Sec-Fetch-Site') not in (None, 'same-origin'):
            self.answer({'error': 'Запрос отклонён.'}, 403)
            return
        try:
            with closing(store.connect(self.server.db_path)) as db:
                with db:
                    store.expire_unpaid_orders(db)
                with db:
                    result = self.route(db, url.path, query)
            if result is not None:
                self.answer(*result)
        except (ValueError, UnicodeError, RecursionError) as error:
            self.answer({'error': str(error)}, 400)
        except sqlite3.IntegrityError:
            self.answer({'error': 'Запись с такими данными уже есть или нарушает ограничения базы.'}, 409)
        except sqlite3.Error:
            self.answer({'error': 'База данных временно недоступна.'}, 503)

    def route(self, db, path, query):
        method = self.command
        cookie = self.cookies()
        user, token = self.identity(db, cookie)
        guest_token = cookie['guest_checkout'].value if 'guest_checkout' in cookie else ''
        if not store.re.fullmatch('[0-9a-f]{64}', guest_token):
            guest_token = None
        if method == 'GET' and path == '/api/session':
            return ({'user': user},)
        if method == 'POST' and path == '/api/profile':
            if not user:
                return ({'error': 'Войдите, чтобы изменить имя.'}, 401)
            return (store.save_profile_name(db, user['id'], self.object_body().get('name')),)
        if method == 'GET' and path == '/api/checkout':
            options = {'delivery': store.DELIVERY, 'payments': store.PAYMENTS}
            if user:
                return (options,)
            guest_token = store.open_guest_checkout(db, guest_token)
            return (options, 200, [('Set-Cookie',
                                    f'guest_checkout={guest_token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800')])
        if method == 'GET' and path in ('/api/catalog', '/api/suggestions'):
            products = store.catalog(db, query)
            if path.endswith('suggestions'):
                names = list(dict.fromkeys(row['name'] for row in products))[:6]
                return ([{'name': name} for name in names],)
            facets = {field: [row[0] for row in db.execute(
                f"SELECT DISTINCT {field} FROM products WHERE active=1 AND {field}<>'' ORDER BY {field}")]
                for field in ('brand', 'size', 'color')}
            photos = {}
            for row in db.execute('''
                SELECT p.id,p.model_id FROM product_photos f
                JOIN products p ON p.id=f.product_id WHERE p.active=1 ORDER BY p.id
            '''):
                photos.setdefault(row['model_id'], row['id'])
            for product in products:
                key = (product['brand'], product['name'], product['color'])
                if product['model_id'] in photos:
                    product['image'] = f"/products/photos/{photos[product['model_id']]}"
                elif key in store.PRODUCT_IMAGES:
                    product['image'] = f'/products/{store.PRODUCT_IMAGES[key]}.jpg'
            return ({'products': products, 'categories': store.CATEGORIES, 'facets': facets},)
        photo_route = store.re.fullmatch(r'/products/photos/([1-9][0-9]{0,9})', path)
        if method == 'GET' and photo_route:
            photo = db.execute('''
                SELECT f.mime,f.image FROM product_photos f JOIN products p ON p.id=f.product_id
                WHERE p.id=? AND p.active=1
            ''', (int(photo_route[1]),)).fetchone()
            if not photo:
                return ({'error': 'Фото не найдено.'}, 404)
            self.send_data(200, photo['image'], photo['mime'])
            return None
        if path == '/api/inventory':
            if not user or user['role'] != 'admin':
                return ({'error': 'Ручное управление каталогом доступно администратору.'}, 403 if user else 401)
            if method == 'GET':
                rows = db.execute('SELECT id,brand,name,color,size,stock,active FROM products ORDER BY brand,name,id')
                categories = [name for names in store.CATEGORIES.values() for name in names]
                return ({'items': [dict(row) for row in rows], 'categories': categories},)
            if method == 'POST':
                data = self.object_body()
                if data.get('action') == 'create':
                    return (store.add_inventory_product(db, data.get('product'), data.get('photo')), 201)
                if data.get('action') == 'receive':
                    return (store.receive_inventory(db, data.get('id'), data.get('quantity')),)
                raise ValueError('Выберите добавление позиции или пополнение остатков.')
        if method == 'POST' and path in ('/api/login', '/api/register'):
            data = self.object_body()
            email, password = account_email(data.get('email')), data.get('password')
            if not email or not store.valid_password(password):
                raise ValueError('Введите корректную почту и пароль длиной от 8 до 128 символов.')
            if path.endswith('register'):
                db.execute('BEGIN IMMEDIATE')
                if db.execute('SELECT 1 FROM users WHERE email=?', (email,)).fetchone():
                    return ({'error': 'На эту почту уже зарегистрирован аккаунт.'}, 409)
                store.register_user(db, email, password, data.get('phone'), data.get('city'), data.get('name'))
            if token:
                db.execute('DELETE FROM sessions WHERE token=?', (token,))
            token = store.login(db, email, password)
            return ({'ok': True}, 200, [('Set-Cookie', f'session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800')])
        if method == 'POST' and path == '/api/logout':
            db.execute('DELETE FROM sessions WHERE token=?', (token,))
            return ({'ok': True}, 200, [SESSION_CLEAR_HEADER])
        if method == 'POST' and path == '/api/password-reset/request':
            email = account_email(self.object_body().get('email'))
            if not email:
                raise ValueError('Введите корректный адрес электронной почты.')
            reset_token = store.issue_password_reset(db, email)
            if reset_token:
                try:
                    write_reset_letter(self.server, email, reset_token)
                except OSError:
                    db.rollback()
                    return ({'error': 'Не удалось сохранить ссылку. Попробуйте позже.'}, 503)
            return ({'ok': True},)
        if method == 'POST' and path == '/api/password-reset/confirm':
            data = self.object_body()
            store.reset_password(db, data.get('token'), data.get('password'))
            return ({'ok': True}, 200, [SESSION_CLEAR_HEADER])
        if path == '/api/sourcing':
            if method == 'POST':
                return (store.create_sourcing_request(db, self.object_body()), 201)
            if method == 'GET':
                if not user or user['role'] not in ('admin', 'manager'):
                    return ({'error': 'Заявки доступны сотрудникам магазина.'}, 403 if user else 401)
                rows = db.execute('''SELECT id,model,size,reference,contact,notes,created,stage,quote,estimate,revision
                                     FROM sourcing_requests ORDER BY id DESC LIMIT 200''')
                return ([dict(row) for row in rows],)
        sourcing_route = store.re.fullmatch(r'/api/sourcing/([1-9][0-9]{0,15})(?:/(advance|edit|history))?', path)
        if sourcing_route:
            identifier = int(sourcing_route[1])
            if method == 'GET' and sourcing_route[2] == 'history':
                if not user or user['role'] != 'admin':
                    return ({'error': 'История исправлений доступна администратору.'}, 403 if user else 401)
                history = store.sourcing_edit_history(db, identifier)
                return (history,) if history is not None else ({'error': 'Заявка недоступна.'}, 404)
            elif method == 'POST' and sourcing_route[2] == 'edit':
                if not user or user['role'] != 'admin':
                    return ({'error': 'Исправлять выкупленные заявки может администратор.'}, 403 if user else 401)
                try:
                    status = store.edit_purchased_sourcing(db, identifier, self.object_body(), user['email'])
                except store.SourcingConflict as error:
                    return ({'error': str(error)}, 409)
            elif method == 'POST' and sourcing_route[2] == 'advance':
                if not user or user['role'] not in ('admin', 'manager'):
                    return ({'error': 'Управление заявками доступно сотрудникам.'}, 403 if user else 401)
                status = store.advance_sourcing(db, identifier, self.object_body(), user['email'])
            elif method == 'GET' and not sourcing_route[2]:
                authorization = self.headers.get('Authorization', '')
                status = store.sourcing_status(db, identifier, authorization.removeprefix('Bearer '))
            else:
                return ({'error': 'Действие недоступно.'}, 405)
            return (status,) if status else ({'error': 'Заявка недоступна.'}, 404)
        if method == 'GET' and path in ('/api/management/summary', '/api/management/journal'):
            if not user or user['role'] != 'admin':
                return ({'error': 'Раздел доступен администратору.'}, 403 if user else 401)
            return (admin_summary(db) if path.endswith('/summary') else admin_journal(db, query),)
        manage_route = store.re.fullmatch(
            r'/api/management/orders/([1-9][0-9]{0,15})(?:/(ship|deliver|tracking|correct))?', path)
        if path == '/api/management/orders' or manage_route:
            if not user or user['role'] not in ('admin', 'manager'):
                return ({'error': 'Управление заказами доступно сотрудникам магазина.'}, 403 if user else 401)
            if method == 'GET' and path == '/api/management/orders':
                return (store.managed_orders(db),)
            if manage_route:
                identifier = int(manage_route[1])
                action = manage_route[2]
                if action == 'correct' and user['role'] != 'admin':
                    return ({'error': 'Исправлять статус может администратор.'}, 403)
                if method == 'GET' and not action:
                    db.execute('BEGIN')
                owner = db.execute('SELECT user_id FROM orders WHERE id=?', (identifier,)).fetchone()
                if not owner:
                    return ({'error': 'Заказ не найден.'}, 404)
                if method == 'POST' and action:
                    store.change_order_fulfillment(db, identifier, action, self.object_body(), user)
                elif method != 'GET' or action:
                    return ({'error': 'Действие недоступно.'}, 405)
                order = store.order_details(db, owner['user_id'], identifier, include_expired=True)
                if order and user['role'] == 'admin':
                    order['history'] = store.order_history(db, identifier)
                return (order,) if order else ({'error': 'Заказ не найден.'}, 404)
            return ({'error': 'Действие недоступно.'}, 405)
        if path == '/api/orders' and method in ('GET', 'POST'):
            if method == 'POST':
                data = self.object_body()
                checkout = data.get('checkout')
                if not isinstance(checkout, dict):
                    raise ValueError('Заполните данные доставки.')
                attempt = data.get('attempt')
                if not isinstance(attempt, str) or not store.re.fullmatch('[0-9a-f]{64}', attempt):
                    raise ValueError('Откройте страницу оформления заказа заново.')
                if not user and not store.valid_guest_checkout(db, guest_token):
                    return ({'error': 'Откройте страницу оформления заказа заново.'}, 400)
                try:
                    order = store.create_order(db, user['id'] if user else None, data.get('items'), checkout,
                                               guest_token=None if user else guest_token, attempt=attempt)
                except store.CheckoutConflict as error:
                    return ({'error': str(error)}, 409)
                return (order, 201)
            if not user:
                return ({'error': 'Войдите, чтобы открыть историю заказов.'}, 401)
            rows = db.execute(f'''
                SELECT o.id,o.day,{store.ORDER_STATUS} AS status,o.paid,o.total+coalesce(d.fee,0) AS total
                FROM orders o LEFT JOIN checkout_details d ON d.order_id=o.id
                WHERE o.user_id=? AND o.stage<>'истёк' ORDER BY o.id DESC
            ''', (user['id'],))
            return ([dict(row) for row in rows],)
        order_route = store.re.fullmatch(r'/api/orders/([1-9][0-9]{0,15})(/demo-payment|/cancel)?', path)
        if order_route:
            identifier = int(order_route[1])
            owner = store.order_owner(db, identifier, user['id'] if user else None, guest_token)
            if owner is None:
                return ({'error': 'Заказ недоступен в этом браузере.'}, 404)
            if method == 'POST' and order_route[2] == '/demo-payment':
                order = store.demo_payment(db, owner, identifier)
            elif method == 'POST' and order_route[2] == '/cancel':
                order = store.cancel_order(db, owner, identifier)
            elif method == 'GET' and not order_route[2]:
                order = store.order_details(db, owner, identifier)
            else:
                return ({'error': 'Действие недоступно.'}, 405)
            return (order,) if order else ({'error': 'Заказ недоступен.'}, 404)
        if path in ('/api/reports', '/api/import', '/api/export'):
            if not user:
                return ({'error': 'Войдите в систему.'}, 401)
            allowed = ('admin',) if path == '/api/import' else ('admin', 'manager')
            if user['role'] not in allowed:
                return ({'error': 'У вашей роли нет доступа к этому действию.'}, 403)
            if path == '/api/reports' and method == 'GET':
                end = query.get('end', [store.day()])[0]
                start = query.get('start', [end[:7] + '-01'])[0]
                return (store.reports(db, start, end, query.get('period', ['day'])[0]),)
            fmt = query.get('format', ['csv'])[0]
            if fmt not in ('csv', 'json'):
                raise ValueError('Выберите CSV или JSON.')
            if path == '/api/import' and method == 'POST':
                if self.headers.get('Content-Type', '').split(';')[0] != 'application/octet-stream':
                    raise ValueError('Выберите файл для импорта.')
                return (store.import_products(db, self.body(), fmt),)
            if path == '/api/export' and method == 'GET':
                mime = 'text/csv' if fmt == 'csv' else 'application/json'
                self.send_data(200, store.export_products(db, fmt), mime + '; charset=utf-8',
                               [('Content-Disposition', f'attachment; filename="products.{fmt}"')])
                return None
        return ({'error': 'Страница не найдена.'}, 404)


class ShopServer(ThreadingHTTPServer):
    last_sweep = 0

    def service_actions(self):
        now = time.monotonic()
        if now - self.last_sweep < 1:
            return
        self.last_sweep = now
        try:
            with closing(store.connect(self.db_path)) as db, db:
                store.expire_unpaid_orders(db)
        except sqlite3.Error:
            logging.exception('Не удалось снять просроченный резерв.')


def make_server(host, port, db_path):
    store.initialize(db_path)
    with closing(store.connect(db_path)) as db, db:
        store.expire_unpaid_orders(db)
    server = ShopServer((host, port), Handler)
    server.db_path = db_path
    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Магазин кроссовок ICYSOLE')
    parser.add_argument('--port', default=8765, type=int)
    parser.add_argument('--db', default=ROOT / 'icysole.sqlite3', type=Path)
    args = parser.parse_args()
    with make_server('127.0.0.1', args.port, args.db) as server:
        print(f'Откройте http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
