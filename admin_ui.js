const summaryContent = $('#summary-content');
const journalFilter = $('#journal-filter');
const journalContent = $('#journal-content');
const journalPages = $('#journal-pages');
const journalPrevious = $('#journal-previous');
const journalNext = $('#journal-next');
const journalDate = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'medium' });
let summaryRequest = 0;
let journalRequest = 0;
let journalQuery = new URLSearchParams();
let journalOffset = 0;
let journalLimit = 0;

function resetAdminViews() {
  summaryRequest++;
  journalRequest++;
  journalFilter.reset();
  journalQuery = new URLSearchParams();
  journalOffset = journalLimit = 0;
  summaryContent.replaceChildren();
  journalContent.replaceChildren();
  journalPages.hidden = true;
}

async function loadAdminSummary() {
  const serial = ++summaryRequest;
  const current = () => serial === summaryRequest && admin() && !$('#admin-summary').hidden;
  summaryContent.textContent = 'Загружаем сводку…';
  try {
    const data = await request('/api/management/summary');
    if (!current()) return;
    const metrics = [
      ['#staff-sourcing', 'Новые заявки из США', data.new_requests],
      ['#manage-orders', 'Заказы к сборке', data.orders_to_pack],
      ['#data', 'Размеры с низким остатком', data.low_stock_count],
    ];
    const cards = metrics.map(([href, title, count]) => `<a href="${href}" class="panel padded summary-metric">
      <span>${title}</span><strong>${Number(count)}</strong>
    </a>`).join('');
    const stock = data.low_stock.length
      ? table(['Модель', 'Размер EU', 'Пар в наличии'],
          data.low_stock.map((row) => [`${row.brand} ${row.name}`, row.size, row.stock]))
      : '<p>Активных позиций с низким остатком нет.</p>';
    const count = data.low_stock.length < data.low_stock_count
      ? ` · Показано ${data.low_stock.length} из ${Number(data.low_stock_count)}` : '';
    summaryContent.innerHTML = `<div class="summary-metrics">${cards}</div>
      <section class="panel padded"><h2>Низкие остатки</h2>
      <p class="muted">Меньше ${Number(data.stock_threshold)} пар${count}</p>${stock}</section>`;
  } catch (error) {
    if (current()) summaryContent.textContent = error.message;
  }
}

summaryContent.addEventListener('click', (event) => {
  if (event.target.closest('a[href="#manage-orders"]') && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
    selectedQueue = deliveryStages[0];
    managedFilter.reset();
  }
});

function journalDetails(entry) {
  if (entry.changes) {
    return Object.entries(entry.changes).map(([field, change]) =>
      `${sourcingFieldLabels[field] ?? field}: ${sourcingHistoryValue(field, change.before)} → ${sourcingHistoryValue(field, change.after)}`,
    ).join('\n');
  }
  const statusLabel = entry.kind === 'order' ? orderStatus : (value) => sourcingStages[value] ?? value;
  return [[entry.previous_status, entry.status].filter(Boolean).map(statusLabel).join(' → '), entry.details]
    .filter(Boolean).join('\n') || '—';
}

async function loadAdminJournal(offset = 0) {
  const serial = ++journalRequest;
  const current = () => serial === journalRequest && admin() && !$('#admin-journal').hidden;
  const params = new URLSearchParams(journalQuery);
  params.set('offset', offset);
  journalContent.textContent = 'Загружаем журнал…';
  journalPages.hidden = true;
  try {
    const data = await request('/api/management/journal?' + params);
    if (!current()) return;
    journalContent.innerHTML = data.entries.length ? table(
      ['Запись', 'Дата и время', 'Кто', 'Действие', 'Подробности'],
      data.entries.map((entry) => [`${entry.kind}:${entry.reference}`,
        journalDate.format(new Date(entry.created_at)), entry.actor,
        orderEventLabels[entry.action] ?? (entry.action === 'sourcing_edit' ? 'Заявка исправлена' : 'Этап заявки изменён'),
        journalDetails(entry)]),
      (key) => {
        const [kind, reference] = key.split(':');
        return kind === 'order' ? `<a href="#manage-order-${Number(reference)}">Заказ №${Number(reference)}</a>`
          : `Заявка №${Number(reference)}`;
      },
    ) : '<p>Записей за этот период и по этим фильтрам нет.</p>';
    journalOffset = offset;
    journalLimit = data.limit;
    journalPrevious.disabled = offset === 0;
    journalNext.disabled = !data.has_more;
    $('#journal-page').textContent = `Страница ${offset / data.limit + 1}`;
    journalPages.hidden = offset === 0 && !data.has_more;
  } catch (error) {
    if (current()) journalContent.textContent = error.message;
  }
}

journalFilter.addEventListener('submit', run(async () => {
  const { actor, kind, from, to } = journalFilter.elements;
  if (from.value && to.value && from.value > to.value) {
    journalRequest++;
    journalPages.hidden = true;
    journalContent.textContent = 'Дата начала должна быть не позже даты окончания.';
    return;
  }
  journalQuery = new URLSearchParams({ actor: actor.value.trim(), kind: kind.value });
  if (from.value) journalQuery.set('from', new Date(from.value + 'T00:00:00').toISOString());
  if (to.value) {
    const until = new Date(to.value + 'T00:00:00');
    until.setDate(until.getDate() + 1);
    journalQuery.set('until', until.toISOString());
  }
  await loadAdminJournal();
}));
journalPrevious.addEventListener('click', () => loadAdminJournal(journalOffset - journalLimit));
journalNext.addEventListener('click', () => loadAdminJournal(journalOffset + journalLimit));
