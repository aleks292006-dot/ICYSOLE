import datetime as dt
import re
import sqlite3
from contextlib import closing

from accounts_store import add_user, issue_password_reset, login, register_user, reset_password, save_profile_name, valid_password
from catalog_expansion import MODELS, WOMEN_MODELS, install_catalog_expansion, install_women_catalog
from catalog_store import add_inventory_product, catalog, export_products, import_products, model_identifier, price_units, receive_inventory, record_stock
from orders_store import (
    CheckoutConflict, cancel_order, change_order_fulfillment, create_order, demo_payment, expire_unpaid_orders,
    managed_orders, open_guest_checkout, order_details, order_history, order_owner, record_order_event,
    valid_guest_checkout, validate_checkout,
)
from shop_config import CATEGORIES, DELIVERY, GUEST_EMAIL, LOW_STOCK, ORDER_STATUS, PAYMENTS, PAYMENT_TIMEOUT_MS, STATUSES, day, timestamp_ms
from sourcing_store import (
    SourcingConflict, advance_sourcing, create_sourcing_request, edit_purchased_sourcing,
    sourcing_edit_history, sourcing_status,
)


ORIGINAL_IMAGES = {
    ('Nike', 'Air Max 90', 'Белый / серый'): 'air-max-90',
    ('adidas', 'Samba OG', 'Белый / чёрный'): 'samba-og',
    ('PUMA', 'Speedcat OG', 'Чёрный / белый'): 'speedcat-og',
    ('Jordan', 'Air Jordan 1 Mid', 'Голубой / белый'): 'air-jordan-1-mid',
    ('Nike', 'Pegasus 41', 'Чёрный / белый'): 'pegasus-41',
    ('adidas', 'Ultraboost 5 Strung', 'Чёрный / белый'): 'ultraboost-5-strung',
    **{(brand, name, color): slug for brand, name, _, color, _, _, slug, _ in MODELS},
}
PRODUCT_IMAGES = {
    **ORIGINAL_IMAGES,
    **{(brand, name, color): slug for brand, name, _, color, _, _, slug, _ in WOMEN_MODELS},
}


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


def initialize(path):
    with closing(connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users(
                id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, salt BLOB NOT NULL,
                password BLOB NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','manager','user')),
                created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS user_profiles(
                user_id INTEGER PRIMARY KEY REFERENCES users(id),
                phone TEXT NOT NULL, city TEXT NOT NULL, display_name TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS sessions(
                token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                expires TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS password_resets(
                user_id INTEGER PRIMARY KEY REFERENCES users(id),
                token_hash TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS catalog_models(
                id INTEGER PRIMARY KEY, identity TEXT NOT NULL UNIQUE,
                brand TEXT NOT NULL, name TEXT NOT NULL, color TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS products(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, price INTEGER NOT NULL CHECK(price>0),
                stock INTEGER NOT NULL CHECK(stock>=0), category TEXT NOT NULL, description TEXT NOT NULL,
                active INTEGER NOT NULL CHECK(active IN (0,1)), brand TEXT NOT NULL,
                color TEXT NOT NULL, size TEXT NOT NULL, created TEXT NOT NULL,
                audience TEXT NOT NULL DEFAULT 'unisex' CHECK (audience IN ('men','women','unisex')),
                model_id INTEGER REFERENCES catalog_models(id));
            CREATE VIRTUAL TABLE IF NOT EXISTS product_search USING fts5(
                name, description, brand, category, content='products', content_rowid='id');
            CREATE TABLE IF NOT EXISTS product_photos(
                product_id INTEGER PRIMARY KEY REFERENCES products(id), mime TEXT NOT NULL, image BLOB NOT NULL);
            CREATE TRIGGER IF NOT EXISTS products_ai AFTER INSERT ON products BEGIN
                INSERT INTO product_search(rowid,name,description,brand,category)
                VALUES (new.id,new.name,new.description,new.brand,new.category);
            END;
            CREATE TRIGGER IF NOT EXISTS products_au AFTER UPDATE ON products BEGIN
                INSERT INTO product_search(product_search,rowid,name,description,brand,category)
                VALUES ('delete',old.id,old.name,old.description,old.brand,old.category);
                INSERT INTO product_search(rowid,name,description,brand,category)
                VALUES (new.id,new.name,new.description,new.brand,new.category);
            END;
            CREATE TABLE IF NOT EXISTS orders(
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), day TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('новый','в обработке','отменён','доставлен')),
                paid INTEGER NOT NULL CHECK(paid IN (0,1)), total INTEGER NOT NULL CHECK(total>=0),
                payment_deadline INTEGER, shipped_at TEXT,
                carrier TEXT NOT NULL DEFAULT '', tracking_number TEXT NOT NULL DEFAULT '',
                stage TEXT NOT NULL DEFAULT 'новый');
            CREATE TABLE IF NOT EXISTS order_events(
                id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                action TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL,
                previous_status TEXT, status TEXT, details TEXT NOT NULL, actor_email TEXT);
            CREATE INDEX IF NOT EXISTS order_events_order ON order_events(order_id,id);
            CREATE TABLE IF NOT EXISTS order_number(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS lines(
                order_id INTEGER REFERENCES orders(id), product_id INTEGER REFERENCES products(id),
                quantity INTEGER NOT NULL, unit_price INTEGER NOT NULL,
                PRIMARY KEY(order_id,product_id));
            CREATE TABLE IF NOT EXISTS stock_movements(
                id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
                order_id INTEGER REFERENCES orders(id), quantity_delta INTEGER NOT NULL,
                reason TEXT NOT NULL, recorded INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS stock_movements_product ON stock_movements(product_id,id);
            CREATE INDEX IF NOT EXISTS orders_day ON orders(day);
            CREATE INDEX IF NOT EXISTS orders_user_day ON orders(user_id,day);
            CREATE TABLE IF NOT EXISTS checkout_details(
                order_id INTEGER PRIMARY KEY REFERENCES orders(id),
                recipient TEXT NOT NULL, phone TEXT NOT NULL, city TEXT NOT NULL,
                destination TEXT NOT NULL, delivery TEXT NOT NULL, fee INTEGER NOT NULL,
                payment TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS checkout_attempts(
                attempt TEXT PRIMARY KEY, owner TEXT NOT NULL, fingerprint TEXT NOT NULL,
                order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id));
            CREATE TABLE IF NOT EXISTS checkout_line_titles(
                order_id INTEGER NOT NULL REFERENCES orders(id), product_id INTEGER NOT NULL,
                title TEXT NOT NULL, PRIMARY KEY(order_id,product_id));
            CREATE TABLE IF NOT EXISTS guest_orders(
                order_id INTEGER PRIMARY KEY REFERENCES orders(id),
                token_hash TEXT NOT NULL, expires TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS guest_orders_token ON guest_orders(token_hash);
            CREATE TABLE IF NOT EXISTS guest_checkout_sessions(
                token_hash TEXT PRIMARY KEY, expires TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sourcing_requests(
                id INTEGER PRIMARY KEY, model TEXT NOT NULL, size TEXT NOT NULL,
                reference TEXT NOT NULL, contact TEXT NOT NULL, notes TEXT NOT NULL,
                created TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'received',
                access_hash TEXT, quote INTEGER, estimate TEXT NOT NULL DEFAULT '',
                revision INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS sourcing_edits(
                request_id INTEGER NOT NULL REFERENCES sourcing_requests(id),
                revision INTEGER NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL, changes TEXT NOT NULL,
                PRIMARY KEY(request_id,revision));
            CREATE TABLE IF NOT EXISTS sourcing_stage_events(
                id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES sourcing_requests(id),
                actor TEXT NOT NULL, created_at TEXT NOT NULL, previous_stage TEXT NOT NULL, stage TEXT NOT NULL);
        """)
        db.execute('BEGIN IMMEDIATE')
        if 'display_name' not in {row['name'] for row in db.execute('PRAGMA table_info(user_profiles)')}:
            db.execute("ALTER TABLE user_profiles ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
        if 'actor_email' not in {row['name'] for row in db.execute('PRAGMA table_info(order_events)')}:
            db.execute('ALTER TABLE order_events ADD COLUMN actor_email TEXT')
        order_columns = {row['name'] for row in db.execute('PRAGMA table_info(orders)')}
        if 'shipped_at' not in order_columns:
            db.execute('ALTER TABLE orders ADD COLUMN shipped_at TEXT')
            db.execute("UPDATE orders SET status='в обработке' WHERE status='новый' AND paid=1")
        for column in ('carrier', 'tracking_number'):
            if column not in order_columns:
                db.execute(f"ALTER TABLE orders ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if 'stage' not in order_columns:
            db.execute("ALTER TABLE orders ADD COLUMN stage TEXT NOT NULL DEFAULT 'новый'")
            db.execute("""UPDATE orders SET stage=CASE
                WHEN status='новый' AND paid=1 THEN 'в обработке'
                WHEN status='в обработке' AND shipped_at IS NOT NULL THEN 'в доставке'
                ELSE status END""")
        sourcing_columns = {row['name'] for row in db.execute('PRAGMA table_info(sourcing_requests)')}
        for column, definition in (
            ('stage', "TEXT NOT NULL DEFAULT 'received'"), ('access_hash', 'TEXT'),
            ('quote', 'INTEGER'), ('estimate', "TEXT NOT NULL DEFAULT ''"),
            ('revision', 'INTEGER NOT NULL DEFAULT 0'),
        ):
            if column not in sourcing_columns:
                db.execute(f'ALTER TABLE sourcing_requests ADD COLUMN {column} {definition}')
        product_columns = {row['name'] for row in db.execute('PRAGMA table_info(products)')}
        if 'audience' not in product_columns:
            db.execute("ALTER TABLE products ADD COLUMN audience TEXT NOT NULL DEFAULT 'unisex' "
                       "CHECK (audience IN ('men','women','unisex'))")
        if 'model_id' not in product_columns:
            db.execute('ALTER TABLE products ADD COLUMN model_id INTEGER REFERENCES catalog_models(id)')
        db.execute('CREATE INDEX IF NOT EXISTS products_model ON products(model_id)')
        if 'payment_deadline' not in order_columns:
            db.execute('ALTER TABLE orders ADD COLUMN payment_deadline INTEGER')
            db.execute('''
                UPDATE orders SET payment_deadline=? WHERE status='новый' AND paid=0
                AND EXISTS (SELECT 1 FROM checkout_details WHERE order_id=orders.id)
            ''', (timestamp_ms() + PAYMENT_TIMEOUT_MS,))
        db.execute("CREATE INDEX IF NOT EXISTS pending_deadline ON orders(payment_deadline) WHERE stage='новый' AND paid=0")
        db.execute('INSERT OR IGNORE INTO order_number SELECT 1,coalesce(max(id),0) FROM orders')
        load_demo_data(db)
        products_without_model = db.execute('SELECT id,brand,name,color FROM products WHERE model_id IS NULL ORDER BY id').fetchall()
        for product in products_without_model:
            db.execute('UPDATE products SET model_id=? WHERE id=?', (model_identifier(db, product), product['id']))
        db.execute('''INSERT INTO stock_movements(product_id,quantity_delta,reason,recorded)
                      SELECT p.id,p.stock,'initial',? FROM products p
                      WHERE NOT EXISTS (SELECT 1 FROM stock_movements m WHERE m.product_id=p.id)''',
                   (timestamp_ms(),))
        activate_demo_order(db)


def load_demo_data(db):
    if db.execute('SELECT 1 FROM users LIMIT 1').fetchone():
        if db.execute("SELECT 1 FROM products WHERE brand='Nike' AND name='Air Max 90'").fetchone():
            install_catalog_expansion(db, day())
            install_women_catalog(db, day(), ORIGINAL_IMAGES)
        return
    add_user(db, 'admin@demo.local', 'DemoAdmin2026', 'admin')
    add_user(db, 'manager@demo.local', 'DemoManager2026', 'manager')
    first = add_user(db, 'buyer@demo.local', 'DemoBuyer2026')
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    second = add_user(db, 'client@demo.local', 'DemoClient2026', created=yesterday)
    products = [
        ('Air Max 90', 1590000, 12, 'Городские', 'Повседневные кроссовки с видимой амортизацией Air.', 'Nike', 'Белый / серый', '42'),
        ('Samba OG', 1290000, 3, 'Ретро', 'Низкий силуэт с замшевой накладкой и резиновой подошвой.', 'adidas', 'Белый / чёрный', '41'),
        ('Speedcat OG', 1190000, 18, 'Ретро', 'Низкие замшевые кроссовки в автоспортивном стиле.', 'PUMA', 'Чёрный / белый', '40'),
        ('Air Jordan 1 Mid', 1790000, 0, 'Баскетбольные', 'Средняя высота и классический баскетбольный силуэт.', 'Jordan', 'Голубой / белый', '43'),
        ('Air Max 90', 1590000, 7, 'Городские', 'Повседневные кроссовки с видимой амортизацией Air.', 'Nike', 'Белый / серый', '43'),
        ('Pegasus 41', 1490000, 4, 'Беговые', 'Дышащий верх и упругая амортизация для ежедневных пробежек.', 'Nike', 'Чёрный / белый', '42'),
        ('Samba OG', 1290000, 1, 'Ретро', 'Низкий силуэт с замшевой накладкой и резиновой подошвой.', 'adidas', 'Белый / чёрный', '42'),
        ('Speedcat OG', 1190000, 2, 'Ретро', 'Низкие замшевые кроссовки в автоспортивном стиле.', 'PUMA', 'Чёрный / белый', '41'),
        ('Air Jordan 1 Mid', 1790000, 2, 'Баскетбольные', 'Средняя высота и классический баскетбольный силуэт.', 'Jordan', 'Голубой / белый', '42'),
        ('Ultraboost 5 Strung', 1890000, 0, 'Беговые', 'Текстильный верх Strung и мягкая подошва для бега.', 'adidas', 'Чёрный / белый', '44'),
    ]
    db.executemany(
        'INSERT INTO products(name,price,stock,category,description,active,brand,color,size,created) VALUES(?,?,?,?,?,1,?,?,?,?)',
        [(*product, day()) for product in products],
    )
    for user, date, status, paid, product, quantity in [
        (second, yesterday, 'доставлен', 1, 1, 2), (first, day(), 'в обработке', 1, 3, 1),
        (first, day(), 'отменён', 0, 2, 1), (second, day(), 'новый', 0, 5, 1),
    ]:
        price = db.execute('SELECT price FROM products WHERE id=?', (product,)).fetchone()[0]
        order = db.execute('INSERT INTO orders(user_id,day,status,paid,total,stage) VALUES (?,?,?,?,?,?)',
                           (user, date, status, paid, price * quantity, status)).lastrowid
        db.execute('INSERT INTO lines VALUES (?,?,?,?)', (order, product, quantity, price))
    install_catalog_expansion(db, day())
    install_women_catalog(db, day(), ORIGINAL_IMAGES)


def activate_demo_order(db):
    # Order 4 is the unpaid example from the original seed, which did not reserve stock.
    example = db.execute('''
        SELECT o.id,l.product_id,p.brand,p.name,p.size FROM orders o
        JOIN users u ON u.id=o.user_id JOIN lines l ON l.order_id=o.id
        JOIN products p ON p.id=l.product_id
        WHERE o.id=4 AND u.email='client@demo.local' AND o.stage='новый' AND o.paid=0
          AND o.payment_deadline IS NULL AND l.product_id=5 AND l.quantity=1
          AND p.active=1 AND p.stock>=1
          AND (SELECT count(*) FROM lines WHERE order_id=o.id)=1
          AND NOT EXISTS (SELECT 1 FROM checkout_details WHERE order_id=o.id)
          AND NOT EXISTS (SELECT 1 FROM stock_movements WHERE order_id=o.id)
    ''').fetchone()
    if not example:
        return
    order, product = example['id'], example['product_id']
    db.execute('UPDATE products SET stock=stock-1 WHERE id=?', (product,))
    record_stock(db, product, -1, 'reservation', order)
    db.execute('UPDATE orders SET payment_deadline=? WHERE id=?', (timestamp_ms() + PAYMENT_TIMEOUT_MS, order))
    db.execute('INSERT INTO checkout_details VALUES (?,?,?,?,?,?,?,?)',
               (order, 'Демо получатель', '+79000000000', 'Москва', 'Демонстрационный пункт выдачи',
                'pickup', DELIVERY['pickup']['fee'], 'sbp'))
    db.execute('INSERT INTO checkout_line_titles VALUES (?,?,?)',
               (order, product, f"{example['brand']} {example['name']} · EU {example['size']}"))
    record_order_event(db, order, 'created', 'Покупатель', status='новый')


def reports(db, start, end, period):
    if dt.date.fromisoformat(start) > dt.date.fromisoformat(end):
        raise ValueError('Начало периода позже окончания.')
    if period not in ('day', 'month'):
        raise ValueError('Выберите группировку по дням или месяцам.')
    bounds = (start, end)
    grouping = 'day' if period == 'day' else 'substr(day,1,7)'
    paid = "paid=1 AND stage<>'отменён'"
    sales = db.execute(f'''
        SELECT {grouping} AS period,count(*) AS orders,
               sum(CASE WHEN {paid} THEN total ELSE 0 END) AS revenue,
               round(avg(CASE WHEN {paid} THEN total END)) AS average,
               sum(CASE WHEN {paid} THEN 1 ELSE 0 END) AS paid,
               sum(stage='отменён') AS cancelled
        FROM orders WHERE day BETWEEN ? AND ? GROUP BY 1 ORDER BY 1''', bounds)
    statuses = dict(db.execute(
        f'SELECT {ORDER_STATUS},count(*) FROM orders o WHERE day BETWEEN ? AND ? GROUP BY 1', bounds))
    stock = db.execute('SELECT id,name,brand,size,stock,stock<? AS low FROM products ORDER BY stock,id', (LOW_STOCK,))
    new_clients = db.execute('''
        SELECT count(*) AS registered, count(CASE WHEN first_day BETWEEN ? AND ? THEN 1 END) AS first_order
        FROM users u LEFT JOIN (
            SELECT user_id,min(day) AS first_day FROM orders WHERE stage NOT IN ('отменён','истёк') GROUP BY user_id
        ) o ON u.id=o.user_id WHERE role='user' AND email<>? AND created BETWEEN ? AND ?
    ''', (*bounds, GUEST_EMAIL, *bounds)).fetchone()
    top = db.execute(f'''
        SELECT email,count(*) AS purchases,sum(total) AS amount
        FROM orders JOIN users ON users.id=orders.user_id
        WHERE {paid} AND email<>? AND day BETWEEN ? AND ? GROUP BY user_id ORDER BY amount DESC,purchases DESC,email LIMIT 20
    ''', (GUEST_EMAIL, *bounds))
    return {
        'sales': [dict(row) for row in sales], 'statuses': {status: statuses.get(status, 0) for status in STATUSES},
        'stock': [dict(row) for row in stock], 'new_clients': dict(new_clients),
        'top': [dict(row) for row in top], 'low_stock': LOW_STOCK,
    }
