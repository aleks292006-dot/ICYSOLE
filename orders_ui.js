function renderOrder(order) {
  const cancelled = order.status === 'отменён';
  $('#order-title').textContent = cancelled ? 'Заказ отменён' : 'Заказ создан';
  $('#order-status').textContent = `№${order.id} от ${order.day} · ${orderStatus(order.status)}` +
    (order.paid && !cancelled ? ' · Оплачен' : '');
  $('#order-account-note').hidden = Boolean(order.guest);
  $('#buyer-tracking').hidden = !order.tracking_number || !deliveryStages.slice(1).includes(order.status);
  $('#buyer-carrier').textContent = order.carrier || '';
  $('#buyer-tracking-number').textContent = order.tracking_number || '';
  const link = $('#payment-link');
  link.href = '#pay-' + order.id;
  link.hidden = !canPay(order);
  const cancel = $('#cancel-order');
  cancel.dataset.order = order.id;
  cancel.hidden = !canPay(order);
  $('#continue-shopping').hidden = canPay(order);
}

$('#cancel-order').addEventListener('click', run(async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await post(`/api/orders/${button.dataset.order}/cancel`, {});
    await route();
  } catch (error) {
    if (error.status !== 404) throw error;
    await route();
  } finally {
    button.disabled = false;
  }
}));

function canPay(order) {
  return !order.paid && order.payment === 'sbp' && order.status === 'новый';
}

function renderPayment(order) {
  $('#payment-summary').textContent = `Заказ №${order.id} · К оплате ${money(order.grand_total)}`;
  $('#demo-payment').dataset.order = order.id;
  $('#demo-payment').disabled = false;
  $('#return-to-order').href = '#order-' + order.id;
}

function startPaymentTimer(order, page, requested) {
  clearInterval(paymentTimer);
  const timer = $(`#${page}-countdown`);
  timer.hidden = !canPay(order) || !Number.isFinite(order.payment_deadline) || !Number.isFinite(order.server_time);
  if (timer.hidden) return;
  const deadline = performance.now() + order.payment_deadline - order.server_time;
  const output = timer.querySelector('strong');
  function tick() {
    const seconds = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
    const remaining = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
    if (output.textContent !== remaining) output.textContent = remaining;
    if (!seconds) {
      clearInterval(paymentTimer);
      expiredOnScreen = order.id;
      if (page === 'order') {
        $('#payment-link').hidden = true;
        $('#cancel-order').hidden = true;
      }
      else $('#demo-payment').disabled = true;
      if (location.hash.slice(1) === requested) run(route)();
    }
  }
  paymentTimer = setInterval(tick, 250);
  tick();
}

$('#demo-payment').addEventListener('click', run(async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const order = await post(`/api/orders/${button.dataset.order}/demo-payment`, {});
    location.hash = '#order-' + order.id;
    notice('Оплата подтверждена. Деньги не списаны.');
  } catch (error) {
    if (error.status !== 404) throw error;
    await route();
  } finally {
    button.disabled = false;
  }
}));


const managedFilter = $('#managed-filter');
const trackingForm = $('#order-tracking-form');
const correctionForm = $('#order-correction-form');
const historyDate = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
for (const [status, label] of Object.entries(orderStatusLabels)) {
  managedFilter.elements.status.add(new Option(label, status));
}

function phoneDigits(value) {
  const digits = value?.replace(/\D/g, '') || '';
  return /^8\d{10}$/.test(digits) ? '7' + digits.slice(1) : digits;
}

function renderManagedOrders() {
  const { query, status } = managedFilter.elements;
  const search = query.value.trim();
  const number = search.replace(/^№\s*/, '');
  const phone = admin() && /^[+()\d\s-]+$/.test(search) ? phoneDigits(search) : '';
  const filter = admin() ? selectedQueue : status.value;
  const counts = Object.create(null);
  for (const order of managedOrders) counts[order.status] = (counts[order.status] || 0) + 1;
  for (const button of $('#order-queues').querySelectorAll('button')) {
    const queue = button.dataset.queue;
    button.setAttribute('aria-pressed', String(queue === selectedQueue));
    button.querySelector('span').textContent = queue ? counts[queue] || 0 : managedOrders.length;
  }
  const filtered = managedOrders.filter((order) => {
    const matches = !search || String(order.id) === number || (phone && phoneDigits(order.phone).includes(phone));
    return matches && (!filter || order.status === filter);
  });
  $('#managed-rows').innerHTML = filtered.length ? table(
    ['№', 'Дата', 'Получатель', 'Город', 'Статус', 'Оплата', 'Сумма'],
    filtered.map((order) => [order.id, order.day, order.recipient || '—', order.city || '—',
      orderStatus(order.status), orderPayment(order), money(order.total)]),
    (id) => `<a href="#manage-order-${Number(id)}" aria-label="Открыть заказ №${Number(id)}">${Number(id)}</a>`,
  ) : '<p class="muted">Заказы не найдены.</p>';
}

async function loadManagedOrders() {
  const user = state.user;
  $('#managed-rows').textContent = 'Загружаем заказы…';
  try {
    const orders = await request('/api/management/orders');
    if (state.user !== user || $('#manage-orders').hidden) return;
    managedOrders = orders;
    renderManagedOrders();
  } catch (error) {
    if (state.user === user && !$('#manage-orders').hidden) $('#managed-rows').textContent = error.message;
  }
}

managedFilter.addEventListener('input', renderManagedOrders);
managedFilter.addEventListener('submit', run(loadManagedOrders));
$('#order-queues').addEventListener('click', (event) => {
  const button = event.target.closest('button[data-queue]');
  if (!button || !admin()) return;
  selectedQueue = button.dataset.queue;
  renderManagedOrders();
});

const orderEventLabels = {
  created: 'Заказ создан', paid: 'Оплата подтверждена', ship: 'Передан в доставку',
  deliver: 'Отмечен доставленным', correct: 'Статус исправлен', cancelled: 'Заказ отменён',
  tracking: 'Трек-номер обновлён', expired: 'Срок оплаты истёк',
};

function renderOrderHistory(entries) {
  $('#order-history-entries').innerHTML = entries.length ? table(
    ['Дата и время', 'Кто', 'Действие', 'Статус', 'Подробности'],
    entries.map((entry) => [historyDate.format(new Date(entry.created_at)), entry.actor,
      orderEventLabels[entry.action], [entry.previous_status, entry.status].filter(Boolean).map(orderStatus).join(' → ') || '—',
      entry.details || '—']),
  ) : '<p class="muted">Действий по этому заказу пока нет в журнале.</p>';
}

function renderManagedOrder(order) {
  managedOrder = order;
  $('#manage-order-title').textContent = 'Заказ №' + order.id;
  $('#manage-order-status').textContent = [order.day, orderStatus(order.status), orderPayment(order)]
    .filter((value) => value !== '—').join(' · ');
  $('#manage-order-items').innerHTML = table(['Модель', 'Количество', 'Цена за пару'], order.lines.map(
    (line) => [line.title, line.quantity, money(line.unit_price)],
  ));
  $('#manage-order-total').textContent = 'Итого с доставкой ' + money(order.grand_total);
  $('#manage-order-delivery').innerHTML = [
    ['Имя', order.recipient], ['Телефон', order.phone], ['Город', order.city],
    ['Способ доставки', order.delivery_label], ['Адрес или пункт выдачи', order.destination],
    ['Стоимость доставки', order.fee === null ? null : money(order.fee)],
  ].map(([label, value]) => `<dt>${label}</dt><dd>${escapeHtml(value || '—')}</dd>`).join('');
  const editable = order.paid && deliveryStages.includes(order.status);
  const preparing = order.status === deliveryStages[0];
  trackingForm.hidden = !editable;
  const { carrier, tracking_number: trackingNumber } = trackingForm.elements;
  carrier.value = order.carrier || '';
  trackingNumber.value = order.tracking_number || '';
  carrier.required = trackingNumber.required = !preparing;
  $('#order-tracking-hint').hidden = !preparing;
  trackingForm.querySelector('button').textContent = preparing ? 'Передать в доставку' : 'Сохранить трек-номер';
  $('#advance-order').hidden = !editable || order.status !== 'в доставке';
  $('#order-correction').hidden = !admin() || !editable;
  $('#order-correction').open = false;
  correctionForm.reset();
  correctionForm.elements.status.replaceChildren(new Option('Выберите статус', ''), ...deliveryStages
    .filter((status) => status !== order.status).map((status) => new Option(orderStatus(status), status)));
  $('#order-history').hidden = !admin();
  if (admin()) renderOrderHistory(order.history || []);
  $('#manage-order-message').hidden = true;
  $('#manage-order-details').hidden = false;
}

async function loadManagedOrder(id, requested) {
  managedOrder = null;
  const message = $('#manage-order-message');
  $('#manage-order-title').textContent = 'Заказ №' + id;
  $('#manage-order-status').textContent = '';
  $('#manage-order-details').hidden = true;
  message.textContent = 'Загружаем заказ…';
  message.hidden = false;
  const user = state.user;
  const active = () => state.user === user && location.hash.slice(1) === requested;
  try {
    const order = await request('/api/management/orders/' + id);
    if (active()) renderManagedOrder(order);
  } catch (error) {
    if (active()) message.textContent = error.message;
  }
}

async function submitOrderAction(action, data, success) {
  const order = managedOrder;
  if (!order) return;
  const requested = '#manage-order-' + order.id;
  const user = state.user;
  const buttons = [...$('#manage-order-details').querySelectorAll('button')];
  if (buttons.some((button) => button.disabled)) return;
  for (const button of buttons) button.disabled = true;
  try {
    const updated = await post('/api/management/orders/' + order.id + '/' + action, data);
    if (state.user === user && location.hash === requested) {
      renderManagedOrder(updated);
      notice(success);
    }
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}

trackingForm.addEventListener('submit', run(async () => {
  const preparing = managedOrder?.status === deliveryStages[0];
  await submitOrderAction(preparing ? 'ship' : 'tracking', Object.fromEntries(new FormData(trackingForm)),
    preparing ? 'Заказ передан в доставку.' : 'Трек-номер сохранён.');
}));
$('#advance-order').addEventListener('click', run(() => submitOrderAction('deliver', {}, 'Заказ отмечен доставленным.')));
correctionForm.addEventListener('submit', run(() => submitOrderAction('correct', {
  ...Object.fromEntries(new FormData(correctionForm)),
  previous_status: managedOrder?.status,
}, 'Исправление сохранено в истории.')));
