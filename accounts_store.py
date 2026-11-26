import datetime as dt
import hashlib
import hmac
import os
import re
import secrets

from shop_config import PASSWORD_RESET_TTL_MS, RU_PHONE, day, timestamp_ms

def digest(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 200_000)


def valid_password(password):
    return isinstance(password, str) and 8 <= len(password) <= 128


def add_user(db, email, password, role='user', created=None):
    salt = os.urandom(16)
    return db.execute(
        'INSERT INTO users(email,salt,password,role,created) VALUES (?,?,?,?,?)',
        (email, salt, digest(password, salt), role, created or day()),
    ).lastrowid

def login(db, email, password):
    user = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
    candidate = digest(password, user['salt'] if user else bytes(16))
    if not user or not hmac.compare_digest(candidate, user['password']):
        raise ValueError('Проверьте почту и пароль.')
    now = dt.datetime.utcnow()
    db.execute('DELETE FROM sessions WHERE expires<=?', (now.isoformat(),))
    token = secrets.token_urlsafe(32)
    db.execute('INSERT INTO sessions VALUES (?,?,?)',
               (token, user['id'], (now + dt.timedelta(hours=8)).isoformat()))
    return token


def issue_password_reset(db, email):
    user = db.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()
    if not user:
        return None
    db.execute('BEGIN IMMEDIATE')
    now = timestamp_ms()
    if db.execute('SELECT 1 FROM password_resets WHERE user_id=? AND expires>?', (user['id'], now)).fetchone():
        return None
    token = secrets.token_hex(32)
    db.execute('''
        INSERT INTO password_resets(user_id,token_hash,expires) VALUES (?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET token_hash=excluded.token_hash,expires=excluded.expires
    ''', (user['id'], hashlib.sha256(token.encode()).hexdigest(), now + PASSWORD_RESET_TTL_MS))
    return token


def reset_password(db, token, password):
    if not valid_password(password):
        raise ValueError('Пароль должен содержать от 8 до 128 символов.')
    invalid_link = 'Ссылка недействительна или истекла. Запросите новую ссылку.'
    if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{64}', token):
        raise ValueError(invalid_link)
    db.execute('BEGIN IMMEDIATE')
    row = db.execute('SELECT user_id FROM password_resets WHERE token_hash=? AND expires>?',
                     (hashlib.sha256(token.encode()).hexdigest(), timestamp_ms())).fetchone()
    if not row:
        raise ValueError(invalid_link)
    user_id = row['user_id']
    salt = secrets.token_bytes(16)
    db.execute('UPDATE users SET salt=?,password=? WHERE id=?', (salt, digest(password, salt), user_id))
    db.execute('DELETE FROM sessions WHERE user_id=?', (user_id,))
    db.execute('DELETE FROM password_resets WHERE user_id=?', (user_id,))

def normalize_phone(value):
    if isinstance(value, str) and len(value.strip()) <= 32:
        phone = value.strip().replace('\u00a0', ' ').replace('\u202f', ' ')
        if RU_PHONE.fullmatch(phone):
            return '+7' + re.sub(r'[^0-9]', '', phone)[-10:]
    raise ValueError('Введите российский номер из 10 цифр. Можно добавить +7 или 8, например +7 900 000-00-00.')


def profile_name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 80 or re.search(r'[\x00-\x1f\x7f]', value):
        raise ValueError('Введите имя длиной до 80 символов.')
    return value.strip()


def save_profile_name(db, user_id, value):
    name = profile_name(value)
    db.execute("""
        INSERT INTO user_profiles(user_id,phone,city,display_name) VALUES (?,'','',?)
        ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name
    """, (user_id, name))
    return {'name': name}


def register_user(db, email, password, phone, city, name=None):
    phone = normalize_phone(phone)
    if not isinstance(city, str) or not 1 <= len(city.strip()) <= 100:
        raise ValueError('Укажите город.')
    user_id = add_user(db, email, password)
    db.execute('INSERT INTO user_profiles(user_id,phone,city,display_name) VALUES (?,?,?,?)',
               (user_id, phone, city.strip(), '' if name is None else profile_name(name)))
