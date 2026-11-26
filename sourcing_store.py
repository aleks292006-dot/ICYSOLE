import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
from urllib.parse import urlsplit

from catalog_store import price_units
from shop_config import CONTACT_EMAIL, SOURCING_STAGES, TELEGRAM_CONTACT, day


class SourcingConflict(ValueError):
    pass


def sourcing_fields(data):
    values = {}
    for name, label, limit, required in [
        ('model', 'Модель', 160, True), ('size', 'Размер EU', 20, True),
        ('reference', 'Ссылка на товар с Nike США', 500, True), ('contact', 'Контакт', 120, True),
        ('notes', 'Комментарий', 700, False),
    ]:
        value = data.get(name, '')
        if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
            raise ValueError(f'Проверьте поле «{label}».')
        values[name] = value.strip()
    reference = values['reference']
    try:
        url = urlsplit(reference)
        valid = (
            not any(char.isspace() or ord(char) < 32 for char in reference)
            and url.scheme == 'https'
            and url.netloc.lower() in ('www.nike.com', 'nike.com')
            and re.fullmatch(r'/(?:us/)?t/[A-Za-z0-9-]+(?:/[A-Za-z0-9-]+)?/?', url.path)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError('Вставьте ссылку на страницу кроссовок с Nike США. Например, https://www.nike.com/t/…')
    contact = values['contact']
    telegram = TELEGRAM_CONTACT.fullmatch(contact)
    if telegram:
        values['contact'] = '@' + (telegram[1] or telegram[2])
    else:
        local = contact.partition('@')[0]
        if not CONTACT_EMAIL.fullmatch(contact) or len(local) > 64 or local.startswith('.') or local.endswith('.') or '..' in local:
            raise ValueError('Укажите почту в формате name@example.com или Telegram в формате @username либо t.me/username.')
    return values


def sourcing_terms(data):
    quote = price_units(data.get('quote'))
    estimate = data.get('estimate')
    if not quote or not isinstance(estimate, str) or not 1 <= len(estimate.strip()) <= 100:
        raise ValueError('Укажите согласованную цену и срок.')
    return quote, estimate.strip()


def create_sourcing_request(db, data):
    values = sourcing_fields(data)
    token = secrets.token_hex(32)
    identifier = db.execute(
        '''INSERT INTO sourcing_requests(model,size,reference,contact,notes,created,access_hash)
           VALUES (:model,:size,:reference,:contact,:notes,:created,:access_hash)''',
        {**values, 'created': day(), 'access_hash': hashlib.sha256(token.encode()).hexdigest()},
    ).lastrowid
    return {'id': identifier, 'token': token}


def sourcing_status(db, identifier, token):
    if not re.fullmatch(r'[0-9a-f]{64}', token):
        return None
    row = db.execute('SELECT id,model,size,stage,quote,estimate,access_hash FROM sourcing_requests WHERE id=?',
                     (identifier,)).fetchone()
    if not row or not row['access_hash'] or not hmac.compare_digest(row['access_hash'], hashlib.sha256(token.encode()).hexdigest()):
        return None
    public = dict(row)
    del public['access_hash']
    return public


def edit_purchased_sourcing(db, identifier, data, actor):
    revision = data.get('revision')
    if type(revision) is not int or not 0 <= revision < 2**53:
        raise ValueError('Обновите список и заново откройте заявку.')
    db.execute('BEGIN IMMEDIATE')
    row = db.execute('''
        SELECT stage,revision,model,size,reference,contact,notes,quote,estimate
        FROM sourcing_requests WHERE id=?
    ''', (identifier,)).fetchone()
    if not row:
        return None
    if row['stage'] != 'purchased':
        raise SourcingConflict('Редактировать можно заявку со статусом «Выкуплена».')
    if row['revision'] != revision:
        raise SourcingConflict('Заявку уже изменили. Закройте форму и откройте её заново.')
    values = sourcing_fields(data)
    quote, estimate = sourcing_terms(data)
    values.update(quote=quote, estimate=estimate)
    changes = {field: {'before': row[field], 'after': value}
               for field, value in values.items() if row[field] != value}
    if not changes:
        return {'id': identifier, 'stage': row['stage'], 'revision': revision}
    db.execute('''
        UPDATE sourcing_requests SET model=:model,size=:size,reference=:reference,contact=:contact,notes=:notes,
            quote=:quote,estimate=:estimate,revision=revision+1 WHERE id=:id
    ''', {**values, 'id': identifier})
    db.execute('''
        INSERT INTO sourcing_edits(request_id,revision,actor,created_at,changes) VALUES (?,?,?,?,?)
    ''', (identifier, revision + 1, actor, dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
          json.dumps(changes, ensure_ascii=False)))
    return {'id': identifier, 'stage': row['stage'], 'revision': revision + 1}


def sourcing_edit_history(db, identifier):
    rows = db.execute('''
        SELECT e.actor,e.created_at,e.changes FROM sourcing_requests r
        LEFT JOIN sourcing_edits e ON e.request_id=r.id WHERE r.id=? ORDER BY e.revision DESC
    ''', (identifier,)).fetchall()
    if not rows:
        return None
    return [{'actor': row['actor'], 'created_at': row['created_at'], 'changes': json.loads(row['changes'])}
            for row in rows if row['changes'] is not None]


def advance_sourcing(db, identifier, data, actor):
    db.execute('BEGIN IMMEDIATE')
    row = db.execute('SELECT stage FROM sourcing_requests WHERE id=?', (identifier,)).fetchone()
    if not row:
        return None
    current = SOURCING_STAGES.index(row['stage'])
    if row['stage'] != data.get('previous') or current == len(SOURCING_STAGES) - 1:
        raise ValueError('Статус уже изменился. Обновите список заявок.')
    target = SOURCING_STAGES[current + 1]
    if target == 'agreed':
        quote, estimate = sourcing_terms(data)
        db.execute('UPDATE sourcing_requests SET stage=?,quote=?,estimate=? WHERE id=?',
                   (target, quote, estimate, identifier))
    else:
        db.execute('UPDATE sourcing_requests SET stage=? WHERE id=?', (target, identifier))
    db.execute('''
        INSERT INTO sourcing_stage_events(request_id,actor,created_at,previous_stage,stage) VALUES (?,?,?,?,?)
    ''', (identifier, actor, dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), row['stage'], target))
    return {'id': identifier, 'stage': target}
