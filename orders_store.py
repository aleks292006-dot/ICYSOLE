import datetime as dt
import hashlib
import json
import re
import secrets

from accounts_store import normalize_phone
from catalog_store import record_stock
from shop_config import (DELIVERY, FULFILLMENT_STAGES, GUEST_EMAIL, ORDER_STATUS, PAYMENTS, PAYMENT_TIMEOUT_MS, STATUSES, day, timestamp_ms)

class CheckoutConflict(ValueError):
    pass


def create_order(db, user_id, items, checkout, guest_token=None, attempt=None):
    if user_id is None and not guest_token:
        raise ValueError('Откройте страницу оформления заказа заново.')
    checkout = validate_checkout(checkout)
    if not isinstance(items, dict) or not 1 <= len(items) <= 50:
        raise ValueError('Добавьте от 1 до 50 позиций.')
    for key, quantity in items.items():
        if not re.fullmatch('[1-9][0-9]{0,9}', key) or type(quantity) is not int or not 1 <= quantity <= 99:
            raise ValueError('Проверьте количество товаров.')
    db.execute('BEGIN IMMEDIATE')
    if attempt:
        owner = f'guest:{guest_token_hash(guest_token)}' if guest_token else f'user:{user_id}'
        # The fingerprint describes the buyer's submission. Current prices or fees can change after it succeeds.
        submission = json.dumps([items, checkout[:5], checkout[6]], sort_keys=True).encode()
        fingerprint = hashlib.sha256(submission).hexdigest()
        existing = db.execute('''
            SELECT a.owner,a.fingerprint,o.id,o.total FROM checkout_attempts a
            JOIN orders o ON o.id=a.order_id WHERE a.attempt=?
        ''', (attempt,)).fetchone()
        if existing:
            if existing['owner'] != owner or existing['fingerprint'] != fingerprint:
                raise CheckoutConflict('Эта попытка оформления уже использована. Откройте оформление заново.')
            return checkout_result(db, existing['id'], existing['total'], user_id)
    if user_id is None:
        guest = db.execute('SELECT id FROM users WHERE email=?', (GUEST_EMAIL,)).fetchone()
        user_id = guest['id'] if guest else db.execute(
            "INSERT INTO users(email,salt,password,role,created) VALUES (?,?,?,'user',?)",
            (GUEST_EMAIL, secrets.token_bytes(16), secrets.token_bytes(32), day()),
        ).lastrowid
    lines, titles, total = [], [], 0
    for key, quantity in items.items():
        row = db.execute('SELECT * FROM products WHERE id=? AND active=1', (int(key),)).fetchone()
        if not row or row['stock'] < quantity:
            raise ValueError('Этого размера нет на складе в указанном количестве.')
        db.execute('UPDATE products SET stock=stock-? WHERE id=?', (quantity, row['id']))
        lines.append((row['id'], quantity, row['price']))
        titles.append((row['id'], f"{row['brand']} {row['name']} · EU {row['size']}"))
        total += quantity * row['price']
    db.execute('UPDATE order_number SET last_id=max(last_id,(SELECT coalesce(max(id),0) FROM orders))+1')
    order = db.execute('SELECT last_id FROM order_number').fetchone()[0]
    db.execute('INSERT INTO orders(id,user_id,day,status,paid,total,payment_deadline) VALUES (?,?,?,?,0,?,?)',
               (order, user_id, day(), STATUSES[0], total, timestamp_ms() + PAYMENT_TIMEOUT_MS))
    record_order_event(db, order, 'created', 'Гость' if guest_token else 'Покупатель', status='новый')
    db.executemany('INSERT INTO lines VALUES (?,?,?,?)', [(order, *line) for line in lines])
    for product_id, quantity, _ in lines:
        record_stock(db, product_id, -quantity, 'reservation', order)
    db.execute('INSERT INTO checkout_details VALUES (?,?,?,?,?,?,?,?)', (order, *checkout))
    db.executemany('INSERT INTO checkout_line_titles VALUES (?,?,?)', [(order, *title) for title in titles])
    if not guest_token:
        recipient, phone, city, *_ = checkout
        db.execute('''
            INSERT INTO user_profiles(user_id,phone,city,display_name) VALUES (?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
                phone=coalesce(nullif(user_profiles.phone,''),excluded.phone),
                city=coalesce(nullif(user_profiles.city,''),excluded.city),
                display_name=coalesce(nullif(user_profiles.display_name,''),excluded.display_name)
        ''', (user_id, phone, city, recipient[:80]))
    if guest_token:
        expires = dt.datetime.utcnow() + dt.timedelta(days=7)
        db.execute('INSERT INTO guest_orders VALUES (?,?,?)',
                   (order, guest_token_hash(guest_token), expires.isoformat()))
    if attempt:
        db.execute('INSERT INTO checkout_attempts VALUES (?,?,?,?)', (attempt, owner, fingerprint, order))
    return checkout_result(db, order, total, None if guest_token else user_id)


def checkout_result(db, order_id, total, user_id):
    result = {'id': order_id, 'total': total}
    if user_id is not None:
        result['profile'] = dict(db.execute(
            'SELECT phone,city,display_name AS name FROM user_profiles WHERE user_id=?', (user_id,)
        ).fetchone())
    return result


def validate_checkout(data):
    if not isinstance(data, dict):
        raise ValueError('Заполните данные доставки.')
    fields = {}
    for name, label, limit in [('recipient', 'Имя получателя', 120), ('phone', 'Телефон', 32),
                               ('city', 'Город', 100), ('destination', 'Адрес', 240),
                               ('delivery', 'Доставка', 20), ('payment', 'Оплата', 20)]:
        value = data.get(name)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
            raise ValueError(f'Проверьте поле «{label}».')
        fields[name] = value.strip()
    fields['phone'] = normalize_phone(fields['phone'])
    delivery, payment = fields['delivery'], fields['payment']
    if delivery not in DELIVERY or payment not in PAYMENTS:
        raise ValueError('Выберите доступный способ доставки и оплаты.')
    return (fields['recipient'], fields['phone'], fields['city'], fields['destination'],
            delivery, DELIVERY[delivery]['fee'], payment)


def order_details(db, user_id, order_id, include_expired=False):
    row = db.execute(f'''
        SELECT o.id,o.day,{ORDER_STATUS} AS status,o.paid,o.total,o.payment_deadline,o.carrier,o.tracking_number,
               d.recipient,d.phone,d.city,d.destination,d.delivery,d.fee,d.payment,
               EXISTS (SELECT 1 FROM guest_orders g WHERE g.order_id=o.id) AS guest
        FROM orders o LEFT JOIN checkout_details d ON d.order_id=o.id
        WHERE o.id=? AND o.user_id=? AND (? OR o.stage<>'истёк')
    ''', (order_id, user_id, include_expired)).fetchone()
    if not row:
        return None
    lines = db.execute('''
        SELECT coalesce(t.title,p.brand || ' ' || p.name || ' · EU ' || p.size) AS title,l.quantity,l.unit_price
        FROM lines l JOIN products p ON p.id=l.product_id
        LEFT JOIN checkout_line_titles t ON t.order_id=l.order_id AND t.product_id=l.product_id
        WHERE l.order_id=? ORDER BY l.product_id
    ''', (order_id,))
    return {
        **dict(row), 'lines': [dict(line) for line in lines],
        'server_time': timestamp_ms(),
        'delivery_label': DELIVERY.get(row['delivery'], {}).get('label'),
        'payment_label': PAYMENTS.get(row['payment']),
        'grand_total': row['total'] + (row['fee'] or 0),
    }


def order_owner(db, order_id, user_id, guest_token):
    if guest_token:
        guest = db.execute('''
            SELECT orders.user_id FROM guest_orders JOIN orders ON orders.id=guest_orders.order_id
            WHERE order_id=? AND token_hash=? AND expires>? AND orders.stage<>'истёк'
        ''', (order_id, guest_token_hash(guest_token), dt.datetime.utcnow().isoformat())).fetchone()
        if guest:
            return guest['user_id']
    return user_id


def guest_token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def valid_guest_checkout(db, token):
    if not token:
        return False
    key = guest_token_hash(token)
    now = dt.datetime.utcnow().isoformat()
    return db.execute('''
        SELECT 1 FROM guest_checkout_sessions WHERE token_hash=? AND expires>?
        UNION ALL SELECT 1 FROM guest_orders WHERE token_hash=? AND expires>? LIMIT 1
    ''', (key, now, key, now)).fetchone() is not None


def open_guest_checkout(db, token):
    if not valid_guest_checkout(db, token):
        token = secrets.token_hex(32)
    now = dt.datetime.utcnow()
    db.execute('DELETE FROM guest_checkout_sessions WHERE expires<=?', (now.isoformat(),))
    db.execute('INSERT OR REPLACE INTO guest_checkout_sessions VALUES (?,?)',
               (guest_token_hash(token), (now + dt.timedelta(days=7)).isoformat()))
    return token


def demo_payment(db, user_id, order_id):
    db.execute('BEGIN IMMEDIATE')
    changed = db.execute('''
        UPDATE orders SET paid=1,status='в обработке',stage='в обработке'
        WHERE id=? AND user_id=? AND stage='новый' AND paid=0 AND payment_deadline>?
        AND EXISTS (SELECT 1 FROM checkout_details WHERE order_id=orders.id AND payment='sbp')
    ''', (order_id, user_id, timestamp_ms()))
    order = order_details(db, user_id, order_id)
    if changed.rowcount:
        record_order_event(db, order_id, 'paid', 'Гость' if order['guest'] else 'Покупатель',
                           previous_status='новый', status='в обработке')
    return order if order and order['paid'] and order['payment'] == 'sbp' else None


def managed_orders(db):
    rows = db.execute(f'''
        SELECT o.id,o.day,{ORDER_STATUS} AS status,o.paid,o.total+coalesce(d.fee,0) AS total,
               d.city,d.recipient,d.phone
        FROM orders o LEFT JOIN checkout_details d ON d.order_id=o.id ORDER BY o.id DESC
    ''')
    return [dict(row) for row in rows]


def record_order_event(db, order_id, action, actor, previous_status=None, status=None, details='', actor_email=None):
    db.execute('''
        INSERT INTO order_events(order_id,action,actor,created_at,previous_status,status,details,actor_email)
        VALUES (?,?,?,?,?,?,?,?)
    ''', (order_id, action, actor, dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
          previous_status, status, details, actor_email))


def order_history(db, order_id):
    rows = db.execute('''
        SELECT action,actor,created_at,previous_status,status,details
        FROM order_events WHERE order_id=? ORDER BY id DESC
    ''', (order_id,))
    return [dict(row) for row in rows]


def tracking_fields(data, optional=False):
    carrier = data.get('carrier', '')
    number = data.get('tracking_number', '')
    if not isinstance(carrier, str) or not isinstance(number, str):
        raise ValueError('Проверьте службу доставки и трек-номер.')
    carrier, number = carrier.strip(), number.strip()
    if optional and not carrier and not number:
        return None
    if not 1 <= len(carrier) <= 80 or re.search(r'[\x00-\x1f\x7f]', carrier):
        raise ValueError('Укажите службу доставки длиной до 80 символов.')
    if not re.fullmatch(r'(?=.{1,64}$)(?=.*[A-Za-z0-9])[A-Za-z0-9 ._-]+', number):
        raise ValueError('Введите трек-номер до 64 символов. Допустимы латинские буквы, цифры, пробел, точка, дефис и подчёркивание.')
    return carrier, number


def change_order_fulfillment(db, order_id, action, data, staff):
    db.execute('BEGIN IMMEDIATE')
    order = db.execute(f'''
        SELECT {ORDER_STATUS} AS status,o.paid,o.shipped_at,o.carrier,o.tracking_number
        FROM orders o WHERE o.id=?
    ''', (order_id,)).fetchone()
    if not order or not order['paid'] or order['status'] not in FULFILLMENT_STAGES:
        raise ValueError('Изменить доставку можно у оплаченного заказа.')
    previous = order['status']
    role = 'Админ' if staff['role'] == 'admin' else 'Менеджер'
    actor = f"{staff['name'] or staff['email']} ({role})"
    shipping = None
    reason = ''
    if action == 'ship':
        if previous != 'в обработке':
            raise ValueError('Заказ уже передан в доставку. Откройте его заново.')
        target = 'в доставке'
        shipping = tracking_fields(data, optional=True)
    elif action == 'deliver':
        if previous != 'в доставке':
            raise ValueError('Отметить вручение можно у заказа в доставке.')
        target = 'доставлен'
    elif action == 'correct':
        target = data.get('status')
        reason = data.get('reason')
        if previous != data.get('previous_status'):
            raise ValueError('Статус уже изменился. Откройте заказ заново.')
        if target not in FULFILLMENT_STAGES or target == previous:
            raise ValueError('Выберите другой этап доставки.')
        if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500 or '\x00' in reason:
            raise ValueError('Укажите причину исправления длиной от 3 до 500 символов.')
        reason = reason.strip()
    elif action == 'tracking':
        if previous not in ('в доставке', 'доставлен'):
            raise ValueError('Указать трек-номер можно после передачи в доставку.')
        target = previous
        shipping = tracking_fields(data)
    else:
        raise ValueError('Действие с заказом недоступно.')
    if target != previous:
        stored_status = 'доставлен' if target == 'доставлен' else 'в обработке'
        shipped_at = None if target == 'в обработке' else order['shipped_at'] or dt.datetime.utcnow().isoformat()
        db.execute('UPDATE orders SET status=?,shipped_at=?,stage=? WHERE id=?',
                   (stored_status, shipped_at, target, order_id))
        record_order_event(db, order_id, action, actor, previous_status=previous, status=target, details=reason,
                           actor_email=staff['email'])
    if shipping and shipping != (order['carrier'], order['tracking_number']):
        db.execute('UPDATE orders SET carrier=?,tracking_number=? WHERE id=?', (*shipping, order_id))
        updated = ' · '.join(shipping)
        if order['tracking_number']:
            updated = f"{order['carrier']} · {order['tracking_number']} → {updated}"
        record_order_event(db, order_id, 'tracking', actor, details=updated, actor_email=staff['email'])


def release_order_stock(db, orders, reason):
    for order_id, in orders:
        lines = db.execute('SELECT product_id,quantity FROM lines WHERE order_id=?', (order_id,)).fetchall()
        for product_id, quantity in lines:
            db.execute('UPDATE products SET stock=stock+? WHERE id=?', (quantity, product_id))
            record_stock(db, product_id, quantity, reason, order_id)


def cancel_order(db, user_id, order_id):
    db.execute('BEGIN IMMEDIATE')
    result = db.execute("""
        UPDATE orders SET status='отменён',stage='отменён'
        WHERE id=? AND user_id=? AND stage='новый' AND paid=0 AND payment_deadline>?
    """, (order_id, user_id, timestamp_ms()))
    if not result.rowcount:
        return None
    release_order_stock(db, [(order_id,)], 'cancelled')
    order = order_details(db, user_id, order_id)
    record_order_event(db, order_id, 'cancelled', 'Гость' if order['guest'] else 'Покупатель',
                       previous_status='новый', status='отменён')
    return order


def expire_unpaid_orders(db, now=None):
    now = timestamp_ms() if now is None else now
    expired = "SELECT id FROM orders WHERE stage='новый' AND paid=0 AND payment_deadline<=?"
    if not db.execute(expired + ' LIMIT 1', (now,)).fetchone():
        return 0
    db.execute('BEGIN IMMEDIATE')
    orders = [(row['id'],) for row in db.execute(expired, (now,))]
    release_order_stock(db, orders, 'expired')
    db.executemany("UPDATE orders SET status='отменён',stage='истёк' WHERE id=?", orders)
    for order_id, in orders:
        record_order_event(db, order_id, 'expired', 'Система', previous_status='новый', status='истёк')
    return len(orders)
