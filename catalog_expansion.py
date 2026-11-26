"""Дополнительные модели учебной витрины и демонстрационные остатки."""

# Бренд, модель, категория, расцветка, цена в рублях, описание, фото, (EU, остаток).
MODELS = [
    ('Nike', 'Zoom Vomero 5 CORDURA', 'Городские', 'Чёрный', 18900,
     'Многослойный верх и сетчатые вставки.', 'zoom-vomero-5', [(41, 2), (45, 3), (47, 0)]),
    ('Nike', 'Air Max Plus', 'Городские', 'Серый / чёрный', 19900,
     'Рельефный верх и видимые вставки Air.', 'air-max-plus', [(42, 3), (46, 1), (48, 0)]),
    ('Nike', 'Air Max 270', 'Городские', 'Чёрный / белый', 16900,
     'Высокая вставка Air в пятке и лёгкий сетчатый верх.', 'air-max-270', [(41, 2), (44, 2), (48, 1)]),
    ('Nike', 'Dunk Low Retro', 'Ретро', 'Красный / белый', 14900,
     'Низкий баскетбольный силуэт с контрастными вставками.', 'dunk-low-retro', [(40, 2), (43, 4), (46, 0)]),
    ('Nike', 'Pegasus Premium', 'Беговые', 'Серый / чёрный', 24900,
     'Беговая модель с амортизирующей подошвой.', 'pegasus-premium', [(42, 1), (46, 2), (49, 1)]),
    ('Jordan', 'Air Jordan 1 High OG Royal', 'Ретро', 'Чёрный / синий', 21900,
     'Высокий силуэт Air Jordan 1 в расцветке Royal.', 'jordan-1-high-royal', [(42, 2), (44, 2), (48, 0)]),
    ('Jordan', 'Air Jordan 4 Retro OG Bred', 'Баскетбольные', 'Чёрный / красный', 27900,
     'Ретро-силуэт с сетчатыми вставками и видимой амортизацией.', 'jordan-4-bred', [(43, 3), (47, 2), (49, 1)]),
    ('Jordan', 'Jordan 6 Rings', 'Баскетбольные', 'Светло-серый / чёрный', 19900,
     'Высокая модель с деталями нескольких поколений Air Jordan.', 'jordan-6-rings', [(42, 1), (45, 2), (48, 0)]),
    ('Jordan', 'Air Jordan 1 Low', 'Городские', 'Синий / белый', 16990,
     'Низкая версия первого силуэта Air Jordan.', 'jordan-1-low', [(40, 2), (43, 3), (47, 0)]),
    ('Jordan', 'Air Jordan 6 Retro White Infrared', 'Баскетбольные', 'Белый / красный', 24900,
     'Высокая пара с контрастными акцентами Infrared.', 'jordan-6-infrared', [(43, 2), (46, 2), (49, 0)]),
    ('adidas', 'Handball Spezial', 'Ретро', 'Бежевый', 13900,
     'Низкий архивный силуэт на резиновой подошве.', 'handball-spezial', [(39, 2), (42, 3), (45, 1)]),
    ('adidas', 'Campus 00s', 'Городские', 'Серый / белый', 14900,
     'Широкий силуэт с контрастными полосками.', 'campus-00s', [(40, 3), (43, 2), (47, 1)]),
    ('adidas', 'Superstar ADV', 'Городские', 'Красный / белый', 13900,
     'Скейт-версия классической модели с резиновым мыском.', 'superstar-adv', [(41, 1), (44, 3), (46, 1)]),
    ('adidas', 'Gazelle', 'Ретро', 'Тёмно-синий / белый', 12900,
     'Низкие замшевые кроссовки в архивном стиле.', 'gazelle', [(39, 2), (42, 4), (47, 1)]),
    ('PUMA', 'Suede Classic', 'Ретро', 'Чёрный / белый', 10900,
     'Классическая замшевая модель на плоской подошве.', 'suede-classic', [(40, 3), (43, 3), (46, 1)]),
    ('PUMA', 'Palermo', 'Ретро', 'Бронзовый / серый', 11990,
     'Низкая модель с Т-образной накладкой на носке.', 'palermo', [(41, 2), (43, 4), (45, 1)]),
    ('PUMA', 'Easy Rider Vintage', 'Ретро', 'Красный / белый', 11490,
     'Низкий силуэт с рельефной подошвой в беговом стиле.', 'easy-rider-vintage', [(40, 3), (42, 2), (46, 1)]),
    ('PUMA', 'Speedcat Tweeder', 'Городские', 'Бежевый / коричневый', 13490,
     'Низкая пара Speedcat с фактурным текстильным верхом.', 'speedcat-tweeder', [(39, 2), (42, 1), (44, 2)]),
    ('PUMA', 'Basket Trippy Camo', 'Городские', 'Кремовый / зелёный', 11990,
     'Модель Basket с контрастными камуфляжными деталями.', 'basket-trippy-camo', [(41, 1), (44, 2), (46, 1)]),
]

WOMEN_MODELS = [
    ('Nike', 'V2K Run', 'Городские', 'Белый / серебристый', 15900,
     'Сетчатый верх, серебристые вставки и детали в стиле беговых моделей 2000-х.', 'v2k-run-women',
     [(36, 2), (37, 3), (38, 4), (39, 2), (40, 0)]),
    ('Nike', 'P-6000', 'Городские', 'Белый / серебристый / бордовый', 13900,
     'Дышащая сетка и многослойные накладки.', 'p-6000-women',
     [(36, 1), (37, 3), (38, 3), (39, 2), (40, 1)]),
    ('Jordan', 'Air Jordan 1 Low', 'Городские', 'Светлый / лиловый', 16900,
     'Низкий силуэт Air Jordan с лиловыми акцентами.', 'jordan-1-low-women',
     [(36, 2), (37, 2), (38, 3), (39, 1), (40, 0)]),
]


def insert_models(db, models, created, audience):
    for brand, name, category, color, price, description, _, sizes in models:
        for size, stock in sizes:
            db.execute('''
                INSERT INTO products(name,price,stock,category,description,active,brand,color,size,created,audience)
                SELECT ?,?,?,?,?,1,?,?,?,?,?
                WHERE NOT EXISTS (
                    SELECT 1 FROM products WHERE name=? AND brand=? AND color=? AND size=?
                )
            ''', (name, price * 100, stock, category, description, brand, color, str(size), created, audience,
                  name, brand, color, str(size)))


def install_catalog_expansion(db, created):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 1:
        return
    insert_models(db, MODELS, created, 'unisex')
    db.execute('PRAGMA user_version=1')


def install_women_catalog(db, created, original_models):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 2:
        return
    mens_models = [key for key in original_models if key[0] in ('Nike', 'Jordan')]
    db.executemany('UPDATE products SET audience=\'men\' WHERE brand=? AND name=? AND color=? AND audience=\'unisex\'',
                   mens_models)
    insert_models(db, WOMEN_MODELS, created, 'women')
    db.execute('PRAGMA user_version=2')
