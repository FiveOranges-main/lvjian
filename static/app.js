const APP_KEY = 'lvjian.app.v2';

const WELCOME = '你好，我是旅笺。\n说说想去哪、什么时候、几个人、预算多少，我替你排成一页行记；之后想改哪里、问原因，也都直接说一句话。';

const state = {
  guestKey: null,
  user: null,
  sessionId: null,
  sessionTitle: '',
  viewStage: 'home',
  chatStage: 'collecting',
  ready: false,
  draft: null,
  plan: null,
  versions: [],
  currentVersion: 0,
  favorite: false,
  favorites: [],
  sessions: [],
  footprint: null,
  tab: 'timeline',
  budgetOpen: false,
  centerTab: 'profile',
  centerSessionQuery: '',
  authMode: 'login',
  pendingAuthHint: '',
  busy: false,
  points: {},
  geoPoints: [],
  hotels: [],
  config: { amap_js_key: '', use_mock_amap: true },
  map: null,
  mapLoading: null,
  thinkTimer: null,
  thinkEl: null,
  lastFocus: null,
  theme: 'light',
  toastTimer: null,
  searchTimer: null,
};

const PACE_LABEL = { relaxed: '轻松', moderate: '适中', tight: '紧凑' };
const TRANSPORT_LABEL = { walk: '步行', bike: '骑行', transit: '公共交通', car: '驾车' };
const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
const INTEREST_TAGS = ['美食', '自然', '人文', '亲子', '购物', '古迹'];

const STAGE_HINT = {
  collecting: '只说话，不填表',
  confirming: '回一句“就这样排”，或继续改需求',
  planned: '改行程、改需求，或问为什么',
};

const PLACEHOLDER = {
  collecting: '例如：下个月去杭州玩两天，人均 1000，别太累',
  confirming: '回一句“就这样排”，或说“预算改成 1200”',
  planned: '例如：第二天太赶，少去一个景点 / 为什么第二天这么早出发',
};

/* ---------- 基础工具 ---------- */

function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function fmtMoney(n) {
  const value = Number(n || 0);
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
}

function weekdayOf(dateStr) {
  if (!dateStr) return '';
  const d = new Date(dateStr + 'T00:00:00');
  if (Number.isNaN(d.getTime())) return '';
  return WEEKDAYS[d.getDay()];
}

function formatRange(dates) {
  if (!Array.isArray(dates) || !dates[0]) return '';
  const start = String(dates[0]).replace(/-/g, '.');
  const end = dates[1] ? String(dates[1]).replace(/-/g, '.') : '';
  const startWeek = weekdayOf(dates[0]);
  const endWeek = dates[1] ? weekdayOf(dates[1]) : '';
  if (!end || dates[0] === dates[1]) return `${start} ${startWeek}`;
  return `${start} ${startWeek} — ${end} ${endWeek}`;
}

function formatNow() {
  const d = new Date();
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}.${p(d.getMonth() + 1)}.${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function addDays(dateStr, days) {
  const d = new Date(dateStr + 'T00:00:00Z');
  if (Number.isNaN(d.getTime())) return dateStr;
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

function computeCosts(plan) {
  const d = plan.demand || {};
  const rooms = Math.max(1, Math.ceil((Number(d.people) || 1) / 2));
  const dayCosts = (plan.days || []).map(day => day.items.reduce((sum, item) => {
    const cost = Number(item.cost) || 0;
    return sum + (item.category === '住宿' ? cost / rooms : cost);
  }, 0));
  return { rooms, dayCosts, total: dayCosts.reduce((a, b) => a + b, 0) };
}

function showToast(message) {
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = message;
  el.hidden = false;
  if (state.toastTimer) clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => { el.hidden = true; }, 2800);
}

/* ---------- 请求 ---------- */

function apiHeaders(extra) {
  const headers = Object.assign({}, extra || {});
  if (state.guestKey) headers['X-Guest-Key'] = state.guestKey;
  return headers;
}

async function apiRequest(url, options = {}) {
  const opts = Object.assign({ method: 'GET', credentials: 'same-origin' }, options);
  const headers = apiHeaders(options.headers || {});
  if (opts.body !== undefined && typeof opts.body !== 'string') {
    headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  opts.headers = headers;
  const res = await fetch(url, opts);
  let data = {};
  try {
    data = await res.json();
  } catch (e) {
    data = {};
  }
  if (!res.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : '请求失败';
    const err = new Error(detail);
    err.status = res.status;
    throw err;
  }
  return data;
}

const apiGet = url => apiRequest(url);
const apiPost = (url, body) => apiRequest(url, { method: 'POST', body: body === undefined ? {} : body });
const apiPut = (url, body) => apiRequest(url, { method: 'PUT', body: body || {} });
const apiPatch = (url, body) => apiRequest(url, { method: 'PATCH', body: body || {} });
const apiDelete = (url, body) => apiRequest(url, { method: 'DELETE', body: body === undefined ? undefined : body });

/* ---------- 主题与三段式 ---------- */

function applyTheme(theme) {
  state.theme = theme === 'dark' ? 'dark' : 'light';
  document.body.dataset.theme = state.theme === 'dark' ? 'dark' : '';
  const btn = document.getElementById('btnTheme');
  if (btn) {
    btn.textContent = state.theme === 'dark' ? '纸墨' : '夜航';
    btn.setAttribute('aria-pressed', state.theme === 'dark' ? 'true' : 'false');
  }
  try {
    localStorage.setItem('lvjian.theme', state.theme);
  } catch (e) {
    /* ignore */
  }
}

function toggleTheme() {
  applyTheme(state.theme === 'dark' ? 'light' : 'dark');
}

function setStage(stage) {
  state.viewStage = stage;
  document.body.dataset.stage = stage;
  updateStageUI();
  if (stage === 'home') {
    const input = document.getElementById('userInput');
    if (input) setTimeout(() => { try { input.focus(); } catch (e) { /* ignore */ } }, 60);
  }
}

/* ---------- 对话消息 ---------- */

function addMessage(role, text) {
  const box = document.getElementById('messages');
  const el = document.createElement('article');
  el.className = 'msg ' + role;
  if (role === 'assistant') {
    el.innerHTML = '<span class="msg-role">旅笺</span><div class="msg-body"></div>';
  } else {
    el.innerHTML = '<div class="msg-body"></div>';
  }
  el.querySelector('.msg-body').textContent = text || '';
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return el;
}

function setMessage(el, text) {
  if (!el) return;
  const body = el.querySelector('.msg-body');
  if (body) body.textContent = text || '';
  el.classList.remove('is-loading');
  const box = document.getElementById('messages');
  box.scrollTop = box.scrollHeight;
}

function startThinking(el) {
  stopThinking();
  const body = el.querySelector('.msg-body');
  const labels = ['正在听你说', '翻看地点与路线', '推演时刻与校验'];
  let i = 0;
  el.classList.add('is-loading');
  if (body) body.textContent = labels[0];
  const box = document.getElementById('messages');
  box.scrollTop = box.scrollHeight;
  state.thinkEl = el;
  state.thinkTimer = setInterval(() => {
    i = (i + 1) % labels.length;
    if (body) body.textContent = labels[i];
    box.scrollTop = box.scrollHeight;
  }, 1500);
}

function stopThinking() {
  if (state.thinkTimer) {
    clearInterval(state.thinkTimer);
    state.thinkTimer = null;
  }
  if (state.thinkEl) {
    state.thinkEl.classList.remove('is-loading');
    state.thinkEl = null;
  }
}

function setBusy(busy) {
  state.busy = busy;
  const btn = document.getElementById('btnSend');
  const form = document.getElementById('composer');
  if (btn) btn.disabled = busy;
  if (form) form.setAttribute('aria-busy', busy ? 'true' : 'false');
  if (!busy) {
    const input = document.getElementById('userInput');
    if (input) input.focus();
  }
}

function autoGrow(el) {
  if (!el) return;
  el.style.height = 'auto';
  el.style.height = Math.min(el.scrollHeight, 170) + 'px';
}

function updateHeaderTitle() {
  const el = document.getElementById('chatSessionTitle');
  if (!el) return;
  el.hidden = !state.sessionTitle;
  el.textContent = state.sessionTitle || '';
  updateStageUI();
}

function updateStageUI() {
  const input = document.getElementById('userInput');
  const hint = document.getElementById('stageHint');
  if (input) input.placeholder = PLACEHOLDER[state.chatStage] || PLACEHOLDER.collecting;
  if (hint) hint.textContent = STAGE_HINT[state.chatStage] || STAGE_HINT.collecting;

  const btnVersions = document.getElementById('btnVersions');
  const btnExport = document.getElementById('btnExport');
  const btnFavorite = document.getElementById('btnFavorite');
  const btnShowJournal = document.getElementById('btnShowJournal');
  const btnHomeHistory = document.getElementById('btnHomeHistory');
  const versionTag = document.getElementById('versionTag');

  if (btnVersions) {
    btnVersions.hidden = !(state.versions && state.versions.length > 1);
    btnVersions.textContent = state.versions && state.versions.length
      ? `稿次（${state.versions.length}）`
      : '稿次';
  }
  if (btnExport) btnExport.hidden = !state.plan;
  if (btnFavorite) {
    btnFavorite.hidden = !state.plan;
    const fav = !!(state.plan && (state.favorite || state.favorites.some(f => f.plan_id === state.plan.id)));
    btnFavorite.textContent = fav ? '已收藏' : '收藏';
    btnFavorite.classList.toggle('active', fav);
    btnFavorite.setAttribute('aria-pressed', fav ? 'true' : 'false');
  }
  if (btnShowJournal) btnShowJournal.hidden = !(state.plan && state.viewStage === 'chat');
  if (btnHomeHistory) {
    const has = state.sessions && state.sessions.length > 0;
    btnHomeHistory.hidden = !(has && state.viewStage === 'home');
    btnHomeHistory.textContent = has ? `翻看旧笺（${state.sessions.length}）` : '翻看旧笺';
  }
  const btnHistory = document.getElementById('btnHistory');
  if (btnHistory) btnHistory.hidden = state.viewStage === 'home';
  if (versionTag) {
    versionTag.hidden = !(state.plan && state.currentVersion);
    versionTag.textContent = state.plan && state.currentVersion ? `第 ${state.currentVersion} 稿` : '';
  }
}

async function sendText(raw) {
  if (state.busy) return;
  const text = String(raw || '').trim();
  const input = document.getElementById('userInput');
  if (!text) {
    if (input) input.focus();
    return;
  }
  if (state.viewStage === 'home') setStage('chat');
  addMessage('user', text);
  input.value = '';
  input.style.height = '';
  const loadingEl = addMessage('assistant', '');
  startThinking(loadingEl);
  setBusy(true);
  try {
    const data = await apiPost('/api/chat', { text, session_id: state.sessionId });
    stopThinking();
    setMessage(loadingEl, data.reply || '');
    state.sessionId = data.session_id;
    state.sessionTitle = data.title || state.sessionTitle;
    state.chatStage = data.stage || 'collecting';
    state.ready = !!data.ready;
    state.draft = data.draft || null;
    state.versions = data.versions || [];
    state.currentVersion = data.current_version || 0;
    if (data.favorite !== undefined) state.favorite = !!data.favorite;
    if (data.plan) {
      const isFirstPlan = !state.plan;
      state.plan = data.plan;
      if (isFirstPlan) state.tab = 'timeline';
      await loadPlanExtras(data.plan);
      syncTabButtons();
      renderJournal();
      setStage('journal');
      if (state.user) refreshFavorites();
    } else {
      if (state.viewStage === 'home') setStage('chat');
      updateStageUI();
    }
    updateHeaderTitle();
    persistSession();
    refreshSessionsSilently();
  } catch (err) {
    stopThinking();
    setMessage(loadingEl, '没能连上服务，请稍后再试。' + (err && err.message ? `（${err.message}）` : ''));
  } finally {
    setBusy(false);
  }
}

/* ---------- 行记渲染 ---------- */

function renderBudgetDetail(plan) {
  const costs = computeCosts(plan);
  const rows = [];
  let totalTicket = 0, totalFood = 0, totalHotel = 0, totalOther = 0;
  (plan.days || []).forEach(day => {
    let ticket = 0, food = 0, hotel = 0, other = 0;
    day.items.forEach(item => {
      const cost = Number(item.cost) || 0;
      if (item.category === '住宿') hotel += cost / costs.rooms;
      else if (item.category === '餐饮') food += cost;
      else if (item.category === '景点') ticket += cost;
      else other += cost;
    });
    totalTicket += ticket; totalFood += food; totalHotel += hotel; totalOther += other;
    const total = ticket + food + hotel + other;
    rows.push(`<div class="budget-row"><span>第 ${day.day_index} 天</span><span>¥${fmtMoney(ticket)}</span><span>¥${fmtMoney(food)}</span><span>¥${fmtMoney(hotel)}</span><span>¥${fmtMoney(total)}</span></div>`);
  });
  const grand = totalTicket + totalFood + totalHotel + totalOther;
  return `<div class="budget-detail">
    <div class="budget-row head"><span>日期</span><span>门票</span><span>餐饮</span><span>住宿</span><span>合计</span></div>
    ${rows.join('')}
    <div class="budget-row total"><span>合计</span><span>¥${fmtMoney(totalTicket)}</span><span>¥${fmtMoney(totalFood)}</span><span>¥${fmtMoney(totalHotel)}</span><span>¥${fmtMoney(grand)}</span></div>
    ${totalOther ? `<div class="budget-row"><span>其他</span><span colspan="4">¥${fmtMoney(totalOther)}</span></div>` : ''}
    <p class="budget-note">住宿按 ${costs.rooms} 间折算到人均；不含城际大交通，门票与餐饮为参考估算。</p>
  </div>`;
}

function renderSummary(plan) {
  const d = plan.demand || {};
  const unresolved = plan.unresolved || [];
  const passed = unresolved.length === 0;
  const costs = computeCosts(plan);
  const budget = Number(d.budget) || 0;
  const pct = budget > 0 ? Math.min(100, (costs.total / budget) * 100) : 0;
  const over = budget > 0 && costs.total > budget;
  const range = formatRange(d.dates);
  const meta = [
    `${d.days} 天`,
    `${d.people} 人`,
    `人均预算 ¥${fmtMoney(d.budget)}`,
    `节奏 ${PACE_LABEL[d.pace] || d.pace || '—'}`,
    `交通 ${TRANSPORT_LABEL[d.transport] || d.transport || '—'}`,
  ];
  const interests = Array.isArray(d.interests) && d.interests.length
    ? `<div class="summary-interests"><span>兴趣偏好</span>${d.interests.map(t => `<span>${esc(t)}</span>`).join('')}</div>`
    : '';
  const kickerParts = ['行记'];
  if (state.currentVersion) kickerParts.push(`第 ${state.currentVersion} 稿`);
  if (range) kickerParts.push(range);
  const sealTitle = passed ? '已通过 R0~R5 可行性校验' : '仍有待确认事项';
  return `<section class="summary" aria-label="行程概览">
    <div class="summary-top">
      <div class="summary-main">
        <div class="summary-kicker">${esc(kickerParts.join(' · '))}</div>
        <h3 class="summary-destination">${esc(d.destination || '')}</h3>
        <div class="summary-meta">${meta.map((m, idx) => `${idx ? '<span class="sep" aria-hidden="true">·</span>' : ''}<span>${esc(m)}</span>`).join('')}</div>
        ${interests}
      </div>
      <span class="summary-seal${passed ? '' : ' pending'}" role="img" aria-label="${sealTitle}" title="${sealTitle}">${passed ? '已校' : '待定'}</span>
    </div>
    <div class="budget-line">
      <span>已估算 ¥${fmtMoney(costs.total)} / 预算 ¥${fmtMoney(d.budget)}</span>
      <span class="budget-meter${over ? ' over' : ''}" role="img" aria-label="预算使用 ${Math.round(pct)}%"><i style="width:${pct.toFixed(1)}%"></i></span>
      <button type="button" class="text-btn" data-action="toggle-budget" aria-expanded="${state.budgetOpen ? 'true' : 'false'}">${state.budgetOpen ? '收起明细' : '预算明细'}</button>
    </div>
    ${state.budgetOpen ? renderBudgetDetail(plan) : ''}
    ${unresolved.length ? `<div class="unresolved" role="note"><b>待你确认</b><ul>${unresolved.map(u => `<li>${esc(u)}</li>`).join('')}</ul></div>` : ''}
  </section>`;
}

function renderTimeline(plan) {
  if (!plan.days || !plan.days.length) {
    return '<p class="map-note">模型未能生成有效选点，可以换个说法再排一次。</p>';
  }
  const costs = computeCosts(plan);
  let html = '';
  plan.days.forEach((day, dayIdx) => {
    html += `<section class="day-section" aria-label="第 ${day.day_index} 天行程">
      <div class="day-head">
        <span class="day-num">${String(day.day_index).padStart(2, '0')}</span>
        <div class="day-info"><span>${esc(day.date)}</span><span class="day-week">${weekdayOf(day.date)}</span></div>
        <span class="day-cost">人均约 <b>¥${fmtMoney(costs.dayCosts[dayIdx])}</b> · ${day.items.length} 项</span>
      </div>
      <div class="timeline">`;
    day.items.forEach(item => {
      const noEnd = !item.end_time || item.end_time === item.start_time;
      const costText = item.category === '住宿'
        ? `¥${fmtMoney(item.cost)}/间`
        : `人均 ¥${fmtMoney(item.cost)}`;
      html += `<div class="tl-item${item.is_conflict ? ' is-conflict' : ''}">
        <div class="tl-time"><b>${esc(item.start_time)}</b><span>${noEnd ? '入住' : esc(item.end_time)}</span></div>
        <div class="tl-rail" aria-hidden="true"><span class="tl-dot"></span></div>
        <div class="tl-body">
          <div class="tl-name-row">
            <span class="tl-name">${esc(item.name)}</span>
            <span class="tl-cat ${esc(item.category)}">${esc(item.category)}</span>
            ${item.is_conflict ? '<span class="tl-conflict">! 时刻冲突</span>' : ''}
          </div>
          <div class="tl-meta">
            ${item.travel_in_minutes ? `<span>通勤 ${Number(item.travel_in_minutes)} 分钟</span><span class="sep" aria-hidden="true">·</span>` : ''}
            <span>${esc(costText)}</span>
          </div>
        </div>
      </div>`;
    });
    html += '</div></section>';
  });
  return html;
}

function buildMarkerUrl(pt) {
  const coord = pt && pt.coord ? pt.coord : [];
  return `https://uri.amap.com/marker?position=${coord[0]},${coord[1]}&name=${encodeURIComponent(pt.name || '地点')}&src=lvjian`;
}

function buildNavUrl(from, to, transport) {
  const fc = from && from.coord ? from.coord : [];
  const tc = to && to.coord ? to.coord : [];
  const mode = { walk: 'walk', bike: 'ride', transit: 'bus', car: 'drive' }[transport] || 'bus';
  const fromStr = `${fc[0]},${fc[1]},${encodeURIComponent(from.name || '起点')}`;
  const toStr = `${tc[0]},${tc[1]},${encodeURIComponent(to.name || '终点')}`;
  return `https://uri.amap.com/navigation?from=${fromStr}&to=${toStr}&mode=${mode}&policy=1&src=lvjian`;
}

function renderRoute(plan) {
  const hasKey = !!(state.config && state.config.amap_js_key);
  const d = plan.demand || {};
  let html = '<h3 class="section-title">路线</h3>';
  if (hasKey) {
    html += '<div id="amapContainer" class="amap-box"></div><p id="mapNote" class="map-note">正在加载地图…</p>';
  } else {
    html += '<p class="map-note">未配置浏览器端地图 Key，以下为按选点顺序的路线示意。</p>';
  }
  if (!plan.days || !plan.days.length) {
    return html + '<p class="map-note tight">暂无路线。</p>';
  }
  plan.days.forEach(day => {
    const pts = day.items.map(i => state.points[i.poi_id]).filter(Boolean);
    const nav = pts.length >= 2 ? buildNavUrl(pts[0], pts[pts.length - 1], d.transport) : '';
    html += `<section class="route-day">
      <div class="route-day-head">
        <h4>第 ${day.day_index} 天 · ${esc(day.date)} ${weekdayOf(day.date)}</h4>
        ${nav ? `<a href="${esc(nav)}" target="_blank" rel="noopener noreferrer">高德导航今日路线</a>` : ''}
      </div>`;
    day.items.forEach((item, idx) => {
      const pt = state.points[item.poi_id];
      const nextTravel = idx < day.items.length - 1 ? Number(day.items[idx + 1].travel_in_minutes) || 0 : null;
      const noEnd = !item.end_time || item.end_time === item.start_time;
      const timeText = noEnd
        ? `${esc(item.start_time)} 入住`
        : `${esc(item.start_time)}–${esc(item.end_time)}`;
      html += `<div class="route-step">
        <span class="route-idx">${String(idx + 1).padStart(2, '0')}</span>
        <div class="route-main">
          <div class="route-name">${esc(item.name)}<small>${esc(item.category)} · ${timeText}</small></div>
          ${nextTravel !== null ? `<div class="route-travel">通勤 ${nextTravel} 分钟 → 下一站</div>` : ''}
        </div>
        ${pt ? `<a class="route-link" href="${esc(buildMarkerUrl(pt))}" target="_blank" rel="noopener noreferrer">地图</a>` : ''}
      </div>`;
    });
    html += '</section>';
  });
  return html;
}

function renderBooking(plan) {
  const bookings = plan.booking_list || [];
  let html = '<h3 class="section-title">预订清单</h3>';
  if (bookings.length) {
    html += '<div class="ledger"><div class="ledger-head booking-cols"><span>类型</span><span>名称</span><span>日期</span><span>参考价</span><span>链接</span></div>';
    for (const b of bookings) {
      html += `<div class="ledger-row booking-cols">
        <span class="c-type">${esc(b.type)}</span>
        <span class="c-name">${esc(b.name)}</span>
        <span class="c-date">${esc(b.date)}</span>
        <span class="c-price">¥${fmtMoney(b.price)}</span>
        <a class="c-link" href="${esc(b.link)}" target="_blank" rel="noopener noreferrer">查看</a>
      </div>`;
    }
    html += '</div>';
  } else {
    html += '<p class="map-note">暂无可预订项目。</p>';
  }
  html += '<p class="map-note tight">仅生成清单与跳转链接，不直接完成下单。</p>';
  html += '<h3 class="section-title spaced">住宿推荐</h3>';
  if (state.hotels && state.hotels.length) {
    html += '<div class="ledger"><div class="ledger-head hotel-cols"><span>名称</span><span>参考价</span><span>评分</span><span>数据说明</span></div>';
    for (const h of state.hotels) {
      html += `<div class="ledger-row hotel-cols">
        <span class="c-name">${esc(h.name)}</span>
        <span class="c-price">¥${fmtMoney(h.price)}/间</span>
        <span class="c-rating">${h.rating ? Number(h.rating).toFixed(1) : '—'}</span>
        <span class="c-note">${h.estimated ? '缺失值补齐，仅供参考' : '接口数据'}</span>
      </div>`;
    }
    html += '</div>';
  } else {
    html += '<p class="map-note">暂无住宿候选。</p>';
  }
  return html;
}

function renderJournal() {
  const box = document.getElementById('journalContent');
  if (!box) return;
  updateStageUI();
  if (!state.plan) {
    box.innerHTML = '';
    return;
  }
  let html = renderSummary(state.plan);
  if (state.tab === 'timeline') html += renderTimeline(state.plan);
  else if (state.tab === 'map') html += renderRoute(state.plan);
  else html += renderBooking(state.plan);
  box.innerHTML = html;
  if (state.tab === 'map' && state.config.amap_js_key) loadMap();
}

function syncTabButtons() {
  document.querySelectorAll('.tab').forEach(b => {
    const active = b.dataset.tab === state.tab;
    b.classList.toggle('active', active);
    b.setAttribute('aria-selected', active ? 'true' : 'false');
    b.setAttribute('tabindex', active ? '0' : '-1');
  });
  const panel = document.getElementById('journalContent');
  if (panel) panel.setAttribute('aria-labelledby', 'tab-' + state.tab);
}

function switchTab(tab) {
  state.tab = tab;
  syncTabButtons();
  const panel = document.getElementById('journalContent');
  if (panel) panel.scrollTop = 0;
  renderJournal();
}

/* ---------- 地图 ---------- */

function ensureAMap(key) {
  if (window.AMap) return Promise.resolve();
  if (state.mapLoading) return state.mapLoading;
  state.mapLoading = new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(key)}`;
    script.onload = resolve;
    script.onerror = () => {
      state.mapLoading = null;
      reject(new Error('高德地图脚本加载失败'));
    };
    document.head.appendChild(script);
  });
  return state.mapLoading;
}

async function loadMap() {
  const container = document.getElementById('amapContainer');
  const note = document.getElementById('mapNote');
  if (!container) return;
  try {
    await ensureAMap(state.config.amap_js_key);
    const points = state.geoPoints || [];
    if (!points.length) {
      container.remove();
      if (note) note.textContent = '暂无坐标数据，以下文字路线仍可查看与导航。';
      return;
    }
    state.map = new AMap.Map(container, { zoom: 12 });
    state.map.clearMap();
    const palette = ['#4a5e7a', '#3f6659', '#a8673a', '#b13a2a', '#6f685c'];
    const byDay = {};
    points.forEach(p => {
      (byDay[p.day_index] = byDay[p.day_index] || []).push(p.coord);
      state.map.add(new AMap.Marker({
        position: p.coord,
        title: p.name,
        label: { content: `${p.name}（第${p.day_index}天）`, direction: 'top' },
      }));
    });
    Object.keys(byDay).forEach((day, i) => {
      state.map.add(new AMap.Polyline({
        path: byDay[day],
        strokeColor: palette[i % palette.length],
        strokeWeight: 3,
        strokeOpacity: 0.85,
        strokeStyle: 'dashed',
      }));
    });
    state.map.setFitView();
    if (note) note.textContent = '按天着色：不同颜色对应不同日期的路线；下方为文字路线，可直接打开高德地图或导航。';
  } catch (e) {
    container.remove();
    if (note) note.textContent = `地图加载失败：${e.message}。下方文字路线仍可正常查看与导航。`;
  }
}

/* ---------- 导出：离线网页 / 打印 / 日历 / 文字 ---------- */

const EXPORT_CSS = `
:root{--paper:#f6f1e7;--sheet:#fcf9f2;--ink:#1e1b16;--soft:#3d372e;--muted:#6f685c;--rule:#dcd3c2;--strong:#b9ad97;--red:#b13a2a;--pine:#3f6659;--ochre:#a8673a;--indigo:#4a5e7a;--serif:"Noto Serif SC","Source Han Serif SC","Songti SC","STZhongsong","SimSun",serif;--sans:"Inter","Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif}
*{box-sizing:border-box;margin:0;padding:0}
html{-webkit-text-size-adjust:100%}
body{font-family:var(--sans);font-size:15px;line-height:1.75;color:var(--ink);background:var(--paper);padding:0 0 32px}
.page{max-width:720px;margin:0 auto;padding:0 18px}
.top{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:18px 0 12px;border-bottom:1px solid var(--rule)}
.brand{display:flex;align-items:center;gap:10px}
.seal{width:34px;height:34px;border:1.5px solid var(--red);color:var(--red);display:grid;place-items:center;font-family:var(--serif);font-weight:700;font-size:19px;border-radius:2px}
.brand strong{display:block;font-family:var(--serif);font-size:20px;letter-spacing:3px;line-height:1.2}
.brand small{display:block;font-size:11px;color:var(--muted);letter-spacing:.5px}
.meta{font-size:11.5px;color:var(--muted);text-align:right;line-height:1.7}
.summary{padding:22px 0 16px;border-bottom:1px solid var(--strong)}
.kicker{font-size:12px;letter-spacing:1.5px;color:var(--muted)}
.dest{font-family:var(--serif);font-size:36px;font-weight:700;letter-spacing:3px;line-height:1.2;margin:4px 0 8px;word-break:break-word}
.meta-row{display:flex;flex-wrap:wrap;gap:4px 8px;font-size:13px;color:var(--soft)}
.meta-row .sep{color:var(--strong)}
.interests{font-size:12.5px;color:var(--muted);margin-top:6px}
.budget{margin-top:10px;font-size:12.5px;color:var(--muted);line-height:1.8}
.seal-inline{display:inline-block;border:1px solid var(--red);color:var(--red);font-family:var(--serif);font-size:12px;padding:1px 6px;margin-left:8px;vertical-align:1px;letter-spacing:1px;border-radius:2px}
.unresolved{margin-top:12px;padding:10px 12px;border-left:2px solid var(--red);background:rgba(177,58,42,.06);color:#7c2b20;font-size:13px}
.unresolved strong{font-family:var(--serif);letter-spacing:1px}
.unresolved ul{list-style:none;margin-top:3px}
.unresolved li+li{margin-top:3px}
.day{margin-top:28px}
.day-head{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 10px;border-bottom:1px solid var(--strong);padding-bottom:8px}
.day-no{font-family:var(--serif);font-size:24px;font-weight:700;line-height:1;font-variant-numeric:tabular-nums}
.day-date{font-size:13px;color:var(--soft)}
.day-cost{margin-left:auto;font-size:12.5px;color:var(--muted);white-space:nowrap}
.day-nav-row{padding:8px 0 0}
.day-nav{font-size:12.5px;color:var(--red);text-decoration:none;border-bottom:1px solid currentColor}
.item{display:grid;grid-template-columns:52px minmax(0,1fr);gap:10px;padding:12px 0;border-bottom:1px solid var(--rule)}
.item:last-child{border-bottom:none}
.time b{display:block;font-size:14px;font-weight:600;font-variant-numeric:tabular-nums}
.time span{display:block;font-size:12px;color:var(--muted);margin-top:2px}
.name-row{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 9px}
.name{font-family:var(--serif);font-size:17px;font-weight:650;letter-spacing:.5px}
.name a{color:inherit;text-decoration:none;border-bottom:1px solid var(--strong)}
.cat{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--muted)}
.cat::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--soft)}
.cat.景点{color:var(--pine)}.cat.景点::before{background:var(--pine)}
.cat.餐饮{color:var(--ochre)}.cat.餐饮::before{background:var(--ochre)}
.cat.住宿{color:var(--indigo)}.cat.住宿::before{background:var(--indigo)}
.conflict{color:var(--red);font-size:12.5px}
.item-meta{margin-top:4px;font-size:12.5px;color:var(--muted)}
.item-meta .sep{margin:0 6px;color:var(--strong)}
h2.sub{font-family:var(--serif);font-size:18px;letter-spacing:1.5px;margin:30px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--strong)}
.bookings{border-top:1px solid var(--rule)}
.booking{padding:11px 0;border-bottom:1px solid var(--rule)}
.booking .row1{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px}
.btype{font-size:12px;color:var(--muted);border:1px solid var(--rule);padding:0 6px;border-radius:2px}
.bname{font-family:var(--serif);font-size:16px;font-weight:650}
.bprice{margin-left:auto;font-size:13px;color:var(--soft);font-variant-numeric:tabular-nums;white-space:nowrap}
.booking .row2{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px;margin-top:3px;font-size:12.5px;color:var(--muted)}
.booking .row2 a{color:var(--red);text-decoration:none;border-bottom:1px solid currentColor;margin-left:auto}
.hotels{border-top:1px solid var(--rule)}
.hotel{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px;padding:10px 0;border-bottom:1px solid var(--rule);font-size:13px}
.hname{font-family:var(--serif);font-size:15px;font-weight:600}
.hprice{color:var(--soft);font-variant-numeric:tabular-nums}
.hrating{color:var(--soft);font-size:12.5px}
.hnote{color:var(--muted);font-size:12px;margin-left:auto}
.note{font-size:12px;color:var(--muted);margin-top:8px;line-height:1.8}
footer{margin-top:30px;padding-top:12px;border-top:1px solid var(--rule);font-size:11.5px;line-height:1.85;color:var(--muted)}
@media (max-width:360px){.dest{font-size:31px}.page{padding:0 14px}}
@media print{
@page{size:A4;margin:14mm 12mm}
html,body{background:#fff;color:#000}
body{font-size:11pt;padding:0}
.page{max-width:none;padding:0}
a{color:#000!important;text-decoration:none!important}
.top{padding-top:0}
.day,.booking,.hotel,.summary{break-inside:avoid;page-break-inside:avoid}
.seal,.seal-inline{border-color:#000;color:#000}
.unresolved{border-color:#000;background:#fff;color:#000}
.item{border-color:#999}
}`;

function buildExportHtml(plan) {
  const d = plan.demand || {};
  const unresolved = plan.unresolved || [];
  const passed = unresolved.length === 0;
  const costs = computeCosts(plan);
  const range = formatRange(d.dates);
  const generated = formatNow();
  const pointMap = state.points || {};

  const metaItems = [
    `${d.days} 天`,
    `${d.people} 人`,
    `人均预算 ¥${fmtMoney(d.budget)}`,
    `节奏 ${PACE_LABEL[d.pace] || d.pace || '—'}`,
    `交通 ${TRANSPORT_LABEL[d.transport] || d.transport || '—'}`,
  ];
  const metaHtml = metaItems.map((m, idx) => `${idx ? '<span class="sep">·</span>' : ''}<span>${esc(m)}</span>`).join('');
  const interestsHtml = Array.isArray(d.interests) && d.interests.length
    ? `<div class="interests">兴趣偏好：${d.interests.map(t => esc(t)).join(' · ')}</div>`
    : '';
  const unresolvedHtml = unresolved.length
    ? `<div class="unresolved"><strong>待你确认</strong><ul>${unresolved.map(u => `<li>— ${esc(u)}</li>`).join('')}</ul></div>`
    : '';

  let daysHtml = '';
  (plan.days || []).forEach((day, dayIdx) => {
    const pts = day.items.map(i => pointMap[i.poi_id]).filter(Boolean);
    const navUrl = pts.length >= 2 ? buildNavUrl(pts[0], pts[pts.length - 1], d.transport) : '';
    let itemsHtml = '';
    day.items.forEach(item => {
      const pt = pointMap[item.poi_id];
      const noEnd = !item.end_time || item.end_time === item.start_time;
      const costText = item.category === '住宿'
        ? `¥${fmtMoney(item.cost)}/间`
        : `人均 ¥${fmtMoney(item.cost)}`;
      const nameHtml = pt ? `<a href="${esc(buildMarkerUrl(pt))}">${esc(item.name)}</a>` : esc(item.name);
      itemsHtml += `<div class="item">
        <div class="time"><b>${esc(item.start_time)}</b><span>${noEnd ? '入住' : esc(item.end_time)}</span></div>
        <div class="body">
          <div class="name-row"><span class="name">${nameHtml}</span><span class="cat ${esc(item.category)}">${esc(item.category)}</span>${item.is_conflict ? '<span class="conflict">! 时刻冲突</span>' : ''}</div>
          <div class="item-meta">${item.travel_in_minutes ? `通勤 ${Number(item.travel_in_minutes)} 分钟<span class="sep">·</span>` : ''}${esc(costText)}</div>
        </div>
      </div>`;
    });
    daysHtml += `<section class="day">
      <div class="day-head">
        <span class="day-no">${String(day.day_index).padStart(2, '0')}</span>
        <span class="day-date">${esc(day.date)} ${weekdayOf(day.date)}</span>
        <span class="day-cost">人均约 ¥${fmtMoney(costs.dayCosts[dayIdx])} · ${day.items.length} 项</span>
      </div>
      ${navUrl ? `<p class="day-nav-row"><a class="day-nav" href="${esc(navUrl)}" target="_blank" rel="noopener noreferrer">在高德地图中导航当日路线 →</a></p>` : ''}
      <div class="items">${itemsHtml}</div>
    </section>`;
  });

  let bookingsHtml = '';
  if (plan.booking_list && plan.booking_list.length) {
    bookingsHtml = '<h2 class="sub">预订清单</h2><div class="bookings">' + plan.booking_list.map(b => `<div class="booking">
      <div class="row1"><span class="btype">${esc(b.type)}</span><span class="bname">${esc(b.name)}</span><span class="bprice">¥${fmtMoney(b.price)}</span></div>
      <div class="row2"><span>${esc(b.date)}</span><a href="${esc(b.link)}" target="_blank" rel="noopener noreferrer">查看预订链接</a></div>
    </div>`).join('') + '</div><p class="note">仅生成预订清单与跳转链接，不直接完成下单。</p>';
  }

  let hotelsHtml = '';
  if (state.hotels && state.hotels.length) {
    hotelsHtml = '<h2 class="sub">住宿推荐</h2><div class="hotels">' + state.hotels.map(h => `<div class="hotel">
      <span class="hname">${esc(h.name)}</span>
      <span class="hprice">¥${fmtMoney(h.price)}/间</span>
      <span class="hrating">${h.rating ? Number(h.rating).toFixed(1) + ' 分' : '—'}</span>
      <span class="hnote">${h.estimated ? '缺失值补齐，仅供参考' : '接口数据'}</span>
    </div>`).join('') + '</div>';
  }

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
<meta name="theme-color" content="#f6f1e7" />
<title>旅笺 · ${esc(d.destination || '')} ${d.days || ''} 天行记</title>
<style>${EXPORT_CSS}</style>
</head>
<body>
<div class="page">
  <header class="top">
    <div class="brand"><span class="seal">旅</span><div><strong>旅笺</strong><small>行记 · 私人行程手记</small></div></div>
    <div class="meta">${esc(generated)}<br>共 ${d.days || 0} 天 · 第 ${state.currentVersion || 1} 稿</div>
  </header>
  <section class="summary">
    <div class="kicker">${esc(range)}</div>
    <h1 class="dest">${esc(d.destination || '')}</h1>
    <div class="meta-row">${metaHtml}</div>
    ${interestsHtml}
    <div class="budget">已估算 ¥${fmtMoney(costs.total)} / 预算 ¥${fmtMoney(d.budget)}（门票、餐饮、住宿按间折算，不含城际交通）<span class="seal-inline">${passed ? '已校' : '待定'}</span></div>
    ${unresolvedHtml}
  </section>
  ${daysHtml}
  ${bookingsHtml}
  ${hotelsHtml}
  <footer>本行程由「旅笺」生成：地点来自工具检索，通勤与时刻由代码按营业时间和距离推演，并经过 R0~R5 可行性校验。营业时间、价格与坐标为参考估算，出行前请以实际信息为准。${unresolved.length ? ' 仍有待确认事项，请逐项核对。' : ''}</footer>
</div>
</body>
</html>`;
}

function icsEscape(value) {
  return String(value == null ? '' : value)
    .replace(/\\/g, '\\\\')
    .replace(/\n/g, '\\n')
    .replace(/,/g, '\\,')
    .replace(/;/g, '\\;');
}

function buildIcs(plan) {
  const d = plan.demand || {};
  const pad = n => String(n).padStart(2, '0');
  const now = new Date();
  const dtstamp = `${now.getUTCFullYear()}${pad(now.getUTCMonth() + 1)}${pad(now.getUTCDate())}T${pad(now.getUTCHours())}${pad(now.getUTCMinutes())}${pad(now.getUTCSeconds())}Z`;
  const fmtLocal = (dateStr, timeStr) => String(dateStr).replace(/-/g, '') + 'T' + String(timeStr || '09:00').replace(':', '') + '00';
  const lines = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//LvJian//Travel Agent//ZH',
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    `X-WR-CALNAME:${icsEscape('旅笺 · ' + (d.destination || '行程'))}`,
  ];
  (plan.days || []).forEach(day => {
    day.items.forEach((item, idx) => {
      const uid = `lvjian-${plan.id}-${day.day_index}-${idx}@local`;
      lines.push('BEGIN:VEVENT', `UID:${uid}`, `DTSTAMP:${dtstamp}`);
      if (item.category === '住宿') {
        lines.push(
          `DTSTART;VALUE=DATE:${String(day.date).replace(/-/g, '')}`,
          `DTEND;VALUE=DATE:${addDays(day.date, 1).replace(/-/g, '')}`,
          `SUMMARY:${icsEscape('入住：' + item.name)}`,
          `DESCRIPTION:${icsEscape(`参考价 ¥${fmtMoney(item.cost)}/间\n第 ${day.day_index} 天 · 由旅笺生成`)}`,
        );
      } else {
        lines.push(
          `DTSTART:${fmtLocal(day.date, item.start_time)}`,
          `DTEND:${fmtLocal(day.date, item.end_time || item.start_time)}`,
          `SUMMARY:${icsEscape(`${item.name}（${item.category}）`)}`,
        );
        const descParts = [
          `人均参考 ¥${fmtMoney(item.cost)}`,
          item.travel_in_minutes ? `从上一站通勤约 ${Number(item.travel_in_minutes)} 分钟` : '',
          `行程：第 ${day.day_index} 天`,
        ].filter(Boolean).join('\n');
        lines.push(
          `DESCRIPTION:${icsEscape(descParts)}`,
          'BEGIN:VALARM',
          'TRIGGER:-PT30M',
          'ACTION:DISPLAY',
          `DESCRIPTION:${icsEscape(item.name)}`,
          'END:VALARM',
        );
      }
      lines.push(`LOCATION:${icsEscape(item.name)}`, 'END:VEVENT');
    });
  });
  lines.push('END:VCALENDAR');
  return lines.join('\r\n');
}

function buildPlainText(plan) {
  const d = plan.demand || {};
  const lines = [
    `旅笺 · ${d.destination || ''} ${d.days || ''} 天行记`,
    `${formatRange(d.dates)} · ${d.people} 人 · 人均预算 ¥${fmtMoney(d.budget)} · ${PACE_LABEL[d.pace] || d.pace || ''} · ${TRANSPORT_LABEL[d.transport] || d.transport || ''}`,
    '',
  ];
  if (plan.unresolved && plan.unresolved.length) {
    lines.push('待确认：');
    plan.unresolved.forEach(u => lines.push(`  - ${u}`));
    lines.push('');
  }
  (plan.days || []).forEach(day => {
    lines.push(`第 ${day.day_index} 天（${day.date} ${weekdayOf(day.date)}）`);
    day.items.forEach(item => {
      const noEnd = !item.end_time || item.end_time === item.start_time;
      const time = noEnd ? `${item.start_time} 入住` : `${item.start_time}-${item.end_time}`;
      const cost = item.category === '住宿' ? `¥${fmtMoney(item.cost)}/间` : `人均 ¥${fmtMoney(item.cost)}`;
      const travel = item.travel_in_minutes ? ` · 通勤 ${Number(item.travel_in_minutes)} 分钟` : '';
      lines.push(`  ${time} ${item.name}（${item.category}）${cost}${travel}${item.is_conflict ? ' [时刻冲突]' : ''}`);
    });
    lines.push('');
  });
  if (plan.booking_list && plan.booking_list.length) {
    lines.push('预订清单：');
    plan.booking_list.forEach(b => {
      lines.push(`  ${b.type} ${b.name} ${b.date} ¥${fmtMoney(b.price)} ${b.link}`);
    });
    lines.push('');
  }
  lines.push('以上由旅笺生成，营业时间与价格为参考估算，出行前请核实。');
  return lines.join('\n');
}

function downloadBlob(content, filename, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  const ok = document.execCommand('copy');
  ta.remove();
  if (!ok) throw new Error('浏览器不支持自动复制，请手动复制');
}

function printViaFrame(html) {
  const frame = document.getElementById('printFrame');
  let fired = false;
  frame.onload = () => {
    if (fired) return;
    fired = true;
    try {
      frame.contentWindow.focus();
      frame.contentWindow.print();
    } catch (e) {
      /* 由用户改用离线网页打印 */
    }
  };
  frame.srcdoc = html;
}

async function handleExport(kind) {
  const status = document.getElementById('exportStatus');
  const plan = state.plan;
  if (!plan) return;
  const baseName = `旅笺-${(plan.demand && plan.demand.destination) || '行程'}-${String((plan.demand && plan.demand.dates && plan.demand.dates[0]) || '').replace(/-/g, '')}`;
  try {
    if (kind === 'html') {
      downloadBlob(buildExportHtml(plan), `${baseName}.html`, 'text/html;charset=utf-8');
      status.textContent = '已保存离线网页。传到手机后用浏览器打开即可，无需联网。';
    } else if (kind === 'ics') {
      downloadBlob(buildIcs(plan), `${baseName}.ics`, 'text/calendar;charset=utf-8');
      status.textContent = '已保存 .ics 文件，用手机打开即可导入日历。';
    } else if (kind === 'copy') {
      await copyText(buildPlainText(plan));
      status.textContent = '已复制为纯文字，可以直接粘贴到微信或备忘录。';
    } else if (kind === 'print') {
      printViaFrame(buildExportHtml(plan));
      status.textContent = '已打开打印预览；如未弹出，请在手机浏览器菜单里选择“打印 / 存储为 PDF”。';
    }
  } catch (e) {
    status.textContent = `导出失败：${e.message}`;
  }
}

/* ---------- 弹层 ---------- */

function openModal(modal, focusTarget) {
  state.lastFocus = document.activeElement;
  modal.hidden = false;
  const target = focusTarget || modal.querySelector('button, a, input');
  if (target) target.focus();
}

function closeModal(modal) {
  if (!modal || modal.hidden) return;
  modal.hidden = true;
  if (state.lastFocus && typeof state.lastFocus.focus === 'function') state.lastFocus.focus();
}

function openExportModal() {
  if (!state.plan) return;
  document.getElementById('exportStatus').textContent = '';
  openModal(document.getElementById('exportModal'), document.getElementById('btnCloseExport'));
}

function openVersionsModal() {
  const list = document.getElementById('versionsList');
  const status = document.getElementById('versionsStatus');
  status.textContent = '';
  const versions = state.versions || [];
  if (!versions.length) {
    list.innerHTML = '<li class="version-item"><span class="version-main">还没有留存稿次。</span></li>';
  } else {
    list.innerHTML = versions.slice().reverse().map(v => {
      const current = v.index === state.currentVersion;
      const label = `${v.destination || ''} · ${v.days || 0} 天${v.budget ? ` · 人均 ¥${fmtMoney(v.budget)}` : ''}`;
      return `<li class="version-item">
        <span class="version-no">第 ${v.index} 稿</span>
        <span class="version-main">${esc(label)}</span>
        ${current ? '<span class="version-current">当前</span>' : ''}
        <span class="version-time">${esc(v.created_at || '')}</span>
      </li>`;
    }).join('');
  }
  openModal(document.getElementById('versionsModal'), document.getElementById('btnCloseVersions'));
}

/* ---------- 账号 ---------- */

function updateAccountUI() {
  const seal = document.getElementById('accountSeal');
  const label = document.getElementById('accountLabel');
  const btn = document.getElementById('btnAccount');
  if (!seal || !label || !btn) return;
  if (state.user) {
    seal.textContent = state.user.avatar_char || '旅';
    seal.classList.add('signed');
    label.textContent = state.user.nickname || state.user.username;
    btn.setAttribute('aria-label', `个人中心：${label.textContent}`);
  } else {
    seal.textContent = '旅';
    seal.classList.remove('signed');
    label.textContent = '登录 / 注册';
    btn.setAttribute('aria-label', '登录或注册');
  }
}

function syncAuthModal() {
  const isRegister = state.authMode === 'register';
  document.getElementById('authTitle').textContent = isRegister ? '署名 · 注册旅笺' : '署名 · 登录旅笺';
  document.getElementById('authNicknameField').hidden = !isRegister;
  document.getElementById('authTabLogin').classList.toggle('active', !isRegister);
  document.getElementById('authTabRegister').classList.toggle('active', isRegister);
  document.getElementById('authTabLogin').setAttribute('aria-selected', String(!isRegister));
  document.getElementById('authTabRegister').setAttribute('aria-selected', String(isRegister));
  document.getElementById('authPassword').setAttribute('autocomplete', isRegister ? 'new-password' : 'current-password');
  document.getElementById('authSubmit').textContent = isRegister ? '注册并登录' : '登录';
  document.getElementById('authHint').textContent = state.pendingAuthHint || (isRegister
    ? '注册后，当前的游客旧笺会自动并入账号。'
    : '登录后，旧笺、收藏与足迹会跟着账号走。');
}

function openAuthModal(mode = 'login', hint = '') {
  if (state.user) {
    openCenter('profile');
    return;
  }
  state.authMode = mode === 'register' ? 'register' : 'login';
  state.pendingAuthHint = hint || '';
  syncAuthModal();
  document.getElementById('authError').textContent = '';
  const form = document.getElementById('authForm');
  if (form) form.reset();
  openModal(document.getElementById('authModal'), document.getElementById('authUsername'));
}

async function submitAuth(e) {
  e.preventDefault();
  const errEl = document.getElementById('authError');
  errEl.textContent = '';
  const username = document.getElementById('authUsername').value.trim();
  const password = document.getElementById('authPassword').value;
  const nickname = document.getElementById('authNickname').value.trim();
  if (!username || !password) {
    errEl.textContent = '请填写用户名和密码';
    return;
  }
  const btn = document.getElementById('authSubmit');
  btn.disabled = true;
  try {
    const url = state.authMode === 'register' ? '/api/auth/register' : '/api/auth/login';
    const payload = { username, password, session_id: state.sessionId };
    if (state.authMode === 'register' && nickname) payload.nickname = nickname;
    const data = await apiPost(url, payload);
    state.user = data.user;
    closeModal(document.getElementById('authModal'));
    updateAccountUI();
    showToast(data.claimed ? '已登录，游客旧笺已并入账号' : (state.authMode === 'register' ? '注册成功，已登录' : '已登录'));
    await refreshFavorites();
    await refreshSessionsSilently();
    if (state.plan) renderJournal();
    updateStageUI();
  } catch (err) {
    errEl.textContent = err.message || '操作失败';
  } finally {
    btn.disabled = false;
  }
}

async function logoutUser() {
  try {
    await apiPost('/api/auth/logout');
  } catch (e) {
    /* ignore */
  }
  state.user = null;
  state.favorites = [];
  state.footprint = null;
  updateAccountUI();
  closeCenter();
  clearLocalConversation();
  await refreshSessionsSilently();
  updateStageUI();
  showToast('已退出登录');
}

/* ---------- 旧笺（历史会话） ---------- */

async function fetchSessions(query = '') {
  const url = query ? `/api/sessions?q=${encodeURIComponent(query)}` : '/api/sessions';
  const list = await apiGet(url);
  if (!query) {
    state.sessions = list;
    updateStageUI();
  }
  return list;
}

async function refreshSessionsSilently() {
  try {
    await fetchSessions('');
  } catch (e) {
    /* ignore */
  }
}

function sessionGroupLabel(timestamp) {
  if (!timestamp) return '更早';
  const datePart = String(timestamp).slice(0, 10);
  const today = new Date();
  const pad = n => String(n).padStart(2, '0');
  const todayStr = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
  const yest = new Date(today);
  yest.setDate(today.getDate() - 1);
  const yestStr = `${yest.getFullYear()}-${pad(yest.getMonth() + 1)}-${pad(yest.getDate())}`;
  if (datePart === todayStr) return '今天';
  if (datePart === yestStr) return '昨天';
  const d = new Date(datePart + 'T00:00:00');
  if (Number.isNaN(d.getTime())) return '更早';
  const diffDays = Math.floor((new Date(todayStr + 'T00:00:00') - d) / 86400000);
  return diffDays <= 7 ? '本周' : '更早';
}

function sessionItemHtml(s) {
  const metaParts = [];
  if (s.days) metaParts.push(`${s.days} 天`);
  if (s.budget) metaParts.push(`人均 ¥${fmtMoney(s.budget)}`);
  if (s.versions) metaParts.push(`${s.versions} 稿`);
  metaParts.push(String(s.updated_at || s.created_at || '').slice(5, 16));
  return `<article class="session-item" data-session-id="${esc(s.id)}">
    <button type="button" class="session-open" data-session-action="open">
      <span class="session-title-row">
        <span class="session-title">${esc(s.title || '未命名旧笺')}</span>
        ${s.pinned ? '<span class="session-pin">置顶</span>' : ''}
      </span>
      <span class="session-meta">${esc(metaParts.join(' · '))}</span>
      ${s.last_message ? `<span class="session-snippet">${esc(s.last_message)}</span>` : ''}
    </button>
    <div class="session-actions">
      <button type="button" class="session-action" data-session-action="pin">${s.pinned ? '取消置顶' : '置顶'}</button>
      <button type="button" class="session-action" data-session-action="rename">重命名</button>
      <button type="button" class="session-action danger" data-session-action="delete">删除</button>
    </div>
  </article>`;
}

function renderSessionList(container, sessions) {
  if (!container) return;
  if (!sessions || !sessions.length) {
    container.innerHTML = `<div class="session-empty">${state.user
      ? '还没有旧笺。和旅笺聊一句，第一叠旧笺就会落在这里。'
      : '还没有旧笺。先和旅笺说一句想去哪；登录后旧笺会同步到账号。'}</div>`;
    return;
  }
  const groups = {};
  const order = [];
  sessions.forEach(s => {
    const label = sessionGroupLabel(s.updated_at || s.created_at);
    if (!groups[label]) {
      groups[label] = [];
      order.push(label);
    }
    groups[label].push(s);
  });
  container.innerHTML = order.map(label => `<section class="session-group">
    <h4>${esc(label)}</h4>
    ${groups[label].map(sessionItemHtml).join('')}
  </section>`).join('');
}

async function openHistory() {
  openModal(document.getElementById('historyModal'), document.getElementById('historySearch'));
  const search = document.getElementById('historySearch');
  search.value = '';
  const holder = document.getElementById('historyList');
  holder.innerHTML = '<div class="session-empty">正在翻看旧笺…</div>';
  try {
    const list = await fetchSessions('');
    renderSessionList(holder, list);
  } catch (e) {
    holder.innerHTML = `<div class="session-empty">旧笺加载失败：${esc(e.message)}</div>`;
  }
}

function findSession(id) {
  return (state.sessions || []).find(s => s.id === id) || null;
}

async function reloadSessionLists() {
  let list = [];
  try {
    list = await fetchSessions('');
  } catch (e) {
    list = [];
  }
  const historyModal = document.getElementById('historyModal');
  if (historyModal && !historyModal.hidden) {
    const q = document.getElementById('historySearch').value.trim();
    const filtered = q ? list.filter(s => `${s.title} ${s.destination} ${s.last_message}`.toLowerCase().includes(q.toLowerCase())) : list;
    renderSessionList(document.getElementById('historyList'), filtered);
  }
  const center = document.getElementById('centerView');
  if (center && !center.hidden && state.centerTab === 'sessions') {
    loadCenterSessionList();
  }
}

function startRenameSession(item, session) {
  const titleRow = item.querySelector('.session-title-row');
  if (!titleRow || item.querySelector('.session-rename')) return;
  const input = document.createElement('input');
  input.className = 'session-rename';
  input.value = session.title || '';
  input.maxLength = 48;
  input.setAttribute('aria-label', '重命名旧笺');
  titleRow.replaceWith(input);
  input.focus();
  input.select();
  let done = false;
  const finish = async save => {
    if (done) return;
    done = true;
    const nextTitle = input.value.trim();
    if (!save || !nextTitle || nextTitle === session.title) {
      reloadSessionLists();
      return;
    }
    try {
      await apiPatch(`/api/sessions/${encodeURIComponent(session.id)}`, { title: nextTitle });
      if (session.id === state.sessionId) {
        state.sessionTitle = nextTitle;
        updateHeaderTitle();
      }
      showToast('已重命名');
    } catch (e) {
      showToast('重命名失败：' + e.message);
    }
    await reloadSessionLists();
  };
  input.addEventListener('keydown', ev => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      finish(true);
    } else if (ev.key === 'Escape') {
      ev.preventDefault();
      finish(false);
    }
  });
  input.addEventListener('blur', () => finish(true));
}

async function handleSessionAction(action, item) {
  const id = item.dataset.sessionId;
  if (!id) return;
  if (action === 'open') {
    await openSessionById(id);
    return;
  }
  let session = findSession(id);
  if (!session) {
    try {
      const list = await fetchSessions('');
      session = list.find(s => s.id === id) || null;
    } catch (e) {
      session = null;
    }
  }
  if (!session) {
    showToast('没有找到这叠旧笺');
    return;
  }
  if (action === 'rename') {
    startRenameSession(item, session);
    return;
  }
  if (action === 'pin') {
    try {
      await apiPatch(`/api/sessions/${encodeURIComponent(id)}`, { pinned: !session.pinned });
      showToast(session.pinned ? '已取消置顶' : '已置顶');
      await reloadSessionLists();
    } catch (e) {
      showToast('操作失败：' + e.message);
    }
    return;
  }
  if (action === 'delete') {
    if (!window.confirm('删除这叠旧笺及其全部稿次？此操作不可恢复。')) return;
    try {
      await apiDelete(`/api/sessions/${encodeURIComponent(id)}`);
      showToast('已删除旧笺');
      if (id === state.sessionId) {
        clearLocalConversation();
      }
      await refreshFavorites();
      await reloadSessionLists();
    } catch (e) {
      showToast('删除失败：' + e.message);
    }
  }
}

function closeAllOverlays() {
  ['authModal', 'historyModal', 'exportModal', 'versionsModal'].forEach(id => {
    const m = document.getElementById(id);
    if (m && !m.hidden) m.hidden = true;
  });
  const center = document.getElementById('centerView');
  if (center && !center.hidden) center.hidden = true;
}

async function openSessionById(id) {
  try {
    const data = await apiGet(`/api/chat/session/${encodeURIComponent(id)}`);
    closeAllOverlays();
    state.sessionId = data.session_id;
    state.sessionTitle = data.title || '';
    state.chatStage = data.stage || 'collecting';
    state.ready = !!data.ready;
    state.draft = data.draft || null;
    state.versions = data.versions || [];
    state.currentVersion = data.current_version || 0;
    state.favorite = !!data.favorite;
    state.budgetOpen = false;
    state.tab = 'timeline';
    const box = document.getElementById('messages');
    box.innerHTML = '';
    const turns = data.turns || [];
    if (turns.length) {
      turns.forEach(t => addMessage(t.role === 'user' ? 'user' : 'assistant', t.content || ''));
    } else {
      addMessage('assistant', WELCOME);
    }
    if (data.plan) {
      state.plan = data.plan;
      await loadPlanExtras(data.plan);
      syncTabButtons();
      renderJournal();
      setStage('journal');
    } else {
      state.plan = null;
      state.points = {};
      state.geoPoints = [];
      state.hotels = [];
      renderJournal();
      setStage(turns.length ? 'chat' : 'home');
    }
    updateHeaderTitle();
    updateStageUI();
    persistSession();
    if (state.user) refreshFavorites();
  } catch (e) {
    showToast('打开旧笺失败：' + e.message);
  }
}

/* ---------- 收藏、个人中心 ---------- */

async function refreshFavorites() {
  if (!state.user) {
    state.favorites = [];
    state.favorite = false;
    updateStageUI();
    return;
  }
  try {
    state.favorites = await apiGet('/api/me/favorites');
  } catch (e) {
    state.favorites = [];
  }
  if (state.plan) {
    state.favorite = state.favorites.some(f => f.plan_id === state.plan.id);
  }
  updateStageUI();
}

async function toggleFavorite() {
  if (!state.plan) return;
  if (!state.user) {
    openAuthModal('login', '登录后可以把这一稿收进收藏。');
    return;
  }
  const isFav = state.favorites.some(f => f.plan_id === state.plan.id);
  try {
    await apiRequest(`/api/plan/${encodeURIComponent(state.plan.id)}/favorite`, {
      method: isFav ? 'DELETE' : 'POST',
      body: isFav ? undefined : {},
    });
    await refreshFavorites();
    showToast(isFav ? '已取消收藏' : '已收进收藏');
  } catch (e) {
    showToast('收藏操作失败：' + e.message);
  }
}

function closeCenter() {
  const view = document.getElementById('centerView');
  if (view) view.hidden = true;
}

async function openCenter(tab) {
  if (!state.user) {
    openAuthModal('login');
    return;
  }
  state.centerTab = tab || state.centerTab || 'profile';
  const view = document.getElementById('centerView');
  view.hidden = false;
  document.getElementById('centerSeal').textContent = state.user.avatar_char || '旅';
  document.getElementById('centerWelcome').textContent = `${state.user.nickname || state.user.username} 的私人案头${state.user.home_city ? ` · 常住 ${state.user.home_city}` : ''}`;
  syncCenterNav();
  await renderCenter();
  document.getElementById('btnCloseCenter').focus();
}

function syncCenterNav() {
  document.querySelectorAll('.center-nav-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.center === state.centerTab);
  });
}

async function renderCenter() {
  const box = document.getElementById('centerContent');
  if (!box || !state.user) return;
  if (state.centerTab === 'profile') {
    renderCenterProfile(box);
  } else if (state.centerTab === 'sessions') {
    renderCenterSessions(box);
  } else if (state.centerTab === 'favorites') {
    await renderCenterFavorites(box);
  } else if (state.centerTab === 'footprint') {
    await renderCenterFootprint(box);
  } else {
    renderCenterAccount(box);
  }
}

function renderCenterProfile(box) {
  const u = state.user;
  const prefs = u.prefs || {};
  const paceOptions = [['relaxed', '轻松'], ['moderate', '适中'], ['tight', '紧凑']]
    .map(([v, l]) => `<option value="${v}"${prefs.pace === v ? ' selected' : ''}>${l}</option>`).join('');
  const transOptions = [['transit', '公共交通'], ['walk', '步行'], ['bike', '骑行'], ['car', '驾车']]
    .map(([v, l]) => `<option value="${v}"${prefs.transport === v ? ' selected' : ''}>${l}</option>`).join('');
  const selected = new Set(prefs.interests || []);
  box.innerHTML = `<h3>行囊 · 资料与偏好</h3>
    <p class="center-note">这些是旅笺会记住的事。资料与偏好会保存在账号里，之后可随时回来修改。</p>
    <form id="profileForm">
      <div class="profile-grid">
        <label class="field"><span>昵称</span><input id="profNickname" type="text" maxlength="32" value="${esc(u.nickname || '')}" /></label>
        <label class="field"><span>旅笺小印（单字）</span><input id="profAvatar" type="text" maxlength="1" value="${esc(u.avatar_char || '旅')}" /></label>
        <label class="field"><span>常住城市</span><input id="profHome" type="text" maxlength="32" value="${esc(u.home_city || '')}" placeholder="例如：杭州" /></label>
        <label class="field"><span>默认出行人数</span><input id="profPeople" type="number" min="1" max="20" value="${Number(prefs.people) || 1}" /></label>
        <label class="field"><span>默认预算（人均，元）</span><input id="profBudget" type="number" min="1" step="1" value="${prefs.budget ? Number(prefs.budget) : ''}" placeholder="可不填" /></label>
        <label class="field"><span>默认节奏</span><select id="profPace">${paceOptions}</select></label>
        <label class="field"><span>默认交通方式</span><select id="profTransport">${transOptions}</select></label>
        <div class="field full">
          <span>兴趣偏好</span>
          <div class="pref-chips">${INTEREST_TAGS.map(t => `<label class="pref-chip"><input type="checkbox" value="${t}"${selected.has(t) ? ' checked' : ''} /><span>${t}</span></label>`).join('')}</div>
        </div>
      </div>
      <div class="form-actions">
        <button type="submit" class="btn-ink">存进行囊</button>
        <span id="profileStatus" class="form-hint" role="status"></span>
      </div>
    </form>`;
  document.getElementById('profileForm').addEventListener('submit', async e => {
    e.preventDefault();
    const status = document.getElementById('profileStatus');
    status.textContent = '';
    const nickname = document.getElementById('profNickname').value.trim();
    const avatar_char = document.getElementById('profAvatar').value.trim().slice(0, 1);
    const home_city = document.getElementById('profHome').value.trim();
    const peopleVal = Number(document.getElementById('profPeople').value) || 1;
    const budgetRaw = document.getElementById('profBudget').value.trim();
    const interests = Array.from(box.querySelectorAll('.pref-chip input:checked')).map(i => i.value);
    const payload = {
      nickname: nickname || state.user.username,
      avatar_char: avatar_char || '旅',
      home_city,
      prefs: {
        people: Math.max(1, Math.min(20, Math.round(peopleVal))),
        budget: budgetRaw ? Number(budgetRaw) : null,
        pace: document.getElementById('profPace').value,
        transport: document.getElementById('profTransport').value,
        interests,
      },
    };
    try {
      const data = await apiPut('/api/me/profile', payload);
      state.user = data.user;
      updateAccountUI();
      document.getElementById('centerSeal').textContent = state.user.avatar_char || '旅';
      document.getElementById('centerWelcome').textContent = `${state.user.nickname || state.user.username} 的私人案头${state.user.home_city ? ` · 常住 ${state.user.home_city}` : ''}`;
      status.textContent = '已存进你的行囊。';
      showToast('资料与偏好已保存');
    } catch (err) {
      status.textContent = err.message || '保存失败';
    }
  });
}

function renderCenterSessions(box) {
  box.innerHTML = `<div class="center-section-head">
      <h3>旧笺 · 历史会话</h3>
      <button type="button" class="btn-ghost" id="btnCenterNewChat">新起一笺</button>
    </div>
    <p class="center-note">点开任一叠旧笺，会恢复当时的对话与行记；也可以置顶、重命名或删除。</p>
    <div class="center-search"><label class="sr-only" for="centerSessionSearch">搜索旧笺</label><input id="centerSessionSearch" type="search" value="${esc(state.centerSessionQuery || '')}" placeholder="搜城市、标题或对话内容" /></div>
    <div id="centerSessionList" class="session-list"><div class="session-empty">正在翻看旧笺…</div></div>`;
  const search = document.getElementById('centerSessionSearch');
  search.addEventListener('input', () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => {
      state.centerSessionQuery = search.value.trim();
      loadCenterSessionList();
    }, 260);
  });
  document.getElementById('btnCenterNewChat').addEventListener('click', () => {
    closeCenter();
    resetSession();
  });
  loadCenterSessionList();
}

async function loadCenterSessionList() {
  const holder = document.getElementById('centerSessionList');
  if (!holder) return;
  try {
    const q = state.centerSessionQuery || '';
    const list = q ? await apiGet(`/api/sessions?q=${encodeURIComponent(q)}`) : await fetchSessions('');
    renderSessionList(holder, list);
  } catch (e) {
    holder.innerHTML = `<div class="session-empty">旧笺加载失败：${esc(e.message)}</div>`;
  }
}

async function renderCenterFavorites(box) {
  box.innerHTML = `<h3>收藏</h3>
    <p class="center-note">在行记页点“收藏”的稿次会收在这里，方便随时翻出来重排或带走。</p>
    <div id="centerFavorites"><div class="session-empty">正在翻看收藏…</div></div>`;
  const holder = document.getElementById('centerFavorites');
  try {
    const favs = await apiGet('/api/me/favorites');
    state.favorites = favs;
    if (!favs.length) {
      holder.innerHTML = '<div class="session-empty">还没有收藏。生成行程后，可以在行记右上角点“收藏”。</div>';
      return;
    }
    holder.innerHTML = favs.map(f => `<div class="fav-item">
      <span class="fav-title">${esc(f.title || '未命名行程')}</span>
      <span class="fav-meta">${esc([
        f.destination,
        f.days ? `${f.days} 天` : '',
        f.budget ? `人均 ¥${fmtMoney(f.budget)}` : '',
        f.version ? `第 ${f.version} 稿` : '',
        f.favorited_at ? `收藏于 ${String(f.favorited_at).slice(5, 16)}` : '',
      ].filter(Boolean).join(' · '))}</span>
      <span class="fav-actions">
        <button type="button" class="session-action" data-fav-open="${esc(f.session_id)}">打开旧笺</button>
        <button type="button" class="session-action danger" data-fav-remove="${esc(f.plan_id)}">取消收藏</button>
      </span>
    </div>`).join('');
  } catch (e) {
    holder.innerHTML = `<div class="session-empty">收藏加载失败：${esc(e.message)}</div>`;
  }
}

async function renderCenterFootprint(box) {
  box.innerHTML = `<h3>足迹</h3>
    <p class="center-note">每规划过的一座城，都会在这里留下一枚印章。点印章可查看那座城的旧笺。</p>
    <div id="centerFootprint"><div class="session-empty">正在翻看足迹…</div></div>`;
  const holder = document.getElementById('centerFootprint');
  try {
    const data = await apiGet('/api/me/footprint');
    state.footprint = data;
    const stats = data.stats || {};
    const statsHtml = `<div class="footprint-stats">
      <div class="fp-stat"><b>${stats.sessions || 0}</b><span>趟行程</span></div>
      <div class="fp-stat"><b>${stats.cities || 0}</b><span>座城市</span></div>
      <div class="fp-stat"><b>${stats.days || 0}</b><span>累计天数</span></div>
      <div class="fp-stat"><b>${stats.plans || 0}</b><span>份稿次</span></div>
    </div>`;
    if (!data.cities || !data.cities.length) {
      holder.innerHTML = statsHtml + '<div class="session-empty">还没有足迹。排好第一趟行程，城市印章就会盖在这里。</div>';
      return;
    }
    holder.innerHTML = statsHtml + `<div class="stamp-grid">${data.cities.map(c => `<button type="button" class="city-stamp" data-stamp="${esc(c.destination)}" title="查看 ${esc(c.destination)} 的旧笺">
      <span class="city-stamp-mark${String(c.destination).length > 2 ? ' long' : ''}">${esc(c.destination)}</span>
      <small>${c.sessions} 趟 · ${c.days} 天</small>
    </button>`).join('')}</div>`;
  } catch (e) {
    holder.innerHTML = `<div class="session-empty">足迹加载失败：${esc(e.message)}</div>`;
  }
}

function renderCenterAccount(box) {
  const u = state.user;
  box.innerHTML = `<h3>账户</h3>
    <p class="center-note">账号：<strong>${esc(u.username)}</strong>${u.created_at ? ` · 注册于 ${esc(String(u.created_at).slice(0, 16))}` : ''}</p>
    <form id="passwordForm" class="form-stack">
      <label class="field"><span>原密码</span><input id="oldPwd" type="password" autocomplete="current-password" required /></label>
      <label class="field"><span>新密码（至少 6 位）</span><input id="newPwd" type="password" autocomplete="new-password" minlength="6" required /></label>
      <div class="form-actions">
        <button type="submit" class="btn-ghost">修改密码</button>
        <span id="pwdStatus" class="form-hint" role="status"></span>
      </div>
    </form>
    <div class="danger-zone">
      <h4>帐页操作</h4>
      <div class="account-row">
        <div><strong>退出登录</strong><br><span>退出后当前行记仍留在账号里，下次登录还能找到。</span></div>
        <button type="button" class="btn-ghost" id="btnLogout">退出登录</button>
      </div>
      <div class="account-row">
        <div><strong>清空历史</strong><br><span>删除账号下全部旧笺与稿次，不可恢复。</span></div>
        <button type="button" class="btn-ghost danger" id="btnClearSessions">清空</button>
      </div>
      <form id="deleteAccountForm" class="form-stack">
        <label class="field full"><span>注销账号 · 输入登录密码确认（所有数据会被删除）</span><input id="deletePwd" type="password" autocomplete="current-password" required /></label>
        <div class="form-actions">
          <button type="submit" class="btn-ghost danger">注销账号</button>
          <span id="deleteStatus" class="form-hint" role="status"></span>
        </div>
      </form>
    </div>`;
  document.getElementById('passwordForm').addEventListener('submit', async e => {
    e.preventDefault();
    const status = document.getElementById('pwdStatus');
    status.textContent = '';
    try {
      await apiPost('/api/auth/password', {
        old_password: document.getElementById('oldPwd').value,
        new_password: document.getElementById('newPwd').value,
      });
      document.getElementById('passwordForm').reset();
      status.textContent = '密码已修改。';
      showToast('密码已修改');
    } catch (err) {
      status.textContent = err.message || '修改失败';
    }
  });
  document.getElementById('btnLogout').addEventListener('click', logoutUser);
  document.getElementById('btnClearSessions').addEventListener('click', async () => {
    if (!window.confirm('清空全部旧笺与稿次？此操作不可恢复。')) return;
    try {
      await apiDelete('/api/me/sessions');
      showToast('历史会话已清空');
      await refreshFavorites();
      clearLocalConversation();
      await refreshSessionsSilently();
      renderCenterAccount(box);
    } catch (err) {
      showToast('清空失败：' + err.message);
    }
  });
  document.getElementById('deleteAccountForm').addEventListener('submit', async e => {
    e.preventDefault();
    const status = document.getElementById('deleteStatus');
    status.textContent = '';
    if (!window.confirm('确定注销账号并删除全部旧笺、收藏与足迹吗？')) return;
    try {
      await apiPost('/api/me/delete', { password: document.getElementById('deletePwd').value });
      state.user = null;
      state.favorites = [];
      state.footprint = null;
      updateAccountUI();
      closeCenter();
      clearLocalConversation();
      await refreshSessionsSilently();
      updateStageUI();
      showToast('账号已注销');
    } catch (err) {
      status.textContent = err.message || '注销失败';
    }
  });
}

/* ---------- 状态持久化与恢复 ---------- */

function persistSession() {
  try {
    localStorage.setItem(APP_KEY, JSON.stringify({
      guestKey: state.guestKey,
      sessionId: state.sessionId,
    }));
  } catch (e) {
    /* ignore */
  }
}

async function loadConfig() {
  try {
    const res = await fetch('/api/config');
    if (res.ok) state.config = await res.json();
  } catch (e) {
    /* 使用默认配置 */
  }
}

async function loadPlanExtras(plan) {
  state.hotels = [];
  state.geoPoints = [];
  state.points = {};
  if (!plan || !plan.id) return;
  const [geo, hotels] = await Promise.all([
    apiGet(`/api/plan/${plan.id}/geojson`).catch(() => ({ points: [] })),
    apiGet(`/api/plan/${plan.id}/hotels`).catch(() => []),
  ]);
  state.geoPoints = geo.points || [];
  state.points = {};
  state.geoPoints.forEach(p => { state.points[p.id] = p; });
  state.hotels = Array.isArray(hotels) ? hotels : [];
}

function ensureGuestKey() {
  let saved = {};
  try {
    saved = JSON.parse(localStorage.getItem(APP_KEY) || '{}');
  } catch (e) {
    saved = {};
  }
  if (saved.guestKey) {
    state.guestKey = saved.guestKey;
    return saved;
  }
  let key = '';
  if (window.crypto && typeof window.crypto.randomUUID === 'function') {
    key = window.crypto.randomUUID().replace(/-/g, '');
  } else {
    key = Math.random().toString(36).slice(2) + Date.now().toString(36);
  }
  state.guestKey = key.slice(0, 32);
  persistSession();
  return saved;
}

async function restoreSession() {
  let saved = null;
  try {
    saved = JSON.parse(localStorage.getItem(APP_KEY) || 'null');
  } catch (e) {
    saved = null;
  }
  if (!saved || !saved.sessionId) {
    try {
      const old = JSON.parse(localStorage.getItem('lvjian.session.v1') || 'null');
      if (old && old.sessionId) saved = old;
    } catch (e) {
      /* ignore */
    }
  }
  if (!saved || !saved.sessionId) return false;
  try {
    const data = await apiGet(`/api/chat/session/${encodeURIComponent(saved.sessionId)}`);
    state.sessionId = data.session_id;
    state.sessionTitle = data.title || '';
    state.chatStage = data.stage || 'collecting';
    state.ready = !!data.ready;
    state.draft = data.draft || null;
    state.versions = data.versions || [];
    state.currentVersion = data.current_version || 0;
    state.favorite = !!data.favorite;
    const box = document.getElementById('messages');
    box.innerHTML = '';
    const turns = data.turns || [];
    if (turns.length) {
      turns.forEach(t => addMessage(t.role === 'user' ? 'user' : 'assistant', t.content || ''));
    } else {
      addMessage('assistant', WELCOME);
    }
    if (data.plan) {
      state.plan = data.plan;
      await loadPlanExtras(data.plan);
      syncTabButtons();
      renderJournal();
      setStage('journal');
    } else {
      setStage(turns.length ? 'chat' : 'home');
    }
    updateHeaderTitle();
    updateStageUI();
    persistSession();
    return true;
  } catch (e) {
    return false;
  }
}

function clearLocalConversation() {
  state.sessionId = null;
  state.sessionTitle = '';
  state.chatStage = 'collecting';
  state.ready = false;
  state.draft = null;
  state.plan = null;
  state.versions = [];
  state.currentVersion = 0;
  state.favorite = false;
  state.points = {};
  state.geoPoints = [];
  state.hotels = [];
  state.tab = 'timeline';
  state.budgetOpen = false;
  const box = document.getElementById('messages');
  box.innerHTML = '';
  addMessage('assistant', WELCOME);
  syncTabButtons();
  renderJournal();
  updateHeaderTitle();
  setStage('home');
  persistSession();
}

function resetSession() {
  if (state.busy) return;
  if (state.plan && !window.confirm('新起一笺会开始一段新对话，旧行记仍保存在旧笺里。确定吗？')) return;
  clearLocalConversation();
}

/* ---------- 事件与初始化 ---------- */

function bindEvents() {
  const form = document.getElementById('composer');
  const input = document.getElementById('userInput');
  form.addEventListener('submit', e => {
    e.preventDefault();
    sendText(input.value);
  });
  input.addEventListener('input', () => autoGrow(input));
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  document.getElementById('btnNew').addEventListener('click', resetSession);
  document.getElementById('btnHistory').addEventListener('click', openHistory);
  document.getElementById('btnHomeHistory').addEventListener('click', openHistory);
  document.getElementById('btnTheme').addEventListener('click', toggleTheme);
  document.getElementById('btnAccount').addEventListener('click', () => {
    if (state.user) openCenter('profile');
    else openAuthModal('login');
  });
  document.getElementById('btnShowJournal').addEventListener('click', () => setStage('journal'));
  document.getElementById('btnCollapseJournal').addEventListener('click', () => setStage('chat'));
  document.getElementById('btnFavorite').addEventListener('click', toggleFavorite);

  const tabs = Array.from(document.querySelectorAll('.tab'));
  tabs.forEach((tab, idx) => {
    tab.addEventListener('click', () => switchTab(tab.dataset.tab));
    tab.addEventListener('keydown', e => {
      if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      e.preventDefault();
      const next = tabs[(idx + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
      switchTab(next.dataset.tab);
      next.focus();
    });
  });

  document.addEventListener('click', e => {
    const sample = e.target.closest('.example-sentence');
    if (sample) {
      input.value = sample.dataset.say || '';
      input.focus();
      autoGrow(input);
      return;
    }
    const budgetBtn = e.target.closest('[data-action="toggle-budget"]');
    if (budgetBtn) {
      state.budgetOpen = !state.budgetOpen;
      renderJournal();
      return;
    }
    const sessionBtn = e.target.closest('[data-session-action]');
    if (sessionBtn) {
      const item = sessionBtn.closest('.session-item');
      if (item) handleSessionAction(sessionBtn.dataset.sessionAction, item);
      return;
    }
    const favOpen = e.target.closest('[data-fav-open]');
    if (favOpen) {
      openSessionById(favOpen.dataset.favOpen);
      return;
    }
    const favRemove = e.target.closest('[data-fav-remove]');
    if (favRemove) {
      apiDelete(`/api/plan/${encodeURIComponent(favRemove.dataset.favRemove)}/favorite`)
        .then(async () => {
          showToast('已取消收藏');
          await refreshFavorites();
          await renderCenter();
        })
        .catch(err => showToast('操作失败：' + err.message));
      return;
    }
    const stamp = e.target.closest('[data-stamp]');
    if (stamp) {
      state.centerTab = 'sessions';
      state.centerSessionQuery = stamp.dataset.stamp || '';
      syncCenterNav();
      renderCenter();
    }
  });

  document.getElementById('btnExport').addEventListener('click', openExportModal);
  document.getElementById('btnVersions').addEventListener('click', openVersionsModal);
  document.getElementById('btnCloseExport').addEventListener('click', () => closeModal(document.getElementById('exportModal')));
  document.getElementById('btnCloseVersions').addEventListener('click', () => closeModal(document.getElementById('versionsModal')));
  document.querySelectorAll('.sheet-option').forEach(btn => {
    btn.addEventListener('click', () => handleExport(btn.dataset.export));
  });
  document.querySelectorAll('.sheet-backdrop').forEach(backdrop => {
    backdrop.addEventListener('click', e => {
      if (e.target === backdrop) closeModal(backdrop);
    });
  });

  // 认证
  document.getElementById('btnCloseAuth').addEventListener('click', () => closeModal(document.getElementById('authModal')));
  document.getElementById('authTabLogin').addEventListener('click', () => {
    state.authMode = 'login';
    syncAuthModal();
  });
  document.getElementById('authTabRegister').addEventListener('click', () => {
    state.authMode = 'register';
    syncAuthModal();
  });
  document.getElementById('authForm').addEventListener('submit', submitAuth);

  // 旧笺抽屉
  document.getElementById('btnCloseHistory').addEventListener('click', () => closeModal(document.getElementById('historyModal')));
  document.getElementById('historySearch').addEventListener('input', e => {
    clearTimeout(state.searchTimer);
    const q = e.target.value.trim();
    state.searchTimer = setTimeout(async () => {
      try {
        const list = await fetchSessions(q);
        renderSessionList(document.getElementById('historyList'), list);
      } catch (err) {
        renderSessionList(document.getElementById('historyList'), state.sessions || []);
      }
    }, 240);
  });

  // 个人中心
  document.getElementById('btnCloseCenter').addEventListener('click', closeCenter);
  document.querySelectorAll('.center-nav-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      state.centerTab = btn.dataset.center;
      syncCenterNav();
      renderCenter();
    });
  });

  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    const openModals = Array.from(document.querySelectorAll('.sheet-backdrop:not([hidden])'));
    if (openModals.length) {
      closeModal(openModals[openModals.length - 1]);
      return;
    }
    const center = document.getElementById('centerView');
    if (center && !center.hidden) closeCenter();
  });
}

async function init() {
  ensureGuestKey();
  let savedTheme = 'light';
  try {
    savedTheme = localStorage.getItem('lvjian.theme') || 'light';
  } catch (e) {
    savedTheme = 'light';
  }
  applyTheme(savedTheme);
  bindEvents();
  await loadConfig();
  try {
    const me = await apiGet('/api/auth/me');
    state.user = me.user || null;
  } catch (e) {
    state.user = null;
  }
  updateAccountUI();
  await refreshSessionsSilently();
  if (state.user) await refreshFavorites();
  const restored = await restoreSession();
  if (!restored) {
    clearLocalConversation();
  }
  updateStageUI();
  updateHeaderTitle();
}

document.addEventListener('DOMContentLoaded', init);
