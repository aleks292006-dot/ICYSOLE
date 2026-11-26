'use strict';

const $ = (selector) => document.querySelector(selector);
const money = (cents) => new Intl.NumberFormat('ru-RU', {
  style: 'currency', currency: 'RUB', maximumFractionDigits: cents % 100 ? 2 : 0,
}).format(cents / 100);
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (char) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[char]);
const state = { user: null, products: [], cart: new Map(), request: 0, checkout: null, audience: '', returnToCheckout: false };
const staff = () => ['admin', 'manager'].includes(state.user?.role);
const manager = () => state.user?.role === 'manager';
const admin = () => state.user?.role === 'admin';
const orderStatusLabels = {
  'новый': 'Ожидает оплаты',
  'в обработке': 'В обработке',
  'в доставке': 'В доставке',
  'доставлен': 'Доставлен',
  'отменён': 'Отменён',
  'истёк': 'Истёк',
};
const orderStatus = (status) => orderStatusLabels[status] ?? status;
const orderPayment = (order) => ['отменён', 'истёк'].includes(order.status) ? '—' : order.paid ? 'Оплачен' : 'Не оплачен';
const deliveryStages = ['в обработке', 'в доставке', 'доставлен'];
const today = new Intl.DateTimeFormat('sv-SE').format(new Date());
let noticeTimer;
let paymentTimer;
let expiredOnScreen;
let sourcingTimer;
let sourcingRequest = 0;
let sourcingMarkup;
let inventoryItems = [];
let managedOrders = [];
let managedOrder;
let selectedQueue = 'в обработке';
const resetRoutePattern = /^reset-password-([a-f0-9]{64})$/;

function notice(message, error = false) {
  const box = $('#notice');
  box.textContent = message;
  box.classList.toggle('error', error);
  box.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.hidden = true; }, 5000);
}

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error), { status: response.status });
  return data;
}

function post(path, data) {
  return request(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  });
}

function run(action) {
  return async (event) => {
    event?.preventDefault();
    try { await action(event); } catch (error) { notice(error.message, true); }
  };
}
