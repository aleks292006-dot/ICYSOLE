import datetime as dt
import json
import re

from shop_config import FULFILLMENT_STAGES, LOW_STOCK, SOURCING_STAGES


def admin_summary(db):
    db.execute('BEGIN')
    orders = db.execute('SELECT count(*) FROM orders WHERE paid=1 AND stage=?',
                        (FULFILLMENT_STAGES[0],)).fetchone()[0]
    requests = db.execute('SELECT count(*) FROM sourcing_requests WHERE stage=?',
                          (SOURCING_STAGES[0],)).fetchone()[0]
    inventory = db.execute('''
        SELECT brand,name,size,stock,count(*) OVER () AS total
        FROM products WHERE active=1 AND stock<? ORDER BY stock,id LIMIT 8
    ''', (LOW_STOCK,)).fetchall()
    return {
        'orders_to_pack': orders, 'new_requests': requests, 'stock_threshold': LOW_STOCK,
        'low_stock_count': inventory[0]['total'] if inventory else 0,
        'low_stock': [{key: row[key] for key in ('brand', 'name', 'size', 'stock')} for row in inventory],
    }


def utc_boundary(value):
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.000)?Z', value):
        raise ValueError('Проверьте даты в фильтре.')
    try:
        return dt.datetime.fromisoformat(value[:-1]).replace(tzinfo=dt.timezone.utc).isoformat(timespec='seconds')
    except ValueError:
        raise ValueError('Проверьте даты в фильтре.') from None


def admin_journal(db, query):
    actor = query.get('actor', [''])[0].strip()
    kind = query.get('kind', [''])[0]
    from_date = query.get('from', [''])[0]
    until = query.get('until', [''])[0]
    offset = query.get('offset', ['0'])[0]
    if len(actor) > 120 or kind not in ('', 'order', 'sourcing') or not re.fullmatch('[0-9]{1,7}', offset):
        raise ValueError('Проверьте параметры журнала.')
    start = utc_boundary(from_date) if from_date else ''
    end = utc_boundary(until) if until else ''
    if start and end and start >= end:
        raise ValueError('Дата начала должна быть не позже даты окончания.')
    filters, parameters = [], []
    if actor:
        db.create_function('casefold', 1, str.casefold)
        filters.append("instr(casefold(actor),?) > 0 OR instr(casefold(coalesce(actor_email,'')),?) > 0")
        parameters.extend([actor.casefold(), actor.casefold()])
    for column, operator, value in [('kind', '=', kind), ('created_at', '>=', start), ('created_at', '<', end)]:
        if value:
            filters.append(f'{column} {operator} ?')
            parameters.append(value)
    where = 'WHERE ' + ' AND '.join(f'({clause})' for clause in filters) if filters else ''
    limit = 30
    rows = db.execute(f'''
        SELECT kind,reference,action,actor,actor_email,created_at,previous_status,status,details,changes FROM (
            SELECT 'order' AS kind,order_id AS reference,action,actor,actor_email,created_at,previous_status,status,
                   details,NULL AS changes,id AS sequence
            FROM order_events
            UNION ALL
            SELECT 'sourcing',request_id,'sourcing_stage',actor,actor,created_at,previous_stage,stage,'',NULL,id
            FROM sourcing_stage_events
            UNION ALL
            SELECT 'sourcing',request_id,'sourcing_edit',actor,actor,created_at,NULL,NULL,'',changes,revision
            FROM sourcing_edits
        ) {where}
        ORDER BY created_at DESC,kind,reference DESC,(action='sourcing_edit') DESC,sequence DESC,action
        LIMIT ? OFFSET ?
    ''', (*parameters, limit + 1, int(offset))).fetchall()
    return {
        'entries': [{**dict(row), 'changes': json.loads(row['changes']) if row['changes'] else None}
                    for row in rows[:limit]],
        'limit': limit, 'has_more': len(rows) > limit,
    }
