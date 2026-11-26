function checkbox(name, value, label = value) {
  return `<label><input type="checkbox" name="${name}" value="${escapeHtml(value)}"> ${escapeHtml(label)}</label>`;
}

function renderFilters(categories, facets) {
  const form = $('#filters');
  const previous = new FormData(form);
  $('#categories').innerHTML = `<fieldset><legend>Категории</legend>${Object.entries(categories).map(([group, children]) =>
    `<div class="category-group">${checkbox('group', group)}<div class="child">${children.map((child) =>
      checkbox('category', child)).join('')}</div></div>`).join('')}</fieldset>`;
  const names = { brand: 'Бренд', size: 'Размер EU' };
  $('#facets').innerHTML = Object.entries(names).filter(([name]) => facets[name]?.length).map(([name, label]) =>
    `<fieldset><legend>${label}</legend>${facets[name].map((value) => checkbox(name, value)).join('')}</fieldset>`).join('');
  $('#extra-filters').hidden = !facets.color?.length;
  $('#color-facet').innerHTML = facets.color?.length
    ? `<fieldset><legend>Цвет</legend>${facets.color.map((value) => checkbox('color', value)).join('')}</fieldset>` : '';
  for (const input of form.querySelectorAll('#categories input, #facets input, #color-facet input')) {
    input.checked = previous.getAll(input.name).includes(input.value);
  }
  for (const group of form.querySelectorAll('.category-group')) {
    updateCategory(group);
  }
}

function updateCategory(group) {
  const parent = group.querySelector('[name=group]');
  const total = group.querySelectorAll('[name=category]').length;
  const selected = group.querySelectorAll('[name=category]:checked').length;
  parent.checked = selected === total;
  parent.indeterminate = selected > 0 && selected < total;
}

function variantDetails(item) {
  if (item.stock) return { price: money(item.price), stock: 'В Москве', action: 'В корзину' };
  if (item.sourceable) return { price: 'По запросу', stock: 'Под заказ с Nike США', action: 'Запросить пару' };
  return { price: '', stock: 'Нет в наличии', action: 'Нет в наличии', disabled: true };
}

async function loadCatalog() {
  const serial = ++state.request;
  const params = new URLSearchParams(new FormData($('#filters')));
  params.delete('group');
  params.set('q', $('#query').value);
  params.set('sort', $('#sort').value);
  params.set('audience', state.audience);
  const data = await request('/api/catalog?' + params);
  if (serial !== state.request) return;
  state.products = data.products;
  renderFilters(data.categories, data.facets);
  const groups = new Map();
  for (const p of data.products) {
    const key = p.model_id;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(p);
  }
  $('#product-count').textContent = `Найдено моделей: ${groups.size}`;
  $('#products').innerHTML = [...groups.values()].map((variants) => renderProductCard(
    variants, variants.find((item) => item.stock > 0) || variants[0], true,
  )).join('') || '<p>По этим условиям товары не найдены.</p>';
  for (const chip of document.querySelectorAll('[data-brand]')) {
    const checked = [...$('#filters').querySelectorAll('[name=brand]:checked')].some((input) => input.value === chip.dataset.brand);
    chip.setAttribute('aria-pressed', String(checked));
  }
  for (const chip of document.querySelectorAll('[data-audience]')) {
    chip.setAttribute('aria-pressed', String(chip.dataset.audience === state.audience));
  }
}

function renderProductCard(variants, p, catalogCard = false) {
    const details = variantDetails(p);
    return `<article class="card">
      ${p.image ? `<button type="button" class="photo-trigger" data-photo="${p.id}" aria-label="Увеличить фото ${escapeHtml(p.name)}">
        <img class="product-photo" src="${escapeHtml(p.image)}" alt="${escapeHtml(p.brand + ' ' + p.name)}" width="480" height="360" loading="lazy">
      </button>` : ''}
      <p class="category">${escapeHtml(p.brand)} · ${escapeHtml(p.category)}</p>
      ${catalogCard ? `<h2><a class="product-link" data-product-link href="#product-${p.model_id}-${p.id}">${escapeHtml(p.name)}</a></h2>`
        : `<h1>${escapeHtml(p.name)}</h1>`}
      <p class="muted">${escapeHtml(p.description)}</p>
      <p>${escapeHtml(p.color)}</p>
      <label class="variant">Размер EU<select aria-label="Размер EU — ${escapeHtml(p.name)}" data-variant>
      ${variants.map((item) => `<option value="${item.id}" ${item.id === p.id ? 'selected' : ''}>${escapeHtml(item.size)}${item.stock ? '' : item.sourceable ? ' · под заказ' : ' · нет в наличии'}</option>`).join('')}
      </select></label>
      <div class="row"><strong data-price>${details.price}</strong><span data-stock class="stock-label">${details.stock}</span></div>
      <button data-product="${p.id}" ${details.disabled ? 'disabled' : ''}>${details.action}</button>
      ${p.sourceable ? `<button type="button" class="plain other-size" data-other="${p.id}">Запросить другой размер</button>` : ''}
    </article>`;
}

async function loadProductPage(model, variant, requested) {
  $('#product-detail').textContent = 'Загружаем карточку…';
  const { products } = await request('/api/catalog?model=' + model);
  if (location.hash.slice(1) !== requested) return;
  state.products = products;
  const selected = products.find((product) => product.id === Number(variant))
    || products.find((product) => product.stock > 0) || products[0];
  $('#product-detail').innerHTML = selected ? renderProductCard(products, selected) : '<p>Карточка недоступна.</p>';
}

$('.audience-tabs').addEventListener('click', run(async (event) => {
  const chip = event.target.closest('[data-audience]');
  if (!chip) return;
  state.audience = chip.dataset.audience;
  await loadCatalog();
}));

$('.brand-chips').addEventListener('click', run(async (event) => {
  const brand = event.target.closest('[data-brand]')?.dataset.brand;
  if (!brand) return;
  const input = [...$('#filters').querySelectorAll('[name=brand]')].find((item) => item.value === brand);
  if (input) {
    input.checked = !input.checked;
    await loadCatalog();
  }
}));

$('#filters').addEventListener('change', (event) => {
  const group = event.target.closest('.category-group');
  if (!group) return;
  if (event.target.name === 'group') {
    for (const child of group.querySelectorAll('[name=category]')) child.checked = event.target.checked;
  }
  updateCategory(group);
});
$('#filters').addEventListener('submit', run(loadCatalog));
$('#filters').addEventListener('reset', () => {
  setTimeout(() => run(loadCatalog)(), 0);
});
$('#search').addEventListener('submit', run(loadCatalog));
$('#sort').addEventListener('change', run(loadCatalog));
let suggestionTimer;
$('#query').addEventListener('input', () => {
  clearTimeout(suggestionTimer);
  const q = $('#query').value.trim();
  $('#suggestions').replaceChildren();
  if (q.length < 2) return;
  suggestionTimer = setTimeout(run(async () => {
    const rows = await request('/api/suggestions?' + new URLSearchParams({ q }));
    if (q !== $('#query').value.trim()) return;
    $('#suggestions').replaceChildren(...rows.map(({ name }) => new Option(name, name)));
  }), 160);
});


document.addEventListener('change', (event) => {
  if (!event.target.matches('[data-variant]')) return;
  const product = state.products.find((p) => p.id === Number(event.target.value));
  if (!product) return;
  const card = event.target.closest('.card');
  const button = card.querySelector('[data-product]');
  const details = variantDetails(product);
  button.dataset.product = product.id;
  button.textContent = details.action;
  button.disabled = Boolean(details.disabled);
  card.querySelector('[data-price]').textContent = details.price;
  card.querySelector('[data-stock]').textContent = details.stock;
  const link = card.querySelector('[data-product-link]');
  if (link) link.href = `#product-${product.model_id}-${product.id}`;
});

const cartStorage = 'icysole-cart-v1';

function savedCart() {
  try {
    const entries = JSON.parse(localStorage.getItem(cartStorage) || '[]');
    if (!Array.isArray(entries)) return new Map();
    return new Map(entries.slice(0, 50).filter((entry) =>
      Array.isArray(entry) && /^[1-9][0-9]{0,9}$/.test(String(entry[0])) &&
      Number.isInteger(entry[1]) && entry[1] >= 1 && entry[1] <= 99
    ).map(([id, quantity]) => [Number(id), quantity]));
  } catch {
    return new Map();
  }
}

async function refreshCart(quantities, restore = false) {
  if (!quantities.size) return;
  const query = new URLSearchParams();
  for (const id of quantities.keys()) query.append('id', id);
  const { products } = await request('/api/catalog?' + query);
  const available = new Map(products.map((p) => [p.id, p]));
  let adjusted = false;
  for (const [id, savedQuantity] of quantities) {
    const current = state.cart.get(id);
    if (!current && !restore) continue;
    const product = available.get(id);
    const requested = current?.quantity || savedQuantity;
    const quantity = Math.min(requested, product?.stock || 0);
    if (quantity) state.cart.set(id, { ...product, quantity });
    else state.cart.delete(id);
    adjusted ||= quantity !== requested;
  }
  renderCart();
  if (adjusted) notice('Корзина обновлена с учётом доступных остатков.');
}

function renderCart(persist = true) {
  const items = [...state.cart.values()];
  if (persist) {
    try {
      localStorage.setItem(cartStorage, JSON.stringify(items.map(({ id, quantity }) => [id, quantity])));
    } catch {
      // The cart still works when browser storage is unavailable.
    }
  }
  $('#nav-cart').textContent = `Корзина · ${items.reduce((count, item) => count + item.quantity, 0)}`;
  $('#checkout-row').hidden = !items.length;
  $('#cart-total').textContent = `Итого: ${money(items.reduce((sum, item) => sum + item.price * item.quantity, 0))}`;
  $('#cart-items').innerHTML = items.length ? `<div class="table-wrap"><table><thead><tr>
    <th>Товар</th><th>Количество</th><th>Сумма</th><th><span class="sr">Удаление товара</span></th></tr></thead><tbody>
    ${items.map((p) => `<tr><td><div class="cart-product">
      ${p.image ? `<img src="${escapeHtml(p.image)}" alt="" width="64" height="52">` : ''}
      <span><strong>${escapeHtml(p.brand)} ${escapeHtml(p.name)}</strong><small>EU ${escapeHtml(p.size)} · ${escapeHtml(p.color)}</small></span>
    </div></td>
      <td><input aria-label="Количество товара ${escapeHtml(p.name)}" type="number" min="1" max="${p.stock || 99}" value="${p.quantity}" data-quantity="${p.id}"></td>
      <td>${money(p.price * p.quantity)}</td><td><button type="button" class="cart-remove" data-remove="${p.id}" aria-label="Удалить ${escapeHtml(p.name)}">×</button></td></tr>`).join('')}
    </tbody></table></div>` : '<p>Корзина пуста. Добавьте товары из каталога.</p>';
}

document.addEventListener('click', (event) => {
  const photo = state.products.find((p) => p.id === Number(event.target.closest('[data-photo]')?.dataset.photo));
  if (photo?.image) {
    const title = `${photo.brand} ${photo.name}`;
    $('#photo-title').textContent = title;
    $('#enlarged-photo').alt = title;
    $('#enlarged-photo').src = photo.image;
    $('#product-photo-dialog').showModal();
    return;
  }
  const other = state.products.find((p) => p.id === Number(event.target.closest('[data-other]')?.dataset.other));
  if (other?.sourceable) {
    openSourcing(other, false);
    return;
  }
  const id = Number(event.target.closest('[data-product]')?.dataset.product);
  const product = state.products.find((p) => p.id === id);
  if (!product) return;
  if (!product.stock) {
    if (product.sourceable) openSourcing(product, true);
    return;
  }
  const quantity = (state.cart.get(id)?.quantity || 0) + 1;
  if (quantity > Math.min(product.stock || 99, 99)) return notice('Достигнуто доступное количество.', true);
  if (!state.cart.has(id) && state.cart.size >= 50) return notice('В корзине может быть до 50 позиций.', true);
  state.cart.set(id, { ...product, quantity });
  renderCart();
  notice(`${product.name} — в корзине`);
});
$('#product-photo-dialog').addEventListener('click', (event) => {
  if (event.target === event.currentTarget) {
    const bounds = event.currentTarget.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) event.currentTarget.close();
  }
});
$('#cart-items').addEventListener('change', (event) => {
  const item = state.cart.get(Number(event.target.dataset.quantity));
  if (!item) return;
  const value = Number(event.target.value);
  if (Number.isInteger(value)) item.quantity = Math.max(1, Math.min(value, item.stock || 99, 99));
  renderCart();
});
$('#cart-items').addEventListener('click', (event) => {
  const id = Number(event.target.closest('[data-remove]')?.dataset.remove);
  if (!state.cart.delete(id)) return;
  renderCart();
});
