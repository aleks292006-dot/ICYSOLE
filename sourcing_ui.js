let sourcingRows = [];

function renderSourcingInbox(markup) {
  if (markup !== sourcingMarkup) $('#sourcing-rows').innerHTML = markup;
  sourcingMarkup = markup;
  if (!markup) sourcingRows = [];
}

const sourcingStages = {
  received: 'Получена', checking: 'Проверяем наличие',
  agreed: 'Цена и срок согласованы', purchased: 'Выкуплена',
};
const sourcingActions = { received: 'Взять в проверку', checking: 'Зафиксировать согласование', agreed: 'Отметить выкуп' };

function sourcingQuote(row) {
  return row.quote ? `<p>Согласованная цена ${money(row.quote)} · Срок ${escapeHtml(row.estimate)}</p>` : '';
}

function sourcingTicket(row) {
  const agreement = row.stage === 'checking' ? `<label>Цена, ₽<input name="quote" inputmode="decimal" required maxlength="16"></label>
    <label>Срок доставки<input name="estimate" required maxlength="100" placeholder="Например, 2–4 недели"></label>` : '';
  return `<article class="sourcing-ticket">
    <h3>№${row.id} · ${escapeHtml(row.model)} · EU ${escapeHtml(row.size)}</h3>
    <p>${escapeHtml(row.created)} · ${escapeHtml(sourcingStages[row.stage])}</p>
    <p>${escapeHtml(row.contact)} · <a href="${escapeHtml(row.reference)}" target="_blank" rel="noopener noreferrer">Карточка Nike США</a></p>
    ${row.notes ? `<p>${escapeHtml(row.notes)}</p>` : ''}${sourcingQuote(row)}
    ${sourcingActions[row.stage] ? `<form class="toolbar" data-request-id="${row.id}" data-stage="${escapeHtml(row.stage)}">
      ${agreement}<button type="submit" class="secondary">${sourcingActions[row.stage]}</button></form>` : ''}
    ${row.stage === 'purchased' && admin() ? `<div class="toolbar">
      <button type="button" class="secondary" data-edit-request="${row.id}">Редактировать заявку</button>
      <button type="button" class="secondary" data-sourcing-history="${row.id}">История изменений</button>
    </div>` : ''}
  </article>`;
}

async function loadSourcingInbox(preserveForm = false) {
  const serial = ++sourcingRequest;
  const user = state.user;
  try {
    const rows = await request('/api/sourcing');
    if (serial !== sourcingRequest || state.user !== user || $('#staff-sourcing').hidden) return;
    if (preserveForm && document.activeElement?.closest('#sourcing-rows form')) return;
    sourcingRows = rows;
    renderSourcingInbox(rows.length ? `<div class="sourcing-requests">${rows.map(sourcingTicket).join('')}</div>` :
      '<p class="muted">Заявок пока нет.</p>');
  } catch (error) {
    if (serial !== sourcingRequest || state.user !== user || $('#staff-sourcing').hidden) return;
    const message = error.status === 401 || error.status === 403
      ? 'Для просмотра заявок войдите как менеджер или администратор.'
      : 'Не удалось загрузить заявки. Попробуйте обновить список.';
    renderSourcingInbox(`<p class="field-error" role="status">${message}</p>`);
  }
}

$('#sourcing-rows').addEventListener('submit', run(async (event) => {
  const form = event.target;
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    await post('/api/sourcing/' + form.dataset.requestId + '/advance', {
      ...Object.fromEntries(new FormData(form)), previous: form.dataset.stage,
    });
    await loadSourcingInbox();
    notice('Статус заявки сохранён.');
  } finally {
    button.disabled = false;
  }
}));

const sourcingEditDialog = $('#sourcing-edit-dialog');
const sourcingEditForm = $('#sourcing-edit-form');
const sourcingEditError = $('#sourcing-edit-error');
const sourcingEditCancel = $('#sourcing-edit-cancel');
const sourcingEditSubmit = sourcingEditForm.querySelector('[type=submit]');
const sourcingHistoryDialog = $('#sourcing-history-dialog');
const sourcingHistoryContent = $('#sourcing-history-content');
const sourcingHistoryDate = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'medium' });
const sourcingFieldLabels = {
  model: 'Бренд и модель', size: 'Размер EU', reference: 'Карточка Nike США', contact: 'Почта или Telegram',
  notes: 'Комментарий', quote: 'Согласованная цена', estimate: 'Срок доставки',
};
let sourcingHistoryRequest = 0;

function closeSourcingDialogs() {
  if (sourcingEditDialog.open) sourcingEditDialog.close();
  if (sourcingHistoryDialog.open) sourcingHistoryDialog.close();
  sourcingHistoryContent.replaceChildren();
}

function sourcingHistoryValue(field, value) {
  if (value === '' || value === null) return '—';
  return field === 'quote' ? money(value) : value;
}

function renderSourcingHistory(events) {
  if (!events.length) return '<p>Записей об исправлениях пока нет.</p>';
  return `<ol class="sourcing-history">${events.map((entry) => `<li class="sourcing-ticket">
    <strong>${escapeHtml(entry.actor)}</strong>
    <time class="muted" datetime="${escapeHtml(entry.created_at)}">${sourcingHistoryDate.format(new Date(entry.created_at))}</time>
    <dl>${Object.entries(entry.changes).map(([field, change]) => `
      <dt>${escapeHtml(sourcingFieldLabels[field] ?? field)}</dt>
      <dd><span class="muted">Было</span> ${escapeHtml(sourcingHistoryValue(field, change.before))}<br><span class="muted">Стало</span> ${escapeHtml(sourcingHistoryValue(field, change.after))}</dd>`).join('')}</dl>
  </li>`).join('')}</ol>`;
}

sourcingHistoryDialog.addEventListener('close', () => {
  if (!sourcingHistoryDialog.open) sourcingHistoryContent.replaceChildren();
});
$('#sourcing-rows').addEventListener('click', async (event) => {
  const button = event.target.closest('button[data-sourcing-history]');
  if (!button || !admin() || sourcingHistoryDialog.open) return;
  const user = state.user;
  const serial = ++sourcingHistoryRequest;
  const id = Number(button.dataset.sourcingHistory);
  const current = () => serial === sourcingHistoryRequest && state.user === user && sourcingHistoryDialog.open;
  $('#sourcing-history-title').textContent = `История изменений заявки №${id}`;
  sourcingHistoryContent.textContent = 'Загружаем историю…';
  sourcingHistoryDialog.showModal();
  try {
    const events = await request('/api/sourcing/' + id + '/history');
    if (current()) sourcingHistoryContent.innerHTML = renderSourcingHistory(events);
  } catch (error) {
    if (current()) sourcingHistoryContent.textContent = error.message;
  }
});

$('#sourcing-rows').addEventListener('click', (event) => {
  const button = event.target.closest('button[data-edit-request]');
  if (!button || !admin() || sourcingEditDialog.open || sourcingEditSubmit.disabled) return;
  const row = sourcingRows.find((item) => item.id === Number(button.dataset.editRequest));
  if (!row || row.stage !== 'purchased') return;
  for (const field of ['model', 'size', 'reference', 'contact', 'notes', 'estimate']) {
    sourcingEditForm.elements[field].value = row[field];
  }
  sourcingEditForm.elements.quote.value = row.quote ? (row.quote / 100).toFixed(2).replace('.', ',') : '';
  sourcingEditForm.dataset.requestId = row.id;
  sourcingEditForm.dataset.revision = row.revision;
  $('#sourcing-edit-title').textContent = `Редактировать заявку №${row.id}`;
  sourcingEditError.hidden = true;
  sourcingEditDialog.showModal();
});

sourcingEditCancel.addEventListener('click', () => sourcingEditDialog.close());
sourcingEditDialog.addEventListener('cancel', (event) => {
  if (sourcingEditSubmit.disabled) event.preventDefault();
});
sourcingEditForm.addEventListener('input', () => { sourcingEditError.hidden = true; });
sourcingEditForm.addEventListener('submit', run(async () => {
  if (!admin() || sourcingEditSubmit.disabled) return;
  const { requestId, revision } = sourcingEditForm.dataset;
  sourcingEditSubmit.disabled = sourcingEditCancel.disabled = true;
  sourcingEditError.hidden = true;
  try {
    const result = await post('/api/sourcing/' + requestId + '/edit', {
      ...Object.fromEntries(new FormData(sourcingEditForm)), revision: Number(revision),
    });
    if (!sourcingEditDialog.open) return;
    sourcingEditDialog.close();
    await loadSourcingInbox();
    notice(result.revision === Number(revision) ? 'Данные заявки не изменились.' : 'Изменения в заявке сохранены.');
  } catch (error) {
    if (!sourcingEditDialog.open) return;
    sourcingEditError.textContent = error.message;
    sourcingEditError.hidden = false;
  } finally {
    sourcingEditSubmit.disabled = sourcingEditCancel.disabled = false;
  }
}));

async function loadSourcingStatus(id, token, requested) {
  const box = $('#sourcing-status-content');
  box.textContent = 'Загружаем заявку…';
  try {
    const row = await request('/api/sourcing/' + id, { headers: { Authorization: 'Bearer ' + token } });
    if (location.hash.slice(1) !== requested) return;
    box.innerHTML = `<h2>№${row.id} · ${escapeHtml(row.model)} · EU ${escapeHtml(row.size)}</h2>
      <p><strong>${escapeHtml(sourcingStages[row.stage])}</strong></p>${sourcingQuote(row)}`;
  } catch (error) {
    if (location.hash.slice(1) === requested) box.textContent = error.message;
  }
}

$('#refresh-sourcing').addEventListener('click', () => loadSourcingInbox());
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !$('#staff-sourcing').hidden) loadSourcingInbox(true);
});

const sourcingForm = $('#sourcing-form');
const sourcingResult = $('#sourcing-result');

function showSourcingStatus(message, error = false) {
  if (error) sourcingResult.textContent = message;
  else {
    const title = document.createElement('strong');
    title.textContent = message;
    const description = document.createElement('p');
    description.textContent = 'Проверим наличие пары и свяжемся по указанному контакту.';
    sourcingResult.replaceChildren(title, description);
  }
  sourcingResult.classList.toggle('field-error', error);
  sourcingResult.hidden = false;
}

const sourcingFields = {
  reference: {
    hint: 'Вставь полный адрес карточки Nike США, например https://www.nike.com/t/…',
    error: $('#nike-reference-error'),
    check(text) {
      if (!/^https:\/\/(?:www\.)?nike\.com\//i.test(text) || /\s/.test(text)) return false;
      return /^\/(?:us\/)?t\/[A-Za-z0-9-]+(?:\/[A-Za-z0-9-]+)?\/?$/.test(new URL(text).pathname);
    },
  },
  contact: {
    hint: 'Укажи почту name@example.com или Telegram в формате @username либо t.me/username.',
    error: $('#sourcing-contact-error'),
    check(text) {
      if (/^(?:@[a-z0-9_]{5,32}|(?:https:\/\/)?t\.me\/[a-z0-9_]{5,32}\/?)$/i.test(text)) return true;
      const local = text.split('@')[0];
      return local.length <= 64 && !/^\.|\.$|\.\./.test(local) &&
        /^[a-z0-9.!#$%&'*+/=?^_{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$/i.test(text);
    },
  },
};

function markSourcingField(input, message) {
  const error = sourcingFields[input.name].error;
  error.textContent = message;
  error.hidden = !message;
  input.setAttribute('aria-invalid', String(Boolean(message)));
}

function validateSourcingField(input) {
  const field = sourcingFields[input.name];
  let valid = false;
  try { valid = field.check(input.value.trim()); } catch { /* URL parsing failed. */ }
  markSourcingField(input, valid ? '' : field.hint);
  return valid;
}

sourcingForm.addEventListener('input', (event) => {
  sourcingResult.hidden = true;
  if (sourcingFields[event.target.name]) markSourcingField(event.target, '');
});
for (const name of Object.keys(sourcingFields)) {
  const input = sourcingForm.elements[name];
  input.addEventListener('blur', () => { if (input.value.trim()) validateSourcingField(input); });
  input.addEventListener('invalid', () => validateSourcingField(input));
}
sourcingForm.addEventListener('submit', run(async (event) => {
  const form = event.currentTarget;
  const invalid = Object.keys(sourcingFields).map((name) => form.elements[name])
    .filter((input) => !validateSourcingField(input));
  if (invalid.length) {
    invalid[0].focus();
    return;
  }
  const submit = form.querySelector('button');
  sourcingResult.hidden = true;
  $('#sourcing-status-link').hidden = true;
  submit.disabled = true;
  try {
    const result = await post('/api/sourcing', Object.fromEntries(new FormData(form)));
    form.reset();
    showSourcingStatus(`Заявка №${result.id} принята`);
    $('#sourcing-status-link a').href = '#request-' + result.id + '-' + result.token;
    $('#sourcing-status-link').hidden = false;
  } catch (error) {
    showSourcingStatus(`Заявка не отправлена. ${error.message}`, true);
  } finally {
    submit.disabled = false;
  }
}));

function openSourcing(product, includeSize) {
  const form = $('#sourcing-form');
  form.elements.model.value = product.name.includes(product.brand) ? product.name : `${product.brand} ${product.name}`;
  form.elements.size.value = includeSize ? product.size : '';
  form.elements.reference.value = '';
  markSourcingField(form.elements.reference, '');
  $('#sourcing-result').hidden = true;
  $('#sourcing-status-link').hidden = true;
  location.hash = 'sourcing';
}
