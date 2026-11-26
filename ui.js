function table(head, rows, firstColumn) {
  if (!rows.length) return '<p class="muted">За выбранный период данных нет.</p>';
  return `<div class="table-wrap"><table><thead><tr>${head.map((x) => `<th scope="col">${escapeHtml(x)}</th>`).join('')}</tr></thead>
    <tbody>${rows.map((row) => `<tr>${row.map((x, i) => `<td>${i === 0 && firstColumn ? firstColumn(x) : escapeHtml(x)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

function report(title, content) {
  return `<article class="panel padded"><h2>${title}</h2>${content}</article>`;
}

async function loadReports() {
  const data = await request('/api/reports?' + new URLSearchParams(new FormData($('#period'))));
  $('#report-content').innerHTML = [
    report('Продажи по периодам', table(['Период', 'Заказы', 'Выручка без доставки', 'Средний чек без доставки', 'Оплачено', 'Отменено'],
      data.sales.map((r) => [r.period, r.orders, money(r.revenue), r.average === null ? '—' : money(r.average), r.paid, r.cancelled]))),
    report('Статусы заказов', table(['Статус', 'Заказы'],
      Object.entries(data.statuses).map(([status, count]) => [orderStatus(status), count]))),
    report('Остатки на складе', table(['Модель', 'Размер EU', 'Остаток', `Меньше ${data.low_stock} шт.`],
      data.stock.map((r) => [`${r.brand} ${r.name}`, r.size, r.stock, r.low ? 'Низкий остаток' : '—']))),
    report('Новые клиенты', table(['Показатель', 'Клиенты'], [
      ['Зарегистрировались', data.new_clients.registered],
      ['Зарегистрировались и оформили первый заказ', data.new_clients.first_order],
    ])),
    report('Лучшие клиенты', table(['Клиент', 'Покупки', 'Сумма без доставки'],
      data.top.map((r) => [r.email, r.purchases, money(r.amount)]))),
  ].join('');
}

$('#period [name=start]').value = today.slice(0, 7) + '-01';
$('#period [name=end]').value = today;
$('#period').addEventListener('submit', run(loadReports));
$('#upload').addEventListener('submit', run(async () => {
  const form = $('#upload');
  const data = new FormData(form);
  const box = $('#import-result');
  const button = form.querySelector('button');
  box.hidden = true;
  button.disabled = true;
  try {
    const result = await request('/api/import?' + new URLSearchParams({ format: data.get('format') }), {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: data.get('file'),
    });
    box.innerHTML = `<h2>Отчёт об импорте</h2>
      <p>Всего: ${result.total} · Добавлено: ${result.created} · Обновлено: ${result.updated} · Строк с ошибками: ${result.errors.length}</p>
      ${result.stock_preserved ? `<p>Расхождения с файлом по остатку: ${result.stock_preserved}. Сохранены текущие остатки.</p>` : ''}
      ${result.errors.length ? table(['Строка', 'Причина'], result.errors.map((e) => [e.row, e.message])) : ''}`;
    box.hidden = false;
    form.elements.file.value = '';
    await run(loadInventory)();
  } finally {
    button.disabled = false;
  }
}));

const receiveForm = $('#inventory-receive');
const createProductForm = $('#inventory-create');
const inventorySearch = $('#inventory-search');

function renderInventoryOptions() {
  const select = receiveForm.elements.id;
  const selected = select.value;
  const terms = inventorySearch.value.toLowerCase().trim().split(/\s+/);
  const items = inventoryItems.filter((item) => {
    const description = [item.brand, item.name, item.size, item.color].join(' ').toLowerCase();
    return terms.every((term) => description.includes(term));
  });
  const placeholder = new Option(items.length ? 'Выберите пару и размер' : 'Позиции не найдены', '');
  select.replaceChildren(placeholder, ...items.map((item) => new Option(
    `${item.brand} ${item.name} · EU ${item.size} · ${item.color} · остаток ${item.stock}${item.active ? '' : ' · скрыта'}`, item.id,
  )));
  if (items.some((item) => String(item.id) === selected)) select.value = selected;
}

async function loadInventory() {
  const data = await request('/api/inventory');
  if (!admin() || $('#data').hidden) return;
  inventoryItems = data.items;
  renderInventoryOptions();
  const category = createProductForm.elements.category;
  const selected = category.value;
  category.replaceChildren(...data.categories.map((name) => new Option(name, name)));
  if (data.categories.includes(selected)) category.value = selected;
}

function readProductPhoto(file) {
  if (!file?.size) return null;
  if (file.size > 1400000) throw new Error('Фото должно весить не больше 1,4 МБ.');
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener('load', () => resolve(String(reader.result).split(',')[1]));
    reader.addEventListener('error', () => reject(new Error('Не удалось прочитать фото.')));
    reader.readAsDataURL(file);
  });
}

inventorySearch.addEventListener('input', renderInventoryOptions);
for (const [form, action] of [[receiveForm, 'receive'], [createProductForm, 'create']]) {
  const status = $(`#inventory-${action}-status`);
  form.addEventListener('input', () => { status.hidden = true; });
  form.addEventListener('submit', run(async () => {
    const button = form.querySelector('button[type=submit]');
    button.disabled = true;
    status.hidden = true;
    try {
      const fields = Object.fromEntries(new FormData(form));
      let payload;
      if (action === 'receive') {
        payload = { action, id: Number(fields.id), quantity: Number(fields.quantity) };
      } else {
        const { photo, ...product } = fields;
        payload = { action, product: { ...product, active: form.elements.active.checked }, photo: await readProductPhoto(photo) };
      }
      const result = await post('/api/inventory', payload);
      status.textContent = action === 'create'
        ? `Позиция №${result.id} добавлена. Остаток: ${result.stock}.`
        : `Поставка учтена. Остаток: ${result.stock}.`;
      status.classList.remove('field-error');
      if (action === 'create') form.reset();
      else form.elements.quantity.value = '';
      await run(loadInventory)();
    } catch (error) {
      status.textContent = error.message;
      status.classList.add('field-error');
    } finally {
      status.hidden = false;
      button.disabled = false;
    }
  }));
}

function renderCheckoutSummary() {
  const form = $('#checkout-form');
  const delivery = form.elements.delivery.value;
  const fee = state.checkout?.delivery[delivery]?.fee;
  if (fee === undefined) return;
  const items = [...state.cart.values()];
  const subtotal = items.reduce((sum, item) => sum + item.price * item.quantity, 0);
  $('#destination-label').textContent = delivery === 'pickup' ? 'Адрес пункта выдачи' : 'Улица, дом, квартира';
  $('#checkout-summary').innerHTML = table(['Пара', 'Кол-во', 'Сумма'], items.map((item) =>
    [`${item.brand} ${item.name} · EU ${item.size}`, item.quantity, money(item.price * item.quantity)])) +
    `<p class="order-total">Доставка: ${money(fee)}</p><p><strong>К оплате: ${money(subtotal + fee)}</strong></p>`;
}

async function loadCheckout() {
  const button = $('#checkout-submit');
  button.disabled = true;
  const user = state.user;
  state.checkout = await request('/api/checkout');
  if (state.user !== user || location.hash !== '#checkout') return;
  if (!$('#delivery-options input')) {
    const options = Object.entries(state.checkout.delivery).map(([key, value], index) =>
      `<label><input type="radio" name="delivery" value="${escapeHtml(key)}" required ${index === 0 ? 'checked' : ''}> ${escapeHtml(value.label)} · ${money(value.fee)}</label>`);
    $('#delivery-options').insertAdjacentHTML('beforeend', options.join(''));
  }
  prefillCheckoutProfile();
  renderCheckoutSummary();
  button.disabled = checkoutSubmitting;
}

$('#checkout-form').addEventListener('change', () => renderCheckoutSummary());
const phonePattern = /^(?:(?:\+?7|8)[ -]?)?(?:[1-9][0-9]{2}|\([1-9][0-9]{2}\))[ -]?[0-9]{3}[ -]?[0-9]{2}[ -]?[0-9]{2}$/;
const phoneHint = 'Введите российский номер из 10 цифр. Можно добавить +7 или 8, например +7 900 000-00-00.';

function bindPhoneValidation(input, error) {
  function show(message) {
    error.textContent = message;
    error.hidden = !message;
    input.setAttribute('aria-invalid', String(Boolean(message)));
    input.setCustomValidity(message);
  }
  function validate() {
    const valid = phonePattern.test(input.value.trim().replace(/[\u00a0\u202f]/g, ' '));
    show(valid ? '' : phoneHint);
    return valid;
  }
  input.addEventListener('input', () => show(''));
  input.addEventListener('blur', () => { if (input.value.trim()) validate(); });
  input.addEventListener('invalid', validate);
  return {
    clear: () => show(''),
    check: () => validate() || input.reportValidity(),
  };
}

const checkoutPhone = bindPhoneValidation($('#checkout-form [name=phone]'), $('#phone-error'));
const registerPhone = bindPhoneValidation($('#register-form [name=phone]'), $('#register-phone-error'));
const checkoutAttemptKey = 'icysole-checkout-attempt';
let checkoutSubmitting = false;

async function checkoutAttempt(user, items, checkout) {
  const draft = JSON.stringify([user?.id ?? null, items, checkout]);
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(draft));
  const asHex = (bytes) => Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
  const fingerprint = asHex(new Uint8Array(digest));
  const pending = JSON.parse(sessionStorage.getItem(checkoutAttemptKey));
  if (pending?.fingerprint === fingerprint) return pending.attempt;
  const attempt = asHex(crypto.getRandomValues(new Uint8Array(32)));
  sessionStorage.setItem(checkoutAttemptKey, JSON.stringify({ fingerprint, attempt }));
  return attempt;
}

$('#checkout-form').addEventListener('submit', run(async (event) => {
  const button = $('#checkout-submit');
  if (button.disabled || checkoutSubmitting || !checkoutPhone.check()) return;
  const form = event.currentTarget;
  const user = state.user;
  const items = Object.fromEntries([...state.cart].map(([id, p]) => [id, p.quantity]));
  const checkout = Object.fromEntries(new FormData(form));
  checkoutSubmitting = true;
  button.disabled = true;
  try {
    const attempt = await checkoutAttempt(user, items, checkout);
    if (state.user !== user) return;
    const result = await post('/api/orders', { items, checkout, attempt });
    sessionStorage.removeItem(checkoutAttemptKey);
    if (state.user !== user) return;
    if (user && result.profile) {
      Object.assign(user, result.profile);
      renderAccountName();
    }
    state.cart.clear();
    renderCart();
    form.reset();
    checkoutPhone.clear();
    location.hash = 'order-' + result.id;
  } finally {
    checkoutSubmitting = false;
    button.disabled = false;
  }
}));

function renderAccountName() {
  const link = $('#nav-account');
  const name = state.user?.name;
  link.textContent = name || (staff() ? 'Профиль' : state.user ? 'Личный кабинет' : 'Войти');
  link.title = name || '';
  $('#profile-name-form [name=name]').value = name || '';
}

$('#profile-name-form').addEventListener('submit', run(async (event) => {
  const form = event.currentTarget;
  const user = state.user;
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const result = await post('/api/profile', { name: form.elements.name.value });
    if (state.user !== user) return;
    user.name = result.name;
    renderAccountName();
    prefillCheckoutProfile();
    notice('Имя сохранено.');
  } finally {
    button.disabled = false;
  }
}));

let orderHistoryRequest = 0;

function clearOrderHistory() {
  orderHistoryRequest++;
  $('#orders').replaceChildren();
}

async function loadOrderHistory(requestId, requested) {
  const user = state.user;
  const container = $('#orders');
  const isCurrent = () => requestId === orderHistoryRequest && state.user === user &&
    location.hash.slice(1) === requested;
  container.textContent = 'Загружаем заказы…';
  try {
    const orders = await request('/api/orders');
    if (!isCurrent()) return;
    container.innerHTML = orders.length ? table(['№', 'Дата', 'Статус', 'Оплата', 'Сумма'],
      orders.map((o) => [o.id, o.day, orderStatus(o.status), orderPayment(o), money(o.total)]),
      (id) => `<a href="#order-${Number(id)}" aria-label="Открыть заказ №${Number(id)}">${Number(id)}</a>`) :
      '<p>Заказов пока нет.</p>';
  } catch (error) {
    if (isCurrent()) container.textContent = 'Не удалось загрузить заказы. Откройте кабинет ещё раз.';
  }
}

async function syncSession() {
  clearOrderHistory();
  resetAdminViews();
  sourcingRequest++;
  closeSourcingDialogs();
  state.user = (await request('/api/session')).user;
  clearOrderHistory();
  renderAccountName();
  $('#account-title').textContent = staff() ? 'Профиль сотрудника' : state.user ? 'Личный кабинет' : 'Вход';
  for (const link of document.querySelectorAll('.staff')) link.hidden = !staff();
  for (const link of document.querySelectorAll('.store-nav')) link.hidden = staff();
  $('#nav-cart').hidden = staff();
  $('#nav-logo').href = admin() ? '#admin-summary' : staff() ? '#manage-orders' : '#catalog';
  for (const link of document.querySelectorAll('.admin-nav')) link.hidden = !admin();
  if (!staff()) renderSourcingInbox('');
  $('#guest').hidden = Boolean(state.user);
  $('#member').hidden = !state.user;
  $('#own-orders').hidden = staff();
  $('#checkout-account').hidden = Boolean(state.user);
  $('#inventory-tools').hidden = !admin();
  const batchTools = $('#batch-tools');
  $(manager() ? '#staff-sourcing' : '#data').append(batchTools);
  batchTools.hidden = !staff();
  $('#import-box').hidden = !admin();
  batchTools.classList.toggle('manager-export', manager());
  $('#batch-title').textContent = manager() ? 'Выгрузка товаров' : 'Пакетный импорт и экспорт';
  if (manager()) batchTools.open = true;
  if (!admin()) {
    inventoryItems = [];
    renderInventoryOptions();
  }
  managedOrders = [];
  managedOrder = null;
  selectedQueue = 'в обработке';
  managedFilter.reset();
  $('#managed-rows').replaceChildren();
  $('#manage-order-details').hidden = true;
  $('#manage-order-delivery').replaceChildren();
  $('#order-history-entries').replaceChildren();
  trackingForm.reset();
  correctionForm.reset();
  $('#order-queues').hidden = !admin();
  $('#manager-status-filter').hidden = admin();
  $('#managed-search-label').textContent = admin() ? 'Номер заказа или телефон' : 'Номер заказа';
  $('#import-result').hidden = true;
  prefillCheckoutProfile();
}

function prefillCheckoutProfile() {
  const form = $('#checkout-form');
  for (const [field, profileKey] of [['recipient', 'name'], ['phone', 'phone'], ['city', 'city']]) {
    const input = form.elements[field];
    // A delivery override belongs to the current form, not to the saved profile.
    if (input.value.trim() && input.value !== input.dataset.profileValue) continue;
    const value = state.user?.[profileKey] || '';
    input.value = value;
    input.dataset.profileValue = value;
    if (field === 'phone') checkoutPhone.clear();
  }
}

$('#checkout-sign-in').addEventListener('click', () => { state.returnToCheckout = true; });

function setPasswordVisible(button, visible) {
  const input = document.getElementById(button.getAttribute('aria-controls'));
  const label = visible ? 'Скрыть пароль' : 'Показать пароль';
  input.type = visible ? 'text' : 'password';
  button.dataset.visible = String(visible);
  button.setAttribute('aria-label', label);
  button.title = label;
}

document.addEventListener('click', (event) => {
  const button = event.target.closest('.password-toggle');
  if (button) setPasswordVisible(button, button.dataset.visible !== 'true');
});

function bindAuthForm(form, action, error, phone) {
  const button = form.querySelector('button[type=submit]');
  form.addEventListener('input', () => { error.hidden = true; });
  form.addEventListener('submit', run(async () => {
    if (phone && !phone.check()) return;
    button.disabled = true;
    error.hidden = true;
    try {
      await post('/api/' + action, Object.fromEntries(new FormData(form)));
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      return;
    } finally {
      button.disabled = false;
    }
    form.reset();
    phone?.clear();
    await syncSession();
    const next = action === 'register' ? '#catalog' :
      admin() ? '#admin-summary' :
      staff() ? '#manage-orders' :
      state.returnToCheckout && state.cart.size ? '#checkout' : '#account';
    state.returnToCheckout = false;
    if (location.hash === next) await route();
    else location.hash = next;
  }));
}

bindAuthForm($('#credentials'), 'login', $('#login-error'));
bindAuthForm($('#register-form'), 'register', $('#register-error'), registerPhone);

for (const mode of ['request', 'confirm']) {
  const form = $(`#password-${mode}`);
  const message = $(`#password-${mode}-message`);
  form.addEventListener('input', () => { message.hidden = true; });
  form.addEventListener('submit', run(async () => {
    const button = form.querySelector('button[type=submit]');
    const data = Object.fromEntries(new FormData(form));
    if (mode === 'confirm') data.token = resetRoutePattern.exec(location.hash.slice(1))?.[1];
    button.disabled = true;
    message.hidden = true;
    try {
      await post('/api/password-reset/' + mode, data);
    } catch (error) {
      message.textContent = error.message;
      message.classList.add('field-error');
      message.hidden = false;
      return;
    } finally {
      button.disabled = false;
    }
    form.reset();
    if (mode === 'request') {
      message.textContent = 'Если аккаунт с этой почтой существует, ссылка доступна в папке восстановления. Она действует 15 минут.';
      message.classList.remove('field-error');
      message.hidden = false;
    } else {
      await syncSession();
      notice('Пароль обновлён. Войди с новым паролем.');
      location.replace('#account');
    }
  }));
}

$('#logout').addEventListener('click', run(async () => {
  clearOrderHistory();
  await post('/api/logout', {});
  $('#checkout-form').reset();
  checkoutPhone.clear();
  await syncSession();
  await route();
}));

async function route() {
  const historyRequest = ++orderHistoryRequest;
  clearInterval(paymentTimer);
  clearInterval(sourcingTimer);
  sourcingRequest++;
  for (const button of document.querySelectorAll('.password-toggle[data-visible="true"]')) {
    setPasswordVisible(button, false);
  }
  const requested = location.hash.slice(1);
  if (requested !== 'staff-sourcing') closeSourcingDialogs();
  const orderRoute = /^(order|pay)-([1-9][0-9]{0,15})$/.exec(requested);
  const managedOrder = /^manage-order-([1-9][0-9]{0,15})$/.exec(requested);
  const productRoute = /^product-([1-9][0-9]{0,9})(?:-([1-9][0-9]{0,9}))?$/.exec(requested);
  const sourcingRoute = /^request-([1-9][0-9]{0,15})-([a-f0-9]{64})$/.exec(requested);
  let page = orderRoute ? orderRoute[1] :
    managedOrder ? 'manage-order' :
    productRoute ? 'product-page' :
    sourcingRoute ? 'sourcing-status' :
    resetRoutePattern.test(requested) ? 'reset-password' :
    ['catalog', 'reports', 'data', 'staff-sourcing', 'account', 'register', 'forgot-password', 'cart', 'sourcing',
      'checkout', 'manage-orders', 'admin-summary', 'admin-journal'].includes(requested) ? requested : 'catalog';
  if (page === 'checkout' && !state.cart.size) page = 'cart';
  if (page === 'register' && state.user) page = 'account';
  if (staff() && ['catalog', 'product-page', 'sourcing', 'cart', 'checkout', 'order', 'pay'].includes(page)) {
    page = admin() ? 'admin-summary' : 'manage-orders';
  }
  if (manager() && page === 'data') {
    location.replace('#staff-sourcing');
    return;
  }
  if (['reports', 'data', 'staff-sourcing', 'manage-orders', 'manage-order'].includes(page) && !staff()) page = 'account';
  if (['admin-summary', 'admin-journal'].includes(page) && !admin()) page = staff() ? 'manage-orders' : 'account';
  if (!['account', 'register', 'forgot-password', 'reset-password'].includes(page)) state.returnToCheckout = false;
  if (['cart', 'checkout'].includes(page) && state.cart.size) {
    await refreshCart(new Map([...state.cart].map(([id, item]) => [id, item.quantity])));
    if (location.hash.slice(1) !== requested) return;
    if (!state.cart.size) page = 'cart';
  }
  let order;
  if (page === 'order' || page === 'pay') {
    try {
      order = await request('/api/orders/' + orderRoute[2]);
    } catch (error) {
      if (error.status !== 404) throw error;
      if (location.hash.slice(1) !== requested) return;
      const expired = Number(orderRoute[2]) === expiredOnScreen;
      $('#unavailable-title').textContent = expired ? 'Время оплаты истекло' : 'Заказ недоступен';
      $('#unavailable-details').textContent = expired
        ? 'Резерв снят, пара снова доступна в каталоге.'
        : 'Резерв действует 10 минут. Проверьте также, что ссылка открыта в том же браузере, где оформили заказ.';
      page = 'order-unavailable';
    }
    if (location.hash.slice(1) !== requested) return;
    if (page === 'pay' && !canPay(order)) {
      location.hash = '#order-' + order.id;
      return;
    }
    if (page === 'pay') renderPayment(order);
    if (page === 'order') renderOrder(order);
  }
  for (const section of document.querySelectorAll('.page')) section.hidden = section.id !== page;
  const navPage = page === 'manage-order' ? 'manage-orders' : page;
  for (const link of document.querySelectorAll('.nav-links a')) {
    if (!link.hidden && link.hash === '#' + navPage) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  window.scrollTo(0, 0);
  if (order) startPaymentTimer(order, page, requested);
  if (page === 'catalog') await loadCatalog();
  if (page === 'product-page') {
    state.request++;
    await loadProductPage(productRoute[1], productRoute[2], requested);
  }
  if (page === 'sourcing-status') await loadSourcingStatus(sourcingRoute[1], sourcingRoute[2], requested);
  if (page === 'manage-orders') await loadManagedOrders();
  if (page === 'manage-order') await loadManagedOrder(managedOrder[1], requested);
  if (page === 'reports') await loadReports();
  if (page === 'admin-summary') await loadAdminSummary();
  if (page === 'admin-journal') await loadAdminJournal();
  if (page === 'staff-sourcing') {
    renderSourcingInbox('<p class="muted">Загружаем заявки…</p>');
    sourcingTimer = setInterval(() => { if (!document.hidden) loadSourcingInbox(true); }, 5000);
    await loadSourcingInbox();
  }
  if (page === 'data') await loadInventory();
  if (page === 'checkout') await loadCheckout();
  if (page === 'account' && state.user && !staff()) await loadOrderHistory(historyRequest, requested);
}

window.addEventListener('hashchange', run(route));
run(async () => {
  renderCart(false);
  await syncSession();
  if (!staff()) {
    try { await refreshCart(savedCart(), true); }
    catch { notice('Не удалось загрузить сохранённую корзину.', true); }
  }
  await route();
})();
