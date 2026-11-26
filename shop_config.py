import datetime as dt
import re
import time

CATEGORIES = {
    'Повседневные': ['Городские', 'Ретро'],
    'Спортивные': ['Беговые', 'Баскетбольные'],
}
STATUSES = ['новый', 'в обработке', 'в доставке', 'доставлен', 'отменён', 'истёк']
FULFILLMENT_STAGES = ('в обработке', 'в доставке', 'доставлен')
ORDER_STATUS = 'o.stage'
SOURCING_STAGES = ('received', 'checking', 'agreed', 'purchased')
LEGACY_FIELDS = ['id', 'name', 'price', 'stock', 'category', 'description', 'active', 'brand', 'color', 'size']
FIELDS = [*LEGACY_FIELDS, 'audience']
AUDIENCES = ('men', 'women', 'unisex')
GUEST_EMAIL = '__guest_checkout__'
LOW_STOCK = 5
NIKE_SOURCE_BRANDS = "lower(trim(p.brand)) IN ('nike','jordan')"
DELIVERY = {
    'courier': {'label': 'Курьер до двери', 'fee': 49000},
    'pickup': {'label': 'Пункт выдачи', 'fee': 29000},
}
PAYMENTS = {'sbp': 'СБП'}
PAYMENT_TIMEOUT_MS = 10 * 60 * 1000
PASSWORD_RESET_TTL_MS = 15 * 60 * 1000
MAX_PRODUCT_PHOTO = 1_400_000
CONTACT_EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", re.I | re.ASCII)
TELEGRAM_CONTACT = re.compile(r'(?:@([a-z0-9_]{5,32})|(?:https://)?t\.me/([a-z0-9_]{5,32})/?)', re.I | re.ASCII)
RU_PHONE = re.compile(r'(?:(?:\+?7|8)[ -]?)?(?:[1-9][0-9]{2}|\([1-9][0-9]{2}\))[ -]?[0-9]{3}[ -]?[0-9]{2}[ -]?[0-9]{2}')


def day():
    return dt.date.today().isoformat()


def timestamp_ms():
    return time.time_ns() // 1_000_000
