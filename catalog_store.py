import base64
import binascii
import csv
import io
import json
import re
from decimal import Decimal, InvalidOperation

from shop_config import (AUDIENCES, CATEGORIES, FIELDS, LEGACY_FIELDS, MAX_PRODUCT_PHOTO, NIKE_SOURCE_BRANDS, day, timestamp_ms)

def price_units(value):
    try:
        amount = Decimal(str(value).strip().replace(',', '.'))
        if not amount.is_finite() or amount < 0 or amount > 10_000_000 or amount * 100 != int(amount * 100):
            raise ValueError
        return int(amount * 100)
    except (InvalidOperation, ValueError):
        raise ValueError('Цена должна быть числом с точностью до копейки.') from None


def catalog(db, filters):
    terms = re.findall(r'[^\W_]+', filters.get('q', [''])[0].casefold()[:160])[:12]
    source = 'products p'
    clauses, values = ['p.active=1'], []
    identifiers = filters.get('id', [])[:50]
    if identifiers:
        if any(not re.fullmatch(r'[1-9][0-9]{0,9}', value) for value in identifiers):
            raise ValueError('Проверьте номера позиций.')
        clauses.append(f'p.id IN ({",".join("?" for _ in identifiers)})')
        values.extend(map(int, identifiers))
    model = filters.get('model', [''])[0]
    if model:
        if not re.fullmatch(r'[1-9][0-9]{0,9}', model):
            raise ValueError('Проверьте номер позиции.')
        clauses.append('p.model_id=?')
        values.append(int(model))
    if terms:
        source += ' JOIN product_search ON product_search.rowid=p.id'
        clauses.append('product_search MATCH ?')
        values.append(' AND '.join(f'"{term}"*' for term in terms))
    for field in ('category', 'brand', 'color', 'size'):
        selected = filters.get(field, [])[:40]
        if selected:
            clauses.append(f'p.{field} IN ({",".join("?" for _ in selected)})')
            values.extend(selected)
    audience = filters.get('audience', [''])[0]
    if audience in AUDIENCES:
        clauses.append("p.audience IN (?, 'unisex')")
        values.append(audience)
    for field, operator in [('min', '>='), ('max', '<=')]:
        if filters.get(field, [''])[0]:
            clauses.append(f'p.price {operator} ?')
            values.append(price_units(filters[field][0]))
    available = filters.get('availability', [])
    stock_options = [condition for key, condition in [
        ('stock', 'p.stock>0'), ('preorder', f'(p.stock=0 AND {NIKE_SOURCE_BRANDS})')
    ]
                     if key in available]
    if stock_options:
        clauses.append('(' + ' OR '.join(stock_options) + ')')
    if 'new' in available:
        clauses.append("p.created>=date('now','localtime','-30 days')")
    sorts = {
        'new': 'p.created DESC,p.id DESC',
        'popular': """COALESCE((SELECT sum(l.quantity) FROM lines l JOIN orders o
            ON o.id=l.order_id WHERE l.product_id=p.id AND o.paid=1 AND o.stage<>'отменён'),0) DESC""",
        'relevance': 'bm25(product_search,5,1,2,1)' if terms else 'p.id',
    }
    sort = filters.get('sort', ['relevance'])[0]
    if sort in ('cheap', 'expensive'):
        aggregate, direction = ('min', 'ASC') if sort == 'cheap' else ('max', 'DESC')
        # The card shows the first in-stock variant in the selected price order.
        card_price = (f'{aggregate}(CASE WHEN p.stock>0 THEN p.price END) '
                      'OVER (PARTITION BY p.model_id)')
        order = f'{card_price} {direction} NULLS LAST,p.price {direction}'
    else:
        order = sorts.get(sort, sorts['relevance'])
        if audience in ('men', 'women') and sort == 'relevance' and not terms:
            order = "(p.audience='unisex')," + order
    rows = db.execute(f'SELECT p.*, {NIKE_SOURCE_BRANDS} AS sourceable FROM {source} '
                      f'WHERE {" AND ".join(clauses)} ORDER BY {order},p.id', values)
    return [dict(row) for row in rows]


def format_price(cents):
    return f'{cents // 100}.{cents % 100:02}'


def export_products(db, fmt):
    rows = [{field: row[field] for field in FIELDS} for row in db.execute('SELECT * FROM products ORDER BY id')]
    for row in rows:
        row['price'] = format_price(row['price'])
        if fmt == 'csv':
            for field in ('name', 'description', 'brand', 'color', 'size'):
                if row[field].lstrip().startswith(('=', '+', '-', '@')):
                    row[field] = "'" + row[field]
    if fmt == 'json':
        return json.dumps(rows, ensure_ascii=False, indent=2).encode()
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode('utf-8-sig')


def validate_product(row, fmt):
    if not isinstance(row, dict) or set(row) not in (set(FIELDS), set(LEGACY_FIELDS)):
        raise ValueError('Нужны все поля шаблона, без лишних полей.')
    product = dict(row)
    if product.get('audience') not in (None, '', *AUDIENCES):
        raise ValueError('Поле audience: men, women или unisex.')
    product['audience'] = product.get('audience') or None
    for field, length in [('name', 120), ('description', 2000), ('category', 80),
                          ('brand', 60), ('color', 60), ('size', 60)]:
        value = product[field]
        if not isinstance(value, str) or len(value.strip()) > length:
            raise ValueError(f'Поле {field}: ожидается текст до {length} символов.')
        value = value.strip()
        if fmt == 'csv' and value.startswith("'") and value[1:].lstrip().startswith(('=', '+', '-', '@')):
            value = value[1:]
        product[field] = value
    if not product['name']:
        raise ValueError('Название обязательно.')
    if product['category'] not in {item for items in CATEGORIES.values() for item in items}:
        raise ValueError('Неизвестная категория.')
    product['price'] = price_units(product['price'])
    if not product['price']:
        raise ValueError('Цена должна быть больше нуля.')
    for field, minimum, maximum in [('id', 1, 2_147_483_647), ('stock', 0, 1_000_000), ('active', 0, 1)]:
        raw = product[field]
        if field == 'id' and raw in (None, ''):
            product[field] = None
            continue
        if field == 'active' and isinstance(raw, bool):
            raw = int(raw)
        if not re.fullmatch('[0-9]{1,10}', str(raw)) or not minimum <= int(raw) <= maximum:
            raise ValueError(f'Поле {field}: целое число от {minimum} до {maximum}.')
        product[field] = int(raw)
    return product


def model_key(product):
    return tuple(re.sub(r'\s*/\s*', '/', ' '.join(product[field].casefold().split()))
                 for field in ('brand', 'name', 'color'))


def model_identifier(db, product):
    identity = json.dumps(model_key(product), ensure_ascii=False)
    db.execute('''INSERT INTO catalog_models(identity,brand,name,color) VALUES (?,?,?,?)
                  ON CONFLICT(identity) DO NOTHING''', (identity, product['brand'], product['name'], product['color']))
    return db.execute('SELECT id FROM catalog_models WHERE identity=?', (identity,)).fetchone()[0]


def variant_key(product):
    size = product['size'].strip().casefold().replace(',', '.')
    return (*model_key(product), Decimal(size) if re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', size) else size)


def import_products(db, raw, fmt):
    try:
        if fmt == 'json':
            items = json.loads(raw)
            if not isinstance(items, list):
                raise ValueError
            numbered = list(enumerate(items, 1))
        else:
            parser = csv.DictReader(io.StringIO(raw), strict=True)
            if parser.fieldnames is None or sorted(parser.fieldnames) not in (sorted(FIELDS), sorted(LEGACY_FIELDS)):
                raise ValueError
            numbered = [(parser.line_num, row) for row in parser]
    except (ValueError, csv.Error, RecursionError):
        raise ValueError('Формат файла или заголовки не совпадают с шаблоном.') from None
    if not 1 <= len(numbered) <= 1000:
        raise ValueError('Файл должен содержать от 1 до 1000 товаров.')
    errors, valid = [], []
    for index, row in numbered:
        try:
            valid.append((index, validate_product(row, fmt)))
        except ValueError as error:
            errors.append({'row': index, 'message': str(error)})
    db.execute('BEGIN IMMEDIATE')
    existing = {row['id']: row for row in db.execute('SELECT id,brand,name,color,size,stock FROM products')}
    variants = {}
    for identifier, row in existing.items():
        variants.setdefault(variant_key(row), set()).add(identifier)
    reserved = {row[0] for row in db.execute('''
        SELECT DISTINCT l.product_id FROM lines l JOIN orders o ON o.id=l.order_id
        WHERE o.stage='новый' AND o.paid=0 AND o.payment_deadline IS NOT NULL
    ''')}
    imported = set()
    created = updated = stock_preserved = 0
    # Apply explicit IDs first so auto-generated IDs cannot collide with later rows.
    for index, product in sorted(valid, key=lambda entry: entry[1]['id'] is None):
        key = variant_key(product)
        matches = variants.get(key, set())
        identifier = product['id']
        try:
            if identifier is None:
                if len(matches) > 1:
                    raise ValueError('В каталоге несколько одинаковых размеров. Проверьте позиции в каталоге.')
                identifier = next(iter(matches), None)
            elif matches - {identifier}:
                raise ValueError('Этот размер уже есть в каталоге с другим ID.')
            if identifier in imported:
                raise ValueError('Позиция повторяется в файле.')
            current = existing.get(identifier)
            previous_key = variant_key(current) if current is not None else None
            if identifier in reserved and key != previous_key:
                raise ValueError('Нельзя изменить модель, бренд, цвет или размер позиции с резервом.')
        except ValueError as error:
            errors.append({'row': index, 'message': str(error)})
            continue
        product['id'] = identifier
        if current is not None:
            if previous_key == key:
                for field in ('brand', 'name', 'color', 'size'):
                    product[field] = current[field]
            else:
                variants[previous_key].remove(identifier)
            stock_preserved += product['stock'] != current['stock']
            updated += 1
        else:
            created += 1
        saved_id = save_product(db, product)
        identifier = identifier if identifier is not None else saved_id
        if current is None:
            record_stock(db, identifier, product['stock'], 'initial')
        variants.setdefault(key, set()).add(identifier)
        imported.add(identifier)
    return {'created': created, 'updated': updated, 'stock_preserved': stock_preserved,
            'errors': sorted(errors, key=lambda error: error['row']), 'total': len(numbered)}


def save_product(db, product):
    return db.execute(
        'INSERT INTO products(id,name,price,stock,category,description,active,brand,color,size,created,audience,model_id) '
        "VALUES (:id,:name,:price,:stock,:category,:description,:active,:brand,:color,:size,:created,coalesce(:audience,'unisex'),:model_id) "
        'ON CONFLICT(id) DO UPDATE SET name=excluded.name,price=excluded.price,'
        'category=excluded.category,description=excluded.description,active=excluded.active,'
        'brand=excluded.brand,color=excluded.color,size=excluded.size,model_id=excluded.model_id,'
        'audience=coalesce(:audience,products.audience)',
        {**product, 'created': day(), 'model_id': model_identifier(db, product)},
    ).lastrowid


def product_photo(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > (MAX_PRODUCT_PHOTO + 2) // 3 * 4:
        raise ValueError('Фото должно весить не больше 1,4 МБ.')
    try:
        image = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('Не удалось прочитать фото.') from None
    if len(image) > MAX_PRODUCT_PHOTO:
        raise ValueError('Фото должно весить не больше 1,4 МБ.')
    if image.startswith(b'\xff\xd8\xff'):
        return ('image/jpeg', image)
    if image.startswith(b'\x89PNG\r\n\x1a\n'):
        return ('image/png', image)
    if image.startswith(b'RIFF') and image[8:12] == b'WEBP':
        return ('image/webp', image)
    raise ValueError('Загрузите фото в формате JPG, PNG или WebP.')


def add_inventory_product(db, fields, photo):
    if not isinstance(fields, dict):
        raise ValueError('Заполните карточку товара.')
    product = validate_product({**fields, 'id': None}, 'json')
    for key, label in [('brand', 'Бренд'), ('color', 'Расцветка'), ('size', 'Размер EU')]:
        if not product[key]:
            raise ValueError(f'Заполните поле «{label}».')
    if not re.fullmatch(r'[0-9]{2}(?:[.,][0-9]{1,2})?', product['size']):
        raise ValueError('Введите размер EU числом, например 42 или 42,5.')
    product['size'] = product['size'].replace('.', ',')
    image = product_photo(photo)
    db.execute('BEGIN IMMEDIATE')
    identity = variant_key(product)
    for item in db.execute('SELECT brand,name,color,size FROM products'):
        if variant_key(item) == identity:
            raise ValueError('Такая позиция уже есть. Выберите её в форме пополнения остатков.')
    identifier = save_product(db, product)
    record_stock(db, identifier, product['stock'], 'initial')
    if image:
        db.execute('INSERT INTO product_photos VALUES (?,?,?)', (identifier, *image))
    return {'id': identifier, 'stock': product['stock']}


def receive_inventory(db, identifier, quantity):
    if type(identifier) is not int or not 1 <= identifier <= 2_147_483_647:
        raise ValueError('Выберите позицию из каталога.')
    if type(quantity) is not int or not 1 <= quantity <= 1_000_000:
        raise ValueError('Количество поставки должно быть целым числом больше нуля.')
    db.execute('BEGIN IMMEDIATE')
    row = db.execute('SELECT stock FROM products WHERE id=?', (identifier,)).fetchone()
    if not row:
        raise ValueError('Позиция больше не доступна. Обновите список.')
    stock = row['stock'] + quantity
    if stock > 1_000_000:
        raise ValueError('Получившийся остаток превышает допустимое значение.')
    db.execute('UPDATE products SET stock=? WHERE id=?', (stock, identifier))
    record_stock(db, identifier, quantity, 'delivery')
    return {'id': identifier, 'stock': stock}


def record_stock(db, product_id, quantity_delta, reason, order_id=None):
    db.execute('''INSERT INTO stock_movements(product_id,order_id,quantity_delta,reason,recorded)
                  VALUES (?,?,?,?,?)''', (product_id, order_id, quantity_delta, reason, timestamp_ms()))
