'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const TOKEN_KEY = 'campus_food_token';

const DEMO_ACCOUNTS = [
  { phone: '13800000001', label: '学生', desc: '下单 / 支付 / 查看配送' },
  { phone: '13900000001', label: '食堂窗口', desc: '接单 / 出餐' },
  { phone: '13900000004', label: '校外商家', desc: '接单 / 骑手到校门' },
  { phone: '13700000001', label: '校内配送员', desc: '取餐 / 送到宿舍楼' },
  { phone: '13600000001', label: '宿舍送餐员', desc: '楼内任务 / 取餐码核验' },
  { phone: '13500000001', label: '管理员', desc: '运营数据总览' },
];

const STATUS_TEXT = {
  PENDING_PAYMENT: '待支付',
  PAID: '待接单',
  ACCEPTED: '备餐中',
  READY_FOR_PICKUP: '待取餐',
  PICKED_UP: '校内配送中',
  AT_BUILDING: '已到宿舍楼',
  OUT_FOR_DELIVERY: '楼内配送中',
  COMPLETED: '已送达',
  CANCELLED: '已取消',
};

const ADMIN_STATUS_ORDER = [
  'PENDING_PAYMENT',
  'PAID',
  'ACCEPTED',
  'READY_FOR_PICKUP',
  'PICKED_UP',
  'AT_BUILDING',
  'OUT_FOR_DELIVERY',
  'COMPLETED',
  'CANCELLED',
];

const ADMIN_STATUS_LABEL = {
  PENDING_PAYMENT: '待支付',
  PAID: '待接单',
  ACCEPTED: '备餐中 / 已接单',
  READY_FOR_PICKUP: '待取餐 / 已到校门',
  PICKED_UP: '校内配送中',
  AT_BUILDING: '已到宿舍楼',
  OUT_FOR_DELIVERY: '楼内配送中',
  COMPLETED: '已送达',
  CANCELLED: '已取消',
};

const ROLE_TEXT = {
  STUDENT: '学生',
  CANTEEN: '食堂窗口',
  MERCHANT: '校外商家',
  RUNNER: '校内配送员',
  DORM: '宿舍送餐员',
  ADMIN: '管理员',
};

const state = {
  token: localStorage.getItem(TOKEN_KEY) || '',
  user: null,
  shops: [],
  studentView: 'shops',
  studentTab: 'shops',
  shopFilter: 'ALL',
  shopId: null,
  orderId: null,
  shopData: null,
  buildings: null,
  cart: { shopId: null, items: {} },
  orders: [],
  order: null,
  payKey: null,
  runnerTab: 'open',
  dormTab: 'open',
  activeOrderId: null,
  checkoutKey: null,
  modal: null,
};

/* ------------------------------------------------------------------ */
/* Utilities                                                          */
/* ------------------------------------------------------------------ */
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

function yuan(cents) {
  return (Number(cents || 0) / 100).toFixed(2);
}

function formatTime(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return '—';
  if (seconds < 1) return '不足 1 秒';
  if (seconds < 60) return `${Number(seconds).toFixed(1)} 秒`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return `${minutes} 分 ${rest} 秒`;
}

function firstChar(text) {
  const chars = Array.from(String(text || '').trim());
  return chars.length ? chars[0] : '食';
}

function newIdemKey() {
  if (window.crypto && typeof window.crypto.randomUUID === 'function') {
    return window.crypto.randomUUID();
  }
  return `k-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function roleLabel(role) {
  return ROLE_TEXT[role] || role;
}

function orderStatusText(status, shopType) {
  if (status === 'READY_FOR_PICKUP') {
    return shopType === 'MERCHANT' ? '已到校门' : '待取餐';
  }
  return STATUS_TEXT[status] || status;
}

function badge(status, shopType) {
  return `<span class="status-chip" data-status="${esc(status)}">${esc(orderStatusText(status, shopType))}</span>`;
}

function topbar() {
  const user = state.user;
  return `<header class="topbar">
    <div class="topbar-inner">
      <button type="button" class="brand" data-action="brand-home">
        <span class="logo-mark">食</span>
        <span><strong>校园食光</strong><em>点餐 · 配送</em></span>
      </button>
      <div class="topbar-right">
        <span class="role-pill">${esc(roleLabel(user.role))}</span>
        <span class="user-name">${esc(user.name)}</span>
        <button type="button" class="btn btn-ghost btn-small" data-action="logout">退出</button>
      </div>
    </div>
  </header>`;
}

function loadingHtml() {
  return `<div class="loading"><span class="spinner"></span><span>正在加载…</span></div>`;
}

function emptyHtml(icon, title, text, action = '') {
  return `<div class="empty">
    <div class="empty-icon">${esc(icon)}</div>
    <h3>${esc(title)}</h3>
    <p>${esc(text)}</p>
    ${action}
  </div>`;
}

function showToast(message, type = 'info') {
  const root = $('#toast-root');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => {
    el.style.transition = 'opacity .2s ease';
    el.style.opacity = '0';
    setTimeout(() => el.remove(), 220);
  }, 2600);
}

function openModal(html) {
  const root = $('#modal-root');
  root.innerHTML = `<div class="modal-backdrop">${html}</div>`;
  document.body.style.overflow = 'hidden';
}

function closeModal() {
  $('#modal-root').innerHTML = '';
  document.body.style.overflow = '';
  state.activeOrderId = null;
}

/* ------------------------------------------------------------------ */
/* API                                                                */
/* ------------------------------------------------------------------ */
async function api(path, options = {}) {
  const { method = 'GET', body, idem, auth = true } = options;
  const headers = { 'Content-Type': 'application/json' };
  if (auth && state.token) headers.Authorization = `Bearer ${state.token}`;
  if (idem) headers['Idempotency-Key'] = idem;

  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store',
    });
  } catch (error) {
    throw new Error('网络异常，请稍后重试');
  }

  let json = null;
  try {
    json = await response.json();
  } catch (error) {
    json = null;
  }

  if (!response.ok || !json || json.code !== 0) {
    if (response.status === 401 && state.token && path !== '/api/auth/login') {
      clearSession();
      renderLogin();
    }
    throw new Error((json && json.message) || `请求失败（${response.status}）`);
  }
  return json.data;
}

/* ------------------------------------------------------------------ */
/* Session                                                            */
/* ------------------------------------------------------------------ */
function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  state.token = '';
  state.user = null;
  state.shopData = null;
  state.order = null;
  state.cart = { shopId: null, items: {} };
}

function resetViewState() {
  state.studentView = 'shops';
  state.studentTab = 'shops';
  state.shopFilter = 'ALL';
  state.shopId = null;
  state.orderId = null;
  state.order = null;
  state.payKey = null;
  state.shopData = null;
  state.cart = { shopId: null, items: {} };
  state.runnerTab = 'open';
  state.dormTab = 'open';
  state.checkoutKey = null;
  state.activeOrderId = null;
}

function renderLogin() {
  resetViewState();
  clearModal();
  const root = $('#login-root');
  const main = $('#main-root');
  main.classList.add('hidden');
  main.innerHTML = '';

  const chips = DEMO_ACCOUNTS.map((account) => `
    <button type="button" class="demo-chip" data-action="demo-login" data-phone="${account.phone}">
      <b>${esc(account.label)}</b>
      <span>${esc(account.desc)}</span>
    </button>`).join('');

  root.innerHTML = `<div class="login-shell">
    <section class="login-art">
      <div class="brand-line"><span class="logo-mark">食</span>校园食光</div>
      <h1>把食堂和外卖<br>都送到宿舍门口。</h1>
      <p class="lead">校园点餐配送小程序 · 可运行测试环境</p>
      <ul class="feature-list">
        <li><span>1</span>食堂窗口在线点单，出餐后由校内配送员取走</li>
        <li><span>2</span>校外外卖由商家骑手送到校门口，校内接力</li>
        <li><span>3</span>宿舍楼送餐员送到宿舍门口，取餐码核验</li>
      </ul>
      <div class="track-card">
        <div class="track-top"><span>配送到宿舍门口</span><span>约 18 分钟</span></div>
        <div class="track-steps">
          <div class="done"><i></i><b>已接单</b></div>
          <div class="done"><i></i><b>已出餐</b></div>
          <div class="done"><i></i><b>校内配送</b></div>
          <div><i></i><b>送达宿舍</b></div>
        </div>
      </div>
    </section>
    <section class="login-card">
      <p class="eyebrow">WELCOME BACK</p>
      <h2>登录演示账号</h2>
      <p class="sub">选择下方任一角色直接登录，体验对应的点单与配送流程。</p>
      <form id="loginForm" novalidate>
        <label class="field" for="login-phone">手机号
          <input id="login-phone" name="phone" inputmode="numeric" autocomplete="username" placeholder="请输入手机号">
        </label>
        <label class="field" for="login-password">密码
          <input id="login-password" name="password" type="password" autocomplete="current-password" placeholder="演示账号密码均为 123456">
        </label>
        <div id="login-error" class="form-error"></div>
        <button class="btn btn-primary btn-block" type="submit">登录</button>
      </form>
      <div class="demo-divider"><span>演示账号（密码均为 123456）</span></div>
      <div class="demo-grid">${chips}</div>
      <p class="login-note">这里是按校园点餐配送业务搭建的可运行测试环境，数据均为演示数据。</p>
    </section>
  </div>`;
}

function clearModal() {
  const root = $('#modal-root');
  if (root) root.innerHTML = '';
  document.body.style.overflow = '';
  state.activeOrderId = null;
}

async function doLogin(phone, password) {
  const errorEl = $('#login-error');
  if (errorEl) errorEl.textContent = '';
  if (!phone || !password) {
    if (errorEl) errorEl.textContent = '请输入手机号和密码';
    return;
  }
  try {
    const data = await api('/api/auth/login', {
      method: 'POST',
      body: { phone, password },
      auth: false,
    });
    state.token = data.token;
    localStorage.setItem(TOKEN_KEY, state.token);
    state.user = data.user;
    resetViewState();
    $('#login-root').innerHTML = '';
    $('#main-root').classList.remove('hidden');
    await render();
    showToast(`已以「${roleLabel(state.user.role)}」登录`, 'success');
  } catch (error) {
    if (errorEl) errorEl.textContent = error.message;
  }
}

async function doLogout() {
  try {
    await api('/api/auth/logout', { method: 'POST' });
  } catch (error) {
    // Clearing local state is still the right thing to do.
  }
  clearSession();
  renderLogin();
}

/* ------------------------------------------------------------------ */
/* Render dispatcher                                                  */
/* ------------------------------------------------------------------ */
async function render() {
  if (!state.user) {
    renderLogin();
    return;
  }
  const root = $('#main-root');
  root.classList.remove('hidden');
  $('#login-root').innerHTML = '';
  $('#modal-root').innerHTML = '';
  document.body.style.overflow = '';
  root.innerHTML = `${topbar()}<main class="page"><div class="content">${loadingHtml()}</div></main>`;

  try {
    switch (state.user.role) {
      case 'STUDENT':
        await renderStudent();
        break;
      case 'CANTEEN':
      case 'MERCHANT':
        await renderShop();
        break;
      case 'RUNNER':
        await renderRunner();
        break;
      case 'DORM':
        await renderDorm();
        break;
      case 'ADMIN':
        await renderAdmin();
        break;
      default:
        throw new Error('未知角色');
    }
  } catch (error) {
    root.innerHTML = `${topbar()}<main class="page"><div class="content"><div class="card">${emptyHtml(
      '!',
      '加载失败',
      error.message || '请稍后重试',
      '<button type="button" class="btn btn-primary btn-small" data-action="refresh">重试</button>'
    )}</div></div></main>`;
  }
}

/* ------------------------------------------------------------------ */
/* Student                                                            */
/* ------------------------------------------------------------------ */
function studentTabs() {
  return `<div class="seg">
    <button type="button" class="seg-btn ${state.studentTab === 'shops' ? 'active' : ''}" data-action="student-tab" data-tab="shops">点餐</button>
    <button type="button" class="seg-btn ${state.studentTab === 'orders' ? 'active' : ''}" data-action="student-tab" data-tab="orders">我的订单</button>
  </div>`;
}

function studentHeader() {
  return `<div class="page-head">
    <div>
      <p class="eyebrow">CAMPUS EATS</p>
      <h1>今天想吃点什么？</h1>
      <p class="sub">食堂窗口和校外外卖，都能送到宿舍门口。</p>
    </div>
    <button type="button" class="btn btn-ghost btn-small" data-action="refresh">刷新</button>
  </div>`;
}

function shopIcon(shop) {
  return `<div class="shop-icon ${shop.type === 'MERCHANT' ? 'merchant' : ''}">${shop.type === 'MERCHANT' ? '外' : '食'}</div>`;
}

function shopTypeTag(shop) {
  return `<span class="tag ${shop.type === 'MERCHANT' ? 'orange' : 'green'}">${shop.type === 'MERCHANT' ? '校外商家' : '食堂窗口'}</span>`;
}

function shopMeta(shop) {
  return `<div class="shop-meta">
    ${shopTypeTag(shop)}
    <span>配送费 ¥${yuan(shop.delivery_fee_cents)}</span>
    ${shop.min_order_cents > 0 ? `<span>起送 ¥${yuan(shop.min_order_cents)}</span>` : ''}
    ${shop.status === 'OPEN' ? '' : '<span class="tag red">休息中</span>'}
  </div>`;
}

async function renderStudent() {
  if (state.studentView === 'shop' && state.shopId) {
    await renderStudentShop();
    return;
  }
  if (state.studentView === 'order' && state.orderId) {
    await renderStudentOrder();
    return;
  }
  if (state.studentView === 'orders') {
    await renderStudentOrders();
    return;
  }
  await renderStudentShops();
}

async function renderStudentShops() {
  const shops = await api('/api/shops');
  state.shops = shops;
  const filtered = state.shopFilter === 'ALL' ? shops : shops.filter((shop) => shop.type === state.shopFilter);
  const filters = [['ALL', '全部'], ['CANTEEN', '食堂窗口'], ['MERCHANT', '校外商家']]
    .map(([key, label]) => `<button type="button" class="tag ${state.shopFilter === key ? 'green' : ''}" data-action="shop-filter" data-filter="${key}" style="border:0;cursor:pointer">${label}</button>`)
    .join('');

  const cards = filtered.map((shop) => {
    const closed = shop.status !== 'OPEN';
    return `<button type="button" class="shop-card ${closed ? 'is-closed' : ''}" ${closed ? '' : `data-action="open-shop" data-id="${shop.id}"`}>
      <div class="shop-top">${shopIcon(shop)}<div><h3 class="shop-name">${esc(shop.name)}</h3><p class="shop-location">${esc(shop.location)}</p></div></div>
      ${shopMeta(shop)}
    </button>`;
  }).join('');

  const root = $('#main-root');
  root.innerHTML = `${topbar()}<main class="page page--narrow"><div class="content">
    ${studentHeader()}
    ${studentTabs()}
    <div class="shop-meta" style="margin-bottom:14px">${filters}</div>
    ${cards ? `<div class="shop-grid">${cards}</div>` : `<div class="card">${emptyHtml('空', '暂时没有可展示的店铺', '请稍后刷新，或切换筛选条件。')}</div>`}
  </div></main>`;
}

async function renderStudentOrders() {
  const data = await api('/api/orders?page_size=50');
  state.orders = data.items;
  const cards = data.items.map((order) => {
    const first = order.items[0];
    const summary = first
      ? `${esc(first.dish_name)} × ${first.qty}${order.items.length > 1 ? ` 等 ${order.items.length} 种` : ''}`
      : '暂无餐品';
    const count = order.items.reduce((sum, item) => sum + item.qty, 0);
    return `<button type="button" class="order-card" data-action="open-order" data-id="${order.id}">
      <div class="order-card-top"><span class="order-no">${esc(order.order_no)}</span>${badge(order.status, order.shop.type)}</div>
      <h3 class="order-shop">${esc(order.shop.name)}</h3>
      <div class="shop-location">${summary}</div>
      <div class="order-line"><span>${esc(order.building.name)} · ${esc(order.room)}</span><b>¥${yuan(order.total_cents)}</b></div>
      <div class="order-line"><span>${formatTime(order.created_at)}</span><span>${count} 件</span></div>
    </button>`;
  }).join('');

  const root = $('#main-root');
  root.innerHTML = `${topbar()}<main class="page page--narrow"><div class="content">
    ${studentHeader()}
    ${studentTabs()}
    ${cards
      ? `<div class="order-list">${cards}</div>`
      : `<div class="card">${emptyHtml('单', '还没有订单', '去点一份食堂窗口或校外商家，开启第一单。', '<button type="button" class="btn btn-primary btn-small" data-action="student-tab" data-tab="shops">去点餐</button>')}</div>`}
  </div></main>`;
}

async function renderStudentShop() {
  const data = await api(`/api/shops/${state.shopId}`);
  state.shopData = data;
  if (!state.buildings) {
    state.buildings = await api('/api/buildings');
  }
  if (!state.cart || state.cart.shopId !== state.shopId) {
    state.cart = { shopId: state.shopId, items: {} };
  }
  const { shop, dishes } = data;
  const closed = shop.status !== 'OPEN';

  const dishRows = dishes.map((dish) => {
    const qty = state.cart.items[dish.id] || 0;
    const out = dish.stock <= 0;
    return `<div class="dish-row">
      <div class="dish-thumb">${esc(firstChar(dish.name))}</div>
      <div class="dish-info">
        <div class="dish-name">${esc(dish.name)}${out ? ' <span class="tag red">售罄</span>' : ''}</div>
        <div class="dish-desc">${esc(dish.description || '校园食堂现做')}</div>
        <div class="dish-price">¥${yuan(dish.price_cents)}<span class="stock ${dish.stock <= 5 ? 'low' : ''}">库存 ${dish.stock}</span></div>
      </div>
      <div class="qty-control">
        <button type="button" data-action="cart-minus" data-id="${dish.id}" ${qty <= 0 ? 'disabled' : ''} aria-label="减少">−</button>
        <span class="qty-value" id="qty-${dish.id}">${qty}</span>
        <button type="button" data-action="cart-plus" data-id="${dish.id}" ${qty >= dish.stock || out || closed ? 'disabled' : ''} aria-label="增加">+</button>
      </div>
    </div>`;
  }).join('');

  const root = $('#main-root');
  root.innerHTML = `${topbar()}<main class="page page--narrow has-cart"><div class="content">
    <div class="detail-head"><button type="button" class="link-btn" data-action="back-shops">← 返回店铺列表</button></div>
    <div class="shop-hero">
      ${shopIcon(shop)}
      <div>
        <h1>${esc(shop.name)}</h1>
        <p>${esc(shop.location)}</p>
        <div style="margin-top:8px">${shopMeta(shop)}</div>
      </div>
    </div>
    ${closed ? '<div class="cancel-banner">店铺休息中，暂不接单。</div>' : ''}
    <div class="dish-list">${dishRows || emptyHtml('菜', '暂无菜品', '这个店铺暂时没有上架菜品。')}</div>
    <div id="cart-bar" class="cart-bar">${cartBarHtml()}</div>
  </div></main>`;
}

function cartLines() {
  if (!state.shopData) return [];
  const { shop, dishes } = state.shopData;
  return dishes
    .map((dish) => ({ dish, qty: state.cart.items[dish.id] || 0 }))
    .filter((line) => line.qty > 0)
    .map((line) => ({ ...line, amount: line.dish.price_cents * line.qty }));
}

function cartBarHtml() {
  if (!state.shopData) return '';
  const { shop } = state.shopData;
  const lines = cartLines();
  const qty = lines.reduce((sum, line) => sum + line.qty, 0);
  const subtotal = lines.reduce((sum, line) => sum + line.amount, 0);
  const short = Math.max(0, shop.min_order_cents - subtotal);
  const disabled = qty === 0 || short > 0 || shop.status !== 'OPEN';
  return `<div class="cart-total">
      <span>合计${qty ? ` · ${qty} 件` : ''}</span>
      <strong>¥${yuan(subtotal + (qty ? shop.delivery_fee_cents : 0))}</strong>
      <small class="${short > 0 ? 'warn' : ''}">${qty === 0 ? '选好餐后去结算' : short > 0 ? `还差 ¥${yuan(short)} 起送` : `含配送费 ¥${yuan(shop.delivery_fee_cents)}`}</small>
    </div>
    <button type="button" class="btn btn-primary" data-action="checkout" ${disabled ? 'disabled' : ''}>去结算${qty ? `（${qty}）` : ''}</button>`;
}

function changeQty(dishId, delta) {
  if (!state.shopData) return;
  const dish = state.shopData.dishes.find((item) => item.id === dishId);
  if (!dish) return;
  if (state.shopData.shop.status !== 'OPEN') {
    showToast('店铺休息中，暂不接单', 'error');
    return;
  }
  const current = state.cart.items[dishId] || 0;
  const next = Math.min(dish.stock, Math.max(0, current + delta));
  if (next === current) {
    if (delta > 0 && current >= dish.stock) showToast('库存不足', 'error');
    return;
  }
  if (next === 0) delete state.cart.items[dishId];
  else state.cart.items[dishId] = next;
  state.checkoutKey = null;

  const qtyEl = document.getElementById(`qty-${dishId}`);
  if (qtyEl) qtyEl.textContent = String(next);
  const minus = document.querySelector(`[data-action="cart-minus"][data-id="${dishId}"]`);
  const plus = document.querySelector(`[data-action="cart-plus"][data-id="${dishId}"]`);
  if (minus) minus.disabled = next <= 0;
  if (plus) plus.disabled = next >= dish.stock || dish.stock <= 0;
  const bar = $('#cart-bar');
  if (bar) bar.innerHTML = cartBarHtml();
}

async function openCheckoutModal() {
  if (!state.shopData) return;
  const { shop } = state.shopData;
  const lines = cartLines();
  if (!lines.length) {
    showToast('请先选择餐品', 'error');
    return;
  }
  const subtotal = lines.reduce((sum, line) => sum + line.amount, 0);
  if (subtotal < shop.min_order_cents) {
    showToast(`还差 ¥${yuan(shop.min_order_cents - subtotal)} 起送`, 'error');
    return;
  }
  if (!state.buildings) state.buildings = await api('/api/buildings');
  state.checkoutKey = newIdemKey();

  const summary = lines.map((line) => `<div class="summary-line"><span>${esc(line.dish.name)} × ${line.qty}</span><span>¥${yuan(line.amount)}</span></div>`).join('');
  const buildingOptions = state.buildings
    .map((building) => `<option value="${building.id}">${esc(building.name)} · ${esc(building.zone)}</option>`)
    .join('');

  openModal(`<div class="modal-sheet">
    <div class="modal-head">
      <div><p class="eyebrow">CHECKOUT</p><h2>确认订单</h2><p>${esc(shop.name)} · ${esc(shop.location)}</p></div>
      <button type="button" class="icon-btn" data-action="close-modal" aria-label="关闭">×</button>
    </div>
    <div class="summary-lines">
      ${summary}
      <div class="summary-line"><span>配送费</span><span>¥${yuan(shop.delivery_fee_cents)}</span></div>
      <div class="summary-line total"><span>合计</span><span>¥${yuan(subtotal + shop.delivery_fee_cents)}</span></div>
    </div>
    <div class="form-grid two">
      <label class="field" for="checkout-building">宿舍楼
        <select id="checkout-building"><option value="">请选择宿舍楼</option>${buildingOptions}</select>
      </label>
      <label class="field" for="checkout-room">宿舍房间
        <input id="checkout-room" maxlength="30" placeholder="例如 305">
      </label>
    </div>
    <label class="field" for="checkout-phone" style="margin-top:12px">联系电话
      <input id="checkout-phone" inputmode="numeric" maxlength="11" value="${esc(state.user.phone)}">
    </label>
    <label class="field" for="checkout-note">备注
      <textarea id="checkout-note" maxlength="100" placeholder="少辣、不要香菜、放门口…"></textarea>
    </label>
    <div class="modal-actions">
      <button type="button" class="btn btn-ghost" data-action="close-modal">再看看</button>
      <button type="button" class="btn btn-primary" data-action="submit-order">提交订单</button>
    </div>
  </div>`);
}

async function submitOrder() {
  const buildingId = Number($('#checkout-building')?.value || 0);
  const room = ($('#checkout-room')?.value || '').trim();
  const note = ($('#checkout-note')?.value || '').trim();
  const phone = ($('#checkout-phone')?.value || '').trim();
  if (!buildingId) {
    showToast('请选择宿舍楼', 'error');
    return;
  }
  if (!room) {
    showToast('请填写宿舍房间号', 'error');
    return;
  }
  const items = Object.entries(state.cart.items)
    .filter(([, qty]) => qty > 0)
    .map(([dishId, qty]) => ({ dish_id: Number(dishId), qty: Number(qty) }));
  if (!items.length) {
    showToast('购物车为空', 'error');
    return;
  }
  if (!state.checkoutKey) state.checkoutKey = newIdemKey();

  const button = document.querySelector('[data-action="submit-order"]');
  if (button) button.disabled = true;
  try {
    const order = await api('/api/orders', {
      method: 'POST',
      idem: state.checkoutKey,
      body: {
        shop_id: state.shopId,
        items,
        building_id: buildingId,
        room,
        note,
        contact_phone: phone,
      },
    });
    closeModal();
    state.cart = { shopId: null, items: {} };
    state.checkoutKey = null;
    state.studentView = 'order';
    state.studentTab = 'orders';
    state.orderId = order.id;
    state.order = order;
    state.payKey = { orderId: order.id, key: newIdemKey() };
    showToast('下单成功，请完成支付', 'success');
    await render();
  } catch (error) {
    showToast(error.message, 'error');
    if (button && button.isConnected) button.disabled = false;
  }
}

function stepsHtml(order) {
  const labels = [
    '提交订单',
    '支付成功',
    '商家接单',
    order.shop.type === 'MERCHANT' ? '已到校门' : '已出餐',
    '校内配送',
    '已送达',
  ];
  const indexMap = {
    PENDING_PAYMENT: 0,
    PAID: 1,
    ACCEPTED: 2,
    READY_FOR_PICKUP: 3,
    PICKED_UP: 4,
    AT_BUILDING: 4,
    OUT_FOR_DELIVERY: 4,
    COMPLETED: 5,
  };
  const index = indexMap[order.status];
  const steps = labels.map((label, i) => {
    const cls = i < index ? 'done' : i === index ? 'active' : '';
    return `<div class="step ${cls}"><span class="step-dot"></span><span class="step-label">${label}</span></div>`;
  }).join('');
  return `<div class="steps">${steps}</div>`;
}

function timelineHtml(order) {
  const events = order.events || [];
  const rows = events.map((event, i) => {
    const label = event.to_status === 'PENDING_PAYMENT'
      ? '提交订单'
      : orderStatusText(event.to_status, order.shop.type);
    return `<div class="timeline-item ${i === events.length - 1 ? 'latest' : ''}">
      <span class="timeline-dot"></span>
      <div class="timeline-content">
        <b>${esc(label)}</b>
        <span>${esc(event.note || '')}</span>
        <time>${formatTime(event.created_at)}</time>
      </div>
    </div>`;
  }).join('');
  return `<div class="timeline">${rows}</div>`;
}

async function renderStudentOrder() {
  const order = await api(`/api/orders/${state.orderId}`);
  state.order = order;
  if (order.status === 'PENDING_PAYMENT') {
    if (!state.payKey || state.payKey.orderId !== order.id) {
      state.payKey = { orderId: order.id, key: newIdemKey() };
    }
  } else {
    state.payKey = null;
  }

  const pickupVisible = ['PAID', 'ACCEPTED', 'READY_FOR_PICKUP', 'PICKED_UP', 'AT_BUILDING', 'OUT_FOR_DELIVERY'].includes(order.status);
  const pickupCode = pickupVisible && order.pickup_code
    ? `<div class="pickup-code"><span>取餐码</span><strong>${esc(order.pickup_code)}</strong><small>楼内送餐员送达时<br>请出示此取餐码</small></div>`
    : '';
  const cancelled = order.status === 'CANCELLED'
    ? `<div class="cancel-banner">订单已取消${order.cancel_reason ? `：${esc(order.cancel_reason)}` : ''}<br>取消时间：${formatTime(order.cancelled_at)}</div>`
    : '';
  const actions = [];
  if (order.status === 'PENDING_PAYMENT') {
    actions.push(`<button type="button" class="btn btn-primary" data-action="pay-order">模拟支付 ¥${yuan(order.total_cents)}</button>`);
  }
  if (['PENDING_PAYMENT', 'PAID'].includes(order.status)) {
    actions.push('<button type="button" class="btn btn-danger-ghost" data-action="cancel-order">取消订单</button>');
  }

  const itemRows = order.items.map((item) => `<div class="item-line">
    <span>${esc(item.dish_name)}</span><span class="qty">× ${item.qty}</span><span class="amount">¥${yuan(item.subtotal_cents)}</span>
  </div>`).join('');

  const root = $('#main-root');
  root.innerHTML = `${topbar()}<main class="page page--narrow"><div class="content">
    <div class="detail-head"><button type="button" class="link-btn" data-action="back-orders">← 返回我的订单</button></div>
    <div class="order-hero">
      <div class="order-hero-top"><span class="order-no">${esc(order.order_no)}</span>${badge(order.status, order.shop.type)}</div>
      <h1>${esc(order.shop.name)}</h1>
      <p>${esc(order.building.name)} · ${esc(order.room)} · ${formatTime(order.created_at)}</p>
      ${pickupCode}
      ${cancelled}
    </div>
    <div class="card">
      <h3>配送进度</h3>
      ${order.status === 'CANCELLED' ? '<p class="muted small">订单已取消，配送流程终止。</p>' : stepsHtml(order)}
    </div>
    <div class="card">
      <h3>餐品明细</h3>
      <div class="items-table">${itemRows}</div>
      <div class="fee-line"><span>小计</span><span>¥${yuan(order.subtotal_cents)}</span></div>
      <div class="fee-line"><span>配送费</span><span>¥${yuan(order.delivery_fee_cents)}</span></div>
      <div class="fee-line total"><span>合计</span><span>¥${yuan(order.total_cents)}</span></div>
      ${actions.length ? `<div class="order-actions">${actions.join('')}</div>` : ''}
    </div>
    <div class="card">
      <h3>送达信息</h3>
      <div class="fee-line"><span>送达地址</span><span>${esc(order.building.name)} · ${esc(order.room)}</span></div>
      <div class="fee-line"><span>联系电话</span><span>${esc(order.contact_phone)}</span></div>
      <div class="fee-line"><span>备注</span><span>${esc(order.note || '无')}</span></div>
    </div>
    <div class="card">
      <h3>订单轨迹</h3>
      ${timelineHtml(order)}
    </div>
  </div></main>`;
}

/* ------------------------------------------------------------------ */
/* Shop                                                               */
/* ------------------------------------------------------------------ */
async function renderShop() {
  const user = state.user;
  if (!user.shop_id) throw new Error('当前账号未绑定店铺');
  const [shopData, orderData] = await Promise.all([
    api(`/api/shops/${user.shop_id}`),
    api('/api/orders?page_size=50'),
  ]);
  const shop = shopData.shop;
  const orders = orderData.items;
  const count = (status) => orders.filter((order) => order.status === status).length;
  const isMerchant = user.role === 'MERCHANT';
  const isCanteen = user.role === 'CANTEEN';

  const cards = orders.map((order) => {
    let action = '';
    if (order.status === 'PAID') {
      action = `<button type="button" class="btn btn-primary btn-small" data-action="shop-accept" data-id="${order.id}">接单</button>`;
    } else if (order.status === 'ACCEPTED') {
      action = isMerchant
        ? `<button type="button" class="btn btn-orange btn-small" data-action="shop-arrive-gate" data-id="${order.id}">骑手已到校门</button>`
        : `<button type="button" class="btn btn-primary btn-small" data-action="shop-ready" data-id="${order.id}">出餐完成</button>`;
    } else if (order.status === 'READY_FOR_PICKUP') {
      action = `<span class="small muted">${isMerchant ? '等待校内配送员到校门取货' : '等待校内配送员取餐'}</span>`;
    } else if (order.status === 'PICKED_UP') {
      action = '<span class="small muted">校内配送员已取走</span>';
    } else if (order.status === 'AT_BUILDING' || order.status === 'OUT_FOR_DELIVERY') {
      action = '<span class="small muted">已送达宿舍楼，楼内配送中</span>';
    } else if (order.status === 'COMPLETED') {
      action = '<span class="tag green">已完成</span>';
    } else if (order.status === 'CANCELLED') {
      action = '<span class="tag">已取消</span>';
    }

    const items = order.items.map((item) => `<div class="item-line"><span>${esc(item.dish_name)}</span><span class="qty">× ${item.qty}</span><span class="amount">¥${yuan(item.subtotal_cents)}</span></div>`).join('');
    return `<div class="task-card">
      <div class="task-head">
        <div><span class="order-no">${esc(order.order_no)}</span><h3>${esc(order.building.name)} · ${esc(order.room)}</h3></div>
        ${badge(order.status, order.shop.type)}
      </div>
      <div class="task-grid">
        <div class="task-field"><span>联系电话</span><b>${esc(order.contact_phone)}</b></div>
        <div class="task-field"><span>下单时间</span><b>${formatTime(order.created_at)}</b></div>
        <div class="task-field"><span>订单金额</span><b>¥${yuan(order.total_cents)}</b></div>
        <div class="task-field"><span>备注</span><b>${esc(order.note || '无')}</b></div>
      </div>
      <div class="task-note"><div class="items-table">${items}</div></div>
      <div class="task-actions">${action}</div>
    </div>`;
  }).join('');

  const root = $('#main-root');
  root.innerHTML = `${topbar()}<main class="page"><div class="content">
    <div class="page-head">
      <div>
        <p class="eyebrow">${isMerchant ? 'MERCHANT WORKBENCH' : 'CANTEEN WORKBENCH'}</p>
        <h1>${esc(shop.name)}</h1>
        <p class="sub">${isMerchant ? '接单后通知骑手送餐，到校门后点「骑手已到校门」。' : '接单、备餐、出餐，出餐后等待校内配送员取餐。'} · ${esc(shop.location)}</p>
      </div>
      <button type="button" class="btn btn-ghost btn-small" data-action="refresh">刷新</button>
    </div>
    <div class="stat-grid">
      <div class="stat-card orange"><span>待接单</span><b>${count('PAID')}</b><small>学生已支付</small></div>
      <div class="stat-card"><span>备餐中</span><b>${count('ACCEPTED')}</b><small>已接单待处理</small></div>
      <div class="stat-card"><span>待取餐${isMerchant ? ' / 已到校门' : ''}</span><b>${count('READY_FOR_PICKUP')}</b><small>等待校内配送员</small></div>
      <div class="stat-card green"><span>已完成</span><b>${count('COMPLETED')}</b><small>全部订单 ${orders.length}</small></div>
    </div>
    ${cards ? `<div class="task-list">${cards}</div>` : `<div class="card">${emptyHtml(isCanteen ? '餐' : '外', '暂时没有订单', '学生下单并支付后，订单会出现在这里。')}</div>`}
  </div></main>`;
}

/* ------------------------------------------------------------------ */
/* Runner / dorm common                                               */
/* ------------------------------------------------------------------ */
function taskTabs(active, action, tabs) {
  return `<div class="seg">${tabs.map(([key, label]) => `<button type="button" class="seg-btn ${active === key ? 'active' : ''}" data-action="${action}" data-tab="${key}">${label}</button>`).join('')}</div>`;
}

/* ------------------------------------------------------------------ */
/* Runner                                                             */
/* ------------------------------------------------------------------ */
async function renderRunner() {
  const tab = state.runnerTab;
  const data = await api(`/api/runner/tasks?scope=${tab}`);
  const tasks = data.items;

  const cards = tasks.map((task) => {
    let action = '';
    if (tab === 'open') {
      action = `<button type="button" class="btn btn-primary btn-small" data-action="runner-claim" data-id="${task.order_id}">接取任务</button>`;
    } else if (tab === 'mine') {
      action = `<button type="button" class="btn btn-primary btn-small" data-action="runner-deliver" data-id="${task.order_id}">已送达宿舍楼</button>`;
    } else {
      action = '<span class="tag green">已完成</span>';
    }
    const contact = tab === 'open'
      ? `<div class="task-field"><span>宿舍房间</span><b>接取后可见</b></div>`
      : `<div class="task-field"><span>宿舍房间</span><b>${esc(task.room || '—')}</b></div>
         <div class="task-field"><span>学生 / 电话</span><b>${esc(task.student_name || '—')} · ${esc(task.contact_phone || '—')}</b></div>`;
    return `<div class="task-card">
      <div class="task-head">
        <div><span class="order-no">${esc(task.order_no)}</span><h3>${esc(task.shop.name)}</h3></div>
        ${badge(task.order_status, task.shop.type)}
      </div>
      <div class="task-grid">
        <div class="task-field"><span>取餐点</span><b>${esc(task.shop.location)}</b></div>
        <div class="task-field"><span>送达宿舍楼</span><b>${esc(task.building.name)}</b></div>
        <div class="task-field"><span>餐品数量</span><b>${task.items_count} 件</b></div>
        <div class="task-field"><span>订单金额</span><b>¥${yuan(task.total_cents)}</b></div>
        ${contact}
      </div>
      <div class="task-actions">${action}</div>
    </div>`;
  }).join('');

  const root = $('#main-root');
  root.innerHTML = `${topbar()}<main class="page"><div class="content">
    <div class="page-head">
      <div>
        <p class="eyebrow">CAMPUS RUNNER</p>
        <h1>校内配送</h1>
        <p class="sub">接取已出餐 / 已到校门的任务，送到宿舍楼下后转交楼内送餐员。</p>
      </div>
      <button type="button" class="btn btn-ghost btn-small" data-action="refresh">刷新</button>
    </div>
    ${taskTabs(tab, 'runner-tab', [['open', '可接任务'], ['mine', '我的配送'], ['done', '已完成']])}
    ${cards ? `<div class="task-list">${cards}</div>` : `<div class="card">${emptyHtml('路', tab === 'open' ? '暂时没有可接任务' : tab === 'mine' ? '没有进行中的配送' : '还没有完成的配送', tab === 'open' ? '等食堂出餐或商家骑手到校门后，任务会出现在这里。' : '切换上方标签查看其他任务。')}</div>`}
  </div></main>`;
}

/* ------------------------------------------------------------------ */
/* Dorm deliverer                                                     */
/* ------------------------------------------------------------------ */
async function renderDorm() {
  const tab = state.dormTab;
  const data = await api(`/api/dorm/tasks?scope=${tab}`);
  const tasks = data.items;

  const cards = tasks.map((task) => {
    let action = '';
    if (tab === 'open') {
      action = `<button type="button" class="btn btn-primary btn-small" data-action="dorm-claim" data-id="${task.order_id}">接取楼内任务</button>`;
    } else if (tab === 'mine') {
      action = `<button type="button" class="btn btn-primary btn-small" data-action="dorm-complete-open" data-id="${task.order_id}">输入取餐码并送达</button>`;
    } else {
      action = '<span class="tag green">已完成</span>';
    }
    const contact = tab === 'open'
      ? '<div class="task-field"><span>宿舍 / 学生</span><b>接取后可见</b></div>'
      : `<div class="task-field"><span>宿舍房间</span><b>${esc(task.room || '—')}</b></div>
         <div class="task-field"><span>学生 / 电话</span><b>${esc(task.student_name || '—')} · ${esc(task.contact_phone || '—')}</b></div>`;
    return `<div class="task-card">
      <div class="task-head">
        <div><span class="order-no">${esc(task.order_no)}</span><h3>${esc(task.shop.name)}</h3></div>
        ${badge(task.order_status, task.shop.type)}
      </div>
      <div class="task-grid">
        <div class="task-field"><span>送达宿舍楼</span><b>${esc(task.building.name)}</b></div>
        <div class="task-field"><span>餐品数量</span><b>${task.items_count} 件</b></div>
        <div class="task-field"><span>订单金额</span><b>¥${yuan(task.total_cents)}</b></div>
        ${contact}
      </div>
      <div class="task-actions">${action}</div>
    </div>`;
  }).join('');

  const root = $('#main-root');
  root.innerHTML = `${topbar()}<main class="page"><div class="content">
    <div class="page-head">
      <div>
        <p class="eyebrow">DORM DELIVERER</p>
        <h1>宿舍楼送餐</h1>
        <p class="sub">校内配送员把餐送到宿舍楼下后，接取本楼任务并送到宿舍门口。</p>
      </div>
      <button type="button" class="btn btn-ghost btn-small" data-action="refresh">刷新</button>
    </div>
    ${taskTabs(tab, 'dorm-tab', [['open', '可接任务'], ['mine', '我的配送'], ['done', '已完成']])}
    ${cards ? `<div class="task-list">${cards}</div>` : `<div class="card">${emptyHtml('楼', tab === 'open' ? '暂时没有本楼任务' : tab === 'mine' ? '没有进行中的配送' : '还没有完成的配送', tab === 'open' ? '餐送到宿舍楼下后，任务会出现在这里。' : '切换上方标签查看其他任务。')}</div>`}
  </div></main>`;
}

function openCodeModal(orderId) {
  state.activeOrderId = orderId;
  openModal(`<div class="modal-sheet">
    <div class="modal-head">
      <div><p class="eyebrow">DELIVER TO DOOR</p><h2>确认送达</h2><p>请向学生索取取餐码，输入后完成配送。</p></div>
      <button type="button" class="icon-btn" data-action="close-modal" aria-label="关闭">×</button>
    </div>
    <label class="field" for="pickup-code-input">取餐码（4 位）
      <input id="pickup-code-input" inputmode="numeric" maxlength="4" autocomplete="off" placeholder="例如 5605">
    </label>
    <div class="modal-actions">
      <button type="button" class="btn btn-ghost" data-action="close-modal">取消</button>
      <button type="button" class="btn btn-primary" data-action="dorm-complete-submit">确认送达</button>
    </div>
  </div>`);
  setTimeout(() => $('#pickup-code-input')?.focus(), 60);
}

/* ------------------------------------------------------------------ */
/* Admin                                                              */
/* ------------------------------------------------------------------ */
async function renderAdmin() {
  const [stats, orderData] = await Promise.all([
    api('/api/admin/stats'),
    api('/api/orders?page_size=10'),
  ]);
  const orders = orderData.items;

  const bars = ADMIN_STATUS_ORDER.map((status) => {
    const value = stats.status_counts[status] || 0;
    const percent = stats.total_orders ? Math.round((value / stats.total_orders) * 1000) / 10 : 0;
    return `<div class="bar-row">
      <span class="bar-label">${esc(ADMIN_STATUS_LABEL[status])}</span>
      <div class="bar-track"><div class="bar-fill ${status === 'CANCELLED' ? 'orange' : ''}" style="width:${percent}%"></div></div>
      <span class="bar-count">${value}</span>
    </div>`;
  }).join('');

  const shopRows = stats.shop_stats.map((shop) => `<div class="shop-stat">
    <b>${esc(shop.name)}</b>
    <span class="num">${shop.orders} 单</span>
    <span class="num">完成 ${shop.completed_orders}</span>
    <span class="money">¥${yuan(shop.revenue_cents)}</span>
  </div>`).join('');

  const recentRows = orders.map((order) => `<tr>
    <td>${esc(order.order_no)}</td>
    <td>${esc(order.shop.name)}</td>
    <td>${esc(order.building.name)} · ${esc(order.room)}</td>
    <td>${badge(order.status, order.shop.type)}</td>
    <td>¥${yuan(order.total_cents)}</td>
    <td>${formatTime(order.created_at)}</td>
  </tr>`).join('');

  const root = $('#main-root');
  root.innerHTML = `${topbar()}<main class="page page--wide"><div class="content">
    <div class="page-head">
      <div>
        <p class="eyebrow">OPERATIONS</p>
        <h1>运营数据总览</h1>
        <p class="sub">订单流转、配送时效与店铺经营数据（演示数据，实时统计）。</p>
      </div>
      <button type="button" class="btn btn-ghost btn-small" data-action="refresh">刷新</button>
    </div>
    <div class="stat-grid">
      <div class="stat-card"><span>总订单</span><b>${stats.total_orders}</b><small>全部状态</small></div>
      <div class="stat-card orange"><span>进行中</span><b>${stats.active_orders}</b><small>未完成且未取消</small></div>
      <div class="stat-card green"><span>已完成</span><b>${stats.completed_orders}</b><small>已送达宿舍门口</small></div>
      <div class="stat-card green"><span>已完成金额</span><b>¥${yuan(stats.revenue_cents)}</b><small>仅统计已完成订单</small></div>
      <div class="stat-card"><span>平均送达</span><b>${formatDuration(stats.avg_delivery_seconds)}</b><small>支付到送达</small></div>
      <div class="stat-card"><span>待取餐任务</span><b>${stats.open_campus_tasks}</b><small>等待校内配送员</small></div>
      <div class="stat-card"><span>待楼内任务</span><b>${stats.open_dorm_tasks}</b><small>等待宿舍送餐员</small></div>
      <div class="stat-card"><span>已取消</span><b>${stats.cancelled_orders}</b><small>用户取消</small></div>
    </div>
    <div class="card">
      <h3>订单状态分布</h3>
      ${stats.total_orders ? `<div class="bar-list">${bars}</div>` : emptyHtml('数', '暂无订单数据', '学生下单后，这里会显示各状态的数量。')}
    </div>
    <div class="card">
      <h3>店铺经营数据</h3>
      ${stats.shop_stats.length ? `<div class="shop-stat" style="color:#98a39a;font-size:11px;border-bottom:1px solid #f0ebe1"><b>店铺</b><span class="num">订单</span><span class="num">完成</span><span class="money">金额</span></div>${shopRows}` : emptyHtml('店', '暂无店铺数据', '')}
    </div>
    <div class="card">
      <h3>最近订单</h3>
      ${orders.length ? `<div class="table-wrap"><table class="table">
        <thead><tr><th>订单号</th><th>店铺</th><th>送达</th><th>状态</th><th>金额</th><th>下单时间</th></tr></thead>
        <tbody>${recentRows}</tbody>
      </table></div>` : emptyHtml('单', '暂无订单', '暂无最近订单数据。')}
    </div>
  </div></main>`;
}

/* ------------------------------------------------------------------ */
/* Actions                                                            */
/* ------------------------------------------------------------------ */
const MUTATING_ACTIONS = [
  'shop-accept',
  'shop-ready',
  'shop-arrive-gate',
  'runner-claim',
  'runner-deliver',
  'dorm-claim',
  'dorm-complete-submit',
  'pay-order',
  'confirm-cancel-order',
  'submit-order',
];

async function handleAction(action, el) {
  if (MUTATING_ACTIONS.includes(action) && el) el.disabled = true;
  try {
    switch (action) {
      case 'demo-login': {
        const phone = el.dataset.phone;
        const phoneInput = $('#login-phone');
        const passwordInput = $('#login-password');
        if (phoneInput) phoneInput.value = phone;
        if (passwordInput) passwordInput.value = '123456';
        await doLogin(phone, '123456');
        break;
      }
      case 'logout':
        await doLogout();
        break;
      case 'brand-home':
        if (state.user?.role === 'STUDENT') {
          state.studentView = 'shops';
          state.studentTab = 'shops';
          state.shopId = null;
          state.orderId = null;
          state.shopData = null;
          state.cart = { shopId: null, items: {} };
        }
        await render();
        break;
      case 'refresh':
        await render();
        break;
      case 'student-tab':
        state.studentTab = el.dataset.tab;
        state.studentView = el.dataset.tab;
        state.shopId = null;
        state.orderId = null;
        state.order = null;
        state.payKey = null;
        await render();
        break;
      case 'shop-filter':
        state.shopFilter = el.dataset.filter;
        await render();
        break;
      case 'open-shop':
        state.shopId = Number(el.dataset.id);
        state.studentView = 'shop';
        state.studentTab = 'shops';
        state.cart = { shopId: state.shopId, items: {} };
        state.checkoutKey = null;
        await render();
        break;
      case 'back-shops':
        state.studentView = 'shops';
        state.studentTab = 'shops';
        state.shopId = null;
        state.shopData = null;
        await render();
        break;
      case 'cart-plus':
        changeQty(Number(el.dataset.id), 1);
        break;
      case 'cart-minus':
        changeQty(Number(el.dataset.id), -1);
        break;
      case 'checkout':
        await openCheckoutModal();
        break;
      case 'submit-order':
        await submitOrder();
        break;
      case 'close-modal':
        closeModal();
        break;
      case 'open-order':
        state.orderId = Number(el.dataset.id);
        state.studentView = 'order';
        state.studentTab = 'orders';
        state.order = null;
        state.payKey = null;
        await render();
        break;
      case 'back-orders':
        state.studentView = 'orders';
        state.studentTab = 'orders';
        state.orderId = null;
        state.order = null;
        state.payKey = null;
        await render();
        break;
      case 'pay-order':
        await payCurrentOrder();
        break;
      case 'cancel-order':
        openCancelModal();
        break;
      case 'confirm-cancel-order':
        await cancelCurrentOrder();
        break;
      case 'shop-accept':
        await api(`/api/orders/${el.dataset.id}/accept`, { method: 'POST' });
        showToast('已接单', 'success');
        await render();
        break;
      case 'shop-ready':
        await api(`/api/orders/${el.dataset.id}/ready`, { method: 'POST' });
        showToast('已出餐，等待校内配送员取餐', 'success');
        await render();
        break;
      case 'shop-arrive-gate':
        await api(`/api/orders/${el.dataset.id}/arrive-gate`, { method: 'POST' });
        showToast('已通知校内配送员到校门取货', 'success');
        await render();
        break;
      case 'runner-tab':
        state.runnerTab = el.dataset.tab;
        await render();
        break;
      case 'runner-claim':
        await api(`/api/runner/tasks/${el.dataset.id}/claim`, { method: 'POST' });
        showToast('已接取任务', 'success');
        state.runnerTab = 'mine';
        await render();
        break;
      case 'runner-deliver':
        await api(`/api/runner/orders/${el.dataset.id}/deliver-building`, { method: 'POST' });
        showToast('已送达宿舍楼下，转交楼内送餐员', 'success');
        state.runnerTab = 'done';
        await render();
        break;
      case 'dorm-tab':
        state.dormTab = el.dataset.tab;
        await render();
        break;
      case 'dorm-claim':
        await api(`/api/dorm/tasks/${el.dataset.id}/claim`, { method: 'POST' });
        showToast('已接取楼内任务', 'success');
        state.dormTab = 'mine';
        await render();
        break;
      case 'dorm-complete-open':
        openCodeModal(Number(el.dataset.id));
        break;
      case 'dorm-complete-submit':
        await completeDormDelivery();
        break;
      default:
        break;
    }
  } catch (error) {
    showToast(error.message || '操作失败', 'error');
    if (el && el.isConnected) el.disabled = false;
  }
}

async function payCurrentOrder() {
  if (!state.order) return;
  const orderId = state.order.id;
  const key = state.payKey && state.payKey.orderId === orderId ? state.payKey.key : newIdemKey();
  state.payKey = { orderId, key };
  await api(`/api/orders/${orderId}/pay`, { method: 'POST', idem: key });
  showToast('支付成功', 'success');
  state.payKey = null;
  await render();
}

function openCancelModal() {
  if (!state.order) return;
  openModal(`<div class="modal-sheet">
    <div class="modal-head">
      <div><p class="eyebrow">CANCEL ORDER</p><h2>取消订单</h2><p>仅待支付或待接单状态可以取消，取消后库存会自动回补。</p></div>
      <button type="button" class="icon-btn" data-action="close-modal" aria-label="关闭">×</button>
    </div>
    <label class="field" for="cancel-reason">取消原因（选填）
      <input id="cancel-reason" maxlength="100" placeholder="例如：点错了 / 临时有事">
    </label>
    <div class="modal-actions">
      <button type="button" class="btn btn-ghost" data-action="close-modal">不取消了</button>
      <button type="button" class="btn btn-danger-ghost" data-action="confirm-cancel-order">确认取消</button>
    </div>
  </div>`);
}

async function cancelCurrentOrder() {
  if (!state.order) return;
  const reason = ($('#cancel-reason')?.value || '').trim();
  await api(`/api/orders/${state.order.id}/cancel`, { method: 'POST', body: { reason } });
  closeModal();
  showToast('订单已取消', 'success');
  await render();
}

async function completeDormDelivery() {
  const orderId = state.activeOrderId;
  const code = ($('#pickup-code-input')?.value || '').trim();
  if (!orderId) return;
  if (!/^\d{4}$/.test(code)) {
    showToast('请输入 4 位取餐码', 'error');
    return;
  }
  await api(`/api/dorm/orders/${orderId}/complete`, {
    method: 'POST',
    body: { pickup_code: code },
  });
  closeModal();
  showToast('已确认送达', 'success');
  state.dormTab = 'done';
  await render();
}

/* ------------------------------------------------------------------ */
/* Event wiring                                                       */
/* ------------------------------------------------------------------ */
document.addEventListener('click', async (event) => {
  if (event.target.classList && event.target.classList.contains('modal-backdrop')) {
    closeModal();
    return;
  }
  const element = event.target.closest('[data-action]');
  if (!element) return;
  await handleAction(element.dataset.action, element);
});

document.addEventListener('submit', async (event) => {
  if (event.target.id === 'loginForm') {
    event.preventDefault();
    const phone = ($('#login-phone')?.value || '').trim();
    const password = $('#login-password')?.value || '';
    await doLogin(phone, password);
  }
});

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && $('#modal-root')?.innerHTML) closeModal();
});

(async function boot() {
  if (state.token) {
    try {
      state.user = await api('/api/auth/me');
      $('#main-root').classList.remove('hidden');
      await render();
      return;
    } catch (error) {
      clearSession();
    }
  }
  renderLogin();
})();
