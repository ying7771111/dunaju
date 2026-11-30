/* =========================================================
   短剧 · Web Demo 交互层
   ========================================================= */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const el = (id) => document.getElementById(id);
  const view = el('view');
  const tabbar = el('tabbar');
  const overlay = el('overlay');
  const toastEl = el('toast');

  const SKEY = 'hg_search_history_v1';
  const TKEY = 'hg_token_v1';

  const getToken = () => { try { return localStorage.getItem(TKEY) || ''; } catch { return ''; } };
  const setToken = (t) => {
    try { t ? localStorage.setItem(TKEY, t) : localStorage.removeItem(TKEY); } catch { /* ignore */ }
  };

  // 全屏模式：铺满整个浏览器窗口，无手机外壳、无黑色背景
  document.body.classList.add('app-mode');

  /* ------------------------------------------------------ 小工具 */
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
  const pad = (n) => String(n).padStart(2, '0');
  const fmtDur = (s) => {
    if (!isFinite(s) || s < 0) return '00:00';
    const m = Math.floor(s / 60);
    const sec = Math.floor(s % 60);
    return `${pad(m)}:${pad(sec)}`;
  };
  const fmtNum = (n) => {
    if (n >= 1e8) return `${(n / 1e8).toFixed(1).replace(/\.0$/, '')}亿`;
    if (n >= 1e4) return `${(n / 1e4).toFixed(1).replace(/\.0$/, '')}万`;
    return String(n);
  };
  const clamp = (n, a, b) => Math.min(b, Math.max(a, n));

  async function api(url, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(url, { ...opts, headers });
    let data = null;
    try { data = await res.json(); } catch { /* ignore */ }
    if (res.status === 401 && data && data.code === 'auth_required') {
      openAuth('login');
      throw new Error(data.error || '请先登录');
    }
    if (!res.ok) throw new Error((data && data.error) || `请求失败 (${res.status})`);
    return data;
  }
  const post = (url, body) => api(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });

  /* ------------------------------------------------------ 图标 */
  const I = {
    search: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.8-3.8"/></svg>`,
    play: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.2v13.6L19 12z"/></svg>`,
    pause: `<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6.8" y="5" width="3.7" height="14" rx="1.2"/><rect x="13.5" y="5" width="3.7" height="14" rx="1.2"/></svg>`,
    back: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 5-7 7 7 7"/></svg>`,
    chevR: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 5 7 7-7 7"/></svg>`,
    chevD: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>`,
    close: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m6 6 12 12M18 6 6 18"/></svg>`,
    heart: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M12 20s-7.6-4.4-9.1-8.8C1.7 7.8 3.6 4.7 6.8 4.4c2-.2 3.6 1 4.4 2.4l.8 1.3.8-1.3c.8-1.4 2.4-2.6 4.4-2.4 3.2.3 5.1 3.4 3.9 6.8C19.6 15.6 12 20 12 20Z"/></svg>`,
    heartSolid: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 20.4s-7.9-4.6-9.4-9.1C1.4 7.5 3.4 4.3 6.8 4c2.1-.2 3.8 1 4.6 2.5l.6 1.1.6-1.1C13.4 5 15.1 3.8 17.2 4c3.4.3 5.4 3.5 4.2 7.3-1.5 4.5-9.4 9.1-9.4 9.1Z"/></svg>`,
    bookmark: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M6.4 4.6h11.2a1 1 0 0 1 1 1v14.5l-6.6-4.1-6.6 4.1V5.6a1 1 0 0 1 1-1Z"/></svg>`,
    bookmarkSolid: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M6.4 4h11.2a1.4 1.4 0 0 1 1.4 1.4v15.2l-7-4.4-7 4.4V5.4A1.4 1.4 0 0 1 6.4 4Z"/></svg>`,
    share: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="18" cy="5.2" r="2.5"/><circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="18.8" r="2.5"/><path d="m8.2 10.8 7.6-4.4M8.2 13.2l7.6 4.4"/></svg>`,
    trash: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M9.5 7V4.6h5V7M6.6 7l.9 12.4h9l.9-12.4M10.2 10.8v5.4M13.8 10.8v5.4"/></svg>`,
    clock: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.4"/><path d="M12 7.2v5.2l3.4 2"/></svg>`,
    sparkle: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M12 3.2v3.1M12 17.7v3.1M4.3 12h3.1M16.6 12h3.1M6.5 6.5l2.2 2.2M15.3 15.3l2.2 2.2M17.5 6.5l-2.2 2.2M8.7 15.3l-2.2 2.2"/></svg>`,
    info: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="8.4"/><path d="M12 11v5.5M12 7.6v.5"/></svg>`,
    check: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12.6 4.7 4.7L19.5 7"/></svg>`,
    volume: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6.6 9H3.6v6h3L11 19z"/><path d="M14.8 9.2a4 4 0 0 1 0 5.6M17.6 6.4a8 8 0 0 1 0 11.2"/></svg>`,
    mute: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6.6 9H3.6v6h3L11 19z"/><path d="m15.4 10 4.2 4.2M19.6 10l-4.2 4.2"/></svg>`,
    expand: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5"/></svg>`,
    film: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><rect x="3" y="4.6" width="18" height="14.8" rx="3"/><path d="M8 4.6v14.8M16 4.6v14.8M3 9.4h5M3 14.6h5M16 9.4h5M16 14.6h5"/></svg>`,
    list: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h10"/></svg>`,
    star: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="m12 3.4 2.7 5.5 6.1.9-4.4 4.3 1 6-5.4-2.8-5.4 2.8 1-6L3.2 9.8l6.1-.9L12 3.4Z"/></svg>`,
    starSolid: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="m12 3.4 2.7 5.5 6.1.9-4.4 4.3 1 6-5.4-2.8-5.4 2.8 1-6L3.2 9.8l6.1-.9L12 3.4Z"/></svg>`,
    comment: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M21 11.6a8.4 8.4 0 0 1-8.4 8.4c-1.4 0-2.8-.4-4-1.1L3 21l1.7-5.2A8.4 8.4 0 1 1 21 11.6Z"/></svg>`,
  };

  /* ------------------------------------------------------ 状态 */
  const store = {
    boot: null,
    cat: '推荐',
    me: null,
    searchHistory: [],
    homeIndex: 0,
  };

  let actions = {};
  let pageCleanup = [];
  const onCleanup = (fn) => pageCleanup.push(fn);
  const runCleanup = () => {
    pageCleanup.forEach((fn) => { try { fn(); } catch { /* ignore */ } });
    pageCleanup = [];
  };

  /* ------------------------------------------------------ toast / 浮层 */
  let toastTimer = null;
  function toast(msg, ms = 1800) {
    toastEl.textContent = msg;
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('show'), ms);
  }

  function openOverlay(html, mode = 'bottom') {
    overlay.className = `overlay show ${mode === 'center' ? 'align-center' : 'align-bottom'}`;
    overlay.innerHTML = html;
  }
  function closeOverlay() {
    overlay.className = 'overlay';
    overlay.innerHTML = '';
  }
  function openSheet(html, mode = 'bottom') {
    openOverlay(`<div class="sheet">${html}</div>`, mode);
  }
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) closeOverlay();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeOverlay();
  });

  /* ------------------------------------------------------ 本地搜索历史 */
  function loadSearchHistory() {
    try {
      const raw = JSON.parse(localStorage.getItem(SKEY) || '[]');
      return Array.isArray(raw) ? raw.filter((x) => typeof x === 'string').slice(0, 8) : [];
    } catch { return []; }
  }
  function saveSearchHistory() {
    try { localStorage.setItem(SKEY, JSON.stringify(store.searchHistory)); } catch { /* ignore */ }
  }
  function pushSearchHistory(q) {
    q = q.trim();
    if (!q) return;
    store.searchHistory = [q, ...store.searchHistory.filter((x) => x !== q)].slice(0, 8);
    saveSearchHistory();
  }

  /* ------------------------------------------------------ 登录 / 注册 */
  function openAuth(mode = 'login') {
    const isReg = mode === 'register';
    openOverlay(`
      <div class="modal auth-modal">
        <button class="sheet-close" data-act="closeOverlay">${I.close}</button>
        <div class="auth-tabs">
          <button class="auth-tab ${!isReg ? 'on' : ''}" data-act="authTab" data-mode="login">登录</button>
          <button class="auth-tab ${isReg ? 'on' : ''}" data-act="authTab" data-mode="register">注册</button>
        </div>
        <p class="auth-sub">${isReg ? '注册即送 68 剧币' : '登录后同步你的历史、收藏与剧币'}</p>
        <input class="auth-input" id="authUser" maxlength="20" autocomplete="username" placeholder="用户名（2-20 位字母/数字/中文）">
        ${isReg ? '<input class="auth-input" id="authNick" maxlength="20" placeholder="昵称（选填）">' : ''}
        <input class="auth-input" id="authPass" type="password" maxlength="16" autocomplete="${isReg ? 'new-password' : 'current-password'}" placeholder="密码（8-16 位）">
        <div class="auth-err" id="authErr"></div>
        <button class="btn-primary auth-go" id="authGo" data-act="authSubmit">${isReg ? '注册并登录' : '登录'}</button>
        <p class="auth-note">不登录也可以浏览 · 点赞、收藏、历史需要登录</p>
      </div>`, 'center');
    const user = el('authUser');
    const pass = el('authPass');
    const submit = async () => {
      const username = user.value.trim();
      const password = pass.value;
      const errEl = el('authErr');
      const goBtn = el('authGo');
      if (!username || !password) { errEl.textContent = '请输入用户名和密码'; return; }
      goBtn.disabled = true;
      errEl.textContent = '';
      try {
        const body = { username, password };
        const nick = el('authNick');
        if (isReg && nick) body.nickname = nick.value.trim();
        const r = await api(isReg ? '/api/register' : '/api/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        setToken(r.token);
        store.me = r.me;
        closeOverlay();
        toast(isReg ? '注册成功，已赠送 68 剧币' : `欢迎回来，${r.me.nickname}`);
        await refreshBoot();
      } catch (err) {
        errEl.textContent = err.message || '操作失败';
      } finally {
        goBtn.disabled = false;
      }
    };
    actions.authSubmit = submit;
    actions.authTab = (node) => openAuth(node.dataset.mode);
    [user, pass, el('authNick')].forEach((inp) => {
      if (inp) inp.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); submit(); }
      });
    });
    setTimeout(() => user.focus(), 80);
  }

  async function refreshBoot() {
    try {
      store.boot = await api('/api/bootstrap');
      store.me = store.boot.me;
    } catch { /* ignore */ }
    currentRaw = '';
    await route();
  }

  async function logout() {
    try { await post('/api/logout', {}); } catch { /* ignore */ }
    setToken('');
    store.me = null;
    toast('已退出登录');
    await refreshBoot();
  }

  /* ------------------------------------------------------ 顶栏焦点 */
  function setTab(active) {
    $$('.tab', tabbar).forEach((t) => t.classList.toggle('active', t.dataset.tab === active));
  }
  function showTabbar(active) {
    tabbar.hidden = false;
    setTab(active);
  }
  function hideTabbar() { tabbar.hidden = true; }

  /* ------------------------------------------------------ 卡片 */
  const CAT_TAGS = {
    都市: ['都市'], 古装: ['古装'], 甜宠: ['甜宠'], 悬疑: ['悬疑'],
    逆袭: ['逆袭', '重生', '复仇'], 青春: ['青春', '校园'], 仙侠: ['仙侠'],
  };
  function inCat(d, cat) {
    if (cat === '推荐') return true;
    const tags = CAT_TAGS[cat] || [cat];
    return d.tags.some((t) => tags.includes(t));
  }

  function cardHTML(d) {
    return `
      <a class="card" href="#/play/${d.id}" aria-label="${esc(d.title)}">
        <img src="${d.cover}" alt="" loading="lazy">
        <span class="c-badge">全 ${d.episodes} 集</span>
        <span class="c-rating">${d.rating.toFixed(1)}</span>
        <div class="c-body">
          <h3 class="c-title">${esc(d.title)}</h3>
          <div class="c-sub">
            <span class="c-eps">${esc(d.tags[0])}</span>
            <span>${esc(d.plays)}播放</span>
          </div>
          ${d.rec_reason ? `<div class="c-reason">✨ ${esc(d.rec_reason)}</div>` : ''}
        </div>
      </a>`;
  }

  function hotCardHTML(d, i) {
    return `
      <a class="hot-card" href="#/play/${d.id}" aria-label="${esc(d.title)}">
        <div class="hot-cover">
          <img src="${d.cover}" alt="" loading="lazy">
          <span class="hot-rank ${i < 3 ? 'top' : ''}">${pad(i + 1)}</span>
          <span class="hot-title">${esc(d.title)}</span>
        </div>
      </a>`;
  }

  function recRowHTML(d) {
    return `
      <a class="rec" href="#/play/${d.id}">
        <span class="rec-cover"><img src="${d.cover}" alt=""></span>
        <div class="rec-body">
          <h3>${esc(d.title)}</h3>
          <p>${d.tags.join(' · ')} · 全${d.episodes}集</p>
        </div>
        <span class="rec-play">${I.play}</span>
      </a>`;
  }

  /* ------------------------------------------------------ 首页 */
  function browseHTML() {
    const b = store.boot;
    const hot = [...b.dramas].sort((a, c) => c.heat - a.heat).slice(0, 6);
    const cat = store.cat;
    const list = b.dramas.filter((d) => inCat(d, cat));

    return `
      <div class="page page-home">
        <header class="home-head">
          <div class="brand">
            <span class="logo"><img src="/static/img/cat-logo.png" alt=""></span>
            <span class="brand-text"><b>短剧</b><i>SHORT DRAMA</i></span>
          </div>
          <a class="search-pill" href="#/search">${I.search}<span>搜索短剧、演员、剧情</span></a>
        </header>

        <div class="chips" id="chips">
          ${b.categories.map((c) => `<button class="chip ${c === cat ? 'active' : ''}" data-act="cat" data-cat="${esc(c)}">${esc(c)}</button>`).join('')}
        </div>

        ${cat === '推荐' ? `
        <section id="hotSec">
          <div class="sec-head">
            <h2 class="sec-title"><span class="flame">🔥</span>正在热播</h2>
            <a class="sec-more" href="#/search">更多${I.chevR}</a>
          </div>
          <div class="hot-row">${hot.map((d, i) => hotCardHTML(d, i)).join('')}</div>
        </section>` : ''}

        <section id="recSec">
          <div class="sec-head">
            <h2 class="sec-title" id="recTitle">${cat === '推荐' ? '为你推荐' : `${esc(cat)} · 精选`}</h2>
            <span class="sec-more" id="recCount">${b.personalized && cat === '推荐' ? '按你的口味排序' : `${list.length} 部好剧`}</span>
          </div>
          <div class="grid" id="grid">${list.map(cardHTML).join('')}</div>
          <div class="home-end">— 已经到底啦 —</div>
        </section>
      </div>`;
  }

  function renderGrid() {
    const grid = el('grid');
    if (!grid) return;
    const list = store.boot.dramas.filter((d) => inCat(d, store.cat));
    grid.innerHTML = list.length
      ? list.map(cardHTML).join('')
      : `<div class="empty-line" style="grid-column:1/-1;padding:40px 0">这个分类还没有剧集，去看看别的吧</div>`;
    const count = el('recCount');
    if (count) {
      count.textContent = store.boot.personalized && store.cat === '推荐'
        ? '按你的口味排序' : `${list.length} 部好剧`;
    }
  }

  function renderBrowse() {
    if (!store.boot) return;
    view.innerHTML = browseHTML();
    document.title = '视频 · 短剧';
    const chips = el('chips');
    if (chips) {
      let down = false;
      let startX = 0;
      let startLeft = 0;
      let dragged = false;
      chips.addEventListener('pointerdown', (e) => {
        if (e.pointerType !== 'mouse' || e.button !== 0) return;
        down = true;
        dragged = false;
        startX = e.clientX;
        startLeft = chips.scrollLeft;
      });
      chips.addEventListener('pointermove', (e) => {
        if (!down) return;
        const dx = e.clientX - startX;
        if (Math.abs(dx) > 3) {
          // 真正开始拖动才捕获指针；普通点击不捕获，
          // 否则 click 事件会被重定向到 chips 容器，分类按钮失效
          if (!dragged) {
            dragged = true;
            chips.classList.add('dragging');
            try { chips.setPointerCapture(e.pointerId); } catch { /* ignore */ }
          }
          chips.scrollLeft = startLeft - dx;
        }
      });
      const end = () => {
        down = false;
        chips.classList.remove('dragging');
      };
      chips.addEventListener('pointerup', end);
      chips.addEventListener('pointercancel', end);
      chips.addEventListener('click', (e) => {
        if (dragged) {
          e.preventDefault();
          e.stopPropagation();
          dragged = false;
        }
      }, true);
    }
  }

  /* ------------------------------------------------------ 详情子页（不切换 tab） */
  function epButtonHTML(n, cur) {
    return `<button class="ep ${n === cur ? 'on' : ''}" data-act="detailEp" data-ep="${n}">${n}</button>`;
  }

  function detailHTML(d, data, ep) {
    const epCount = Math.min(d.episodes, 24);
    const showAll = d.episodes > epCount;
    const eps = Array.from({ length: epCount }, (_, i) => epButtonHTML(i + 1, ep)).join('');

    return `
      <div class="page page-detail">
        <header class="vhead">
          <button class="icon-btn" data-act="back" aria-label="返回">${I.back}</button>
          <div class="vhead-title">${esc(d.title)}<span>选集 / 简介</span></div>
          <a class="icon-btn" href="#/search" aria-label="搜索">${I.search}</a>
        </header>

        <div class="dposter" style="background-image:url('${d.cover}')" data-act="playDetail" data-id="${d.id}" data-ep="${ep}" role="button" tabindex="0" aria-label="去播放">
          <div class="dposter-shade"></div>
          <span class="dlabel">短剧 · 全${d.episodes}集</span>
          <button class="dplay" data-act="playDetail" data-id="${d.id}" data-ep="${ep}" aria-label="播放">${I.play}</button>
        </div>

        <div class="vinfo">
          <h1>${esc(d.title)}</h1>
          <div class="vmeta">
            <b>${d.rating.toFixed(1)}分</b><i class="dot"></i>
            <span>全${d.episodes}集</span><i class="dot"></i>
            <span>${esc(d.year)}</span><i class="dot"></i>
            <span id="likeMeta">${fmtNum(d.like_count)}人点赞</span>
          </div>
          <div class="vmeta" style="margin-top:7px">
            ${d.tags.map((t) => `<span class="vtag">${esc(t)}</span>`).join('')}
            <span style="color:rgba(255,255,255,.32)">${esc(d.actors)}</span>
          </div>
          <div class="vactions">
            <button class="vact ${d.fav ? 'on' : ''}" id="favBtn" data-act="fav" data-id="${d.id}">
              ${d.fav ? I.bookmarkSolid : I.bookmark}<span>${d.fav ? '已收藏' : '收藏'}</span>
            </button>
            <button class="vact ${d.liked ? 'on' : ''}" id="likeBtn" data-act="like" data-id="${d.id}">
              ${d.liked ? I.heartSolid : I.heart}<span id="likeCount">${fmtNum(d.like_count)}</span>
            </button>
            <button class="vact" data-act="share" data-id="${d.id}">${I.share}<span>分享</span></button>
          </div>
        </div>

        <section class="vsec">
          <div class="vsec-head">
            <h2>选集</h2>
            <button class="link" data-act="allEps">全${d.episodes}集${I.chevR}</button>
          </div>
          <div class="eps" id="eps">${eps}</div>
          ${showAll ? `<button class="link" style="margin-top:10px" data-act="allEps">查看全部 ${d.episodes} 集${I.chevR}</button>` : ''}
        </section>

        <section class="vsec rating-sec">
          <div class="vsec-head"><h2>评分</h2><span class="rating-score">${d.rating.toFixed(1)} / 10</span></div>
          <div class="stars" role="img" aria-label="评分 ${d.rating.toFixed(1)} 分，共 10 分">
            ${Array.from({ length: 5 }, (_, i) => {
              const pct = Math.max(0, Math.min(1, d.rating / 2 - i)) * 100;
              return `<span class="star"><span class="star-bg">${I.star}</span><span class="star-fg" style="width:${pct}%">${I.starSolid}</span></span>`;
            }).join('')}
          </div>
          <p class="rating-note">5 颗星 · 共 10 分</p>
        </section>

        <section class="vsec">
          <div class="vsec-head"><h2>剧情简介</h2></div>
          <p class="syn" id="syn">${esc(d.synopsis)}</p>
          <button class="syn-toggle" id="synToggle" data-act="toggleSyn">展开${I.chevD}</button>
        </section>

        <section class="vsec" style="padding-bottom:22px">
          <div class="vsec-head"><h2>看过的人还看了</h2></div>
          ${data.recommend.map(recRowHTML).join('')}
        </section>
      </div>`;
  }

  async function renderDetail(id, epParam) {
    let data;
    try {
      data = await api(`/api/drama/${id}`);
    } catch (err) {
      toast(err.message || '剧集不存在');
      go('#/video');
      return;
    }
    const d = data.drama;
    let ep = parseInt(epParam, 10);
    if (!Number.isFinite(ep) || ep < 1) ep = data.history ? data.history.episode : 1;
    ep = clamp(ep, 1, d.episodes);
    view.innerHTML = detailHTML(d, data, ep);
    document.title = `${d.title} · 短剧`;
    bindDetail(d);
    const active = $('#eps .ep.on');
    if (active) {
      const eps = el('eps');
      eps.scrollLeft = Math.max(0, active.offsetLeft - (eps.clientWidth - active.offsetWidth) / 2);
    }
  }

  function bindDetail(d) {
    actions.playDetail = (node) => {
      const ep = Number(node.dataset.ep) || 1;
      go(`#/play/${d.id}?ep=${ep}`);
    };
    actions.detailEp = (node) => {
      const ep = Number(node.dataset.ep) || 1;
      go(`#/play/${d.id}?ep=${ep}`);
    };
    actions.toggleSyn = (node) => {
      const syn = el('syn');
      const open = syn.classList.toggle('open');
      node.classList.toggle('open', open);
      node.innerHTML = `${open ? '收起' : '展开'}${I.chevD}`;
    };
    actions.allEps = () => {
      openSheet(`
        <div class="sheet-handle"></div>
        <button class="sheet-close" data-act="closeOverlay">${I.close}</button>
        <h2>全部剧集</h2>
        <p class="sub">《${esc(d.title)}》全 ${d.episodes} 集</p>
        <div class="ep-grid" id="sheetEps">
          ${Array.from({ length: d.episodes }, (_, i) => `<button data-n="${i + 1}">${i + 1}</button>`).join('')}
        </div>`);
      el('sheetEps').addEventListener('click', (e) => {
        const b = e.target.closest('button[data-n]');
        if (!b) return;
        const ep = Number(b.dataset.n);
        closeOverlay();
        go(`#/play/${d.id}?ep=${ep}`);
      });
    };
  }

  /* ------------------------------------------------------ 首页短剧封面流（一部一屏） */
  function homeFeedHTML() {
    const dramas = [...store.boot.dramas].sort((a, b) => b.heat - a.heat);
    return `<div class="page page-home-feed"><div class="home-feed" id="homeFeed">
      ${dramas.map((d) => `
        <a class="home-slide" href="#/play/${d.id}" data-id="${d.id}" style="background-image:url('${d.cover}')">
          <video class="home-video" src="${(d.videos && d.videos[0]) || d.video || '/media/oceans.mp4'}" poster="${d.cover}" muted playsinline preload="metadata"></video>
          <div class="home-slide-shade"></div>
          <div class="home-slide-info">
            <img class="home-slide-avatar" src="${d.cover}" alt="">
            <div class="home-slide-txt">
              <div class="home-slide-kicker">${esc(d.tags[0])} · 全${d.episodes}集 · ${d.rating.toFixed(1)}分</div>
              <h2 class="home-slide-title">${esc(d.title)}</h2>
              <p class="home-slide-desc">${esc(d.tagline)}</p>
              <p class="home-slide-hint">下滑下一部 · 点击进入播放</p>
            </div>
          </div>
        </a>`).join('')}
    </div><div class="rail-host" id="homeRail"></div></div>`;
  }

  function renderHomeFeed() {
    if (!store.boot) return;
    view.innerHTML = homeFeedHTML();
    document.title = '短剧 · 全剧集免费看';
    const feed = el('homeFeed');
    if (!feed) return;
    const slides = $$('.home-slide', feed);
    const videos = slides.map((slide) => slide.querySelector('video'));
    const dramas = [...store.boot.dramas].sort((a, b) => b.heat - a.heat);
    const start = clamp(store.homeIndex || 0, 0, slides.length - 1);
    let active = -1;
    const activate = (i) => {
      if (i === active || !Number.isFinite(i) || i < 0 || i >= slides.length) return;
      active = i;
      store.homeIndex = i;
      const railHost = el('homeRail');
      if (railHost && dramas[i]) railHost.innerHTML = actionRailHTML(dramas[i], 1);
      videos.forEach((v, k) => {
        if (!v) return;
        if (k === i) v.play().catch(() => {});
        else v.pause();
      });
    };
    const io = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting && entry.intersectionRatio > 0.6) {
          activate(Number(entry.target.dataset.index));
        }
      });
    }, { root: feed, threshold: [0.6] });

    let ticking = false;
    const onScroll = () => {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(() => {
        ticking = false;
        const i = Math.round(feed.scrollTop / feed.clientHeight);
        activate(clamp(i, 0, slides.length - 1));
      });
    };
    feed.addEventListener('scroll', onScroll, { passive: true });

    let wheelAt = 0;
    const onWheel = (e) => {
      const now = Date.now();
      if (now - wheelAt < 500) return;
      wheelAt = now;
      e.preventDefault();
      const dir = e.deltaY > 0 ? 1 : -1;
      const next = clamp(active + dir, 0, slides.length - 1);
      if (next !== active) {
        feed.scrollTo({ top: next * feed.clientHeight, behavior: 'smooth' });
        activate(next);
      }
    };
    feed.addEventListener('wheel', onWheel, { passive: false });

    slides.forEach((slide, i) => {
      slide.dataset.index = String(i);
      io.observe(slide);
      const v = videos[i];
      if (v) {
        v.addEventListener('ended', () => {
          const next = (i + 1) % slides.length;
          feed.scrollTo({ top: next * feed.clientHeight, behavior: 'smooth' });
        });
      }
    });
    requestAnimationFrame(() => {
      feed.scrollTop = start * feed.clientHeight;
      activate(start);
    });
    onCleanup(() => {
      feed.removeEventListener('scroll', onScroll);
      feed.removeEventListener('wheel', onWheel);
      io.disconnect();
      videos.forEach((v) => { if (v) v.pause(); });
    });
  }

  /* ------------------------------------------------------ 共用剧集播放器（一集一屏） */
  function playerHTML(d, ep) {
    return `
      <div class="page page-player">
        <div class="ep-player" id="epPlayer">
          <video id="epVideo" class="ep-video" src="${(d.videos && d.videos[ep - 1]) || d.video || '/media/oceans.mp4'}" poster="${d.cover}" muted playsinline preload="metadata"></video>
          <div class="ep-shade"></div>
          <button class="icon-btn ep-back" data-act="back" aria-label="返回">${I.back}</button>
          <a class="ep-info" href="#/detail/${d.id}?ep=${ep}" data-act="openDetail" data-id="${d.id}" data-ep="${ep}">
            <img class="ep-avatar" src="${d.cover}" alt="">
            <div class="ep-txt">
              <div class="ep-kicker"><span class="ep-num" id="epNum">第${ep}集</span> · ${esc(d.tags[0])} · 全${d.episodes}集</div>
              <h2 class="ep-title">${esc(d.title)}</h2>
              <p class="ep-desc">${esc(d.tagline)}</p>
              <p class="ep-hint">上滑下一集 · 点头像看详情</p>
            </div>
          </a>
          <div class="player-rail" id="playerRail">${actionRailHTML(d, ep)}</div>
        </div>
      </div>`;
  }

  function renderPlay(id, epParam) {
    if (!store.boot) return;
    const d = store.boot.dramas.find((x) => x.id === Number(id));
    if (!d) {
      toast('剧集不存在');
      go('#/home');
      return;
    }
    let ep = parseInt(epParam, 10);
    if (!Number.isFinite(ep) || ep < 1) ep = 1;
    ep = clamp(ep, 1, d.episodes);
    view.innerHTML = playerHTML(d, ep);
    document.title = `${d.title} 第${ep}集 · 短剧`;
    setupEpisodePlayer(d, ep);
  }

  function setupEpisodePlayer(d, ep0) {
    const video = el('epVideo');
    const player = el('epPlayer');
    const info = $('.ep-info', player);
    const epNum = el('epNum');
    let ep = ep0;
    let lastSave = 0;
    let startY = 0;
    let startX = 0;
    let moved = false;
    let wheelAt = 0;

    const saveHistory = (keepalive) => {
      if (!video.duration) return;
      const body = JSON.stringify({
        drama_id: d.id,
        episode: ep,
        position: video.currentTime,
        duration: video.duration,
      });
      if (store.me) {
        store.me.last_drama_id = d.id;
        store.me.last_episode = ep;
      }
      try {
        const headers = { 'Content-Type': 'application/json' };
        const token = getToken();
        if (token) headers.Authorization = `Bearer ${token}`;
        fetch('/api/history', {
          method: 'POST',
          headers,
          body,
          keepalive,
        }).catch(() => {});
      } catch { /* ignore */ }
    };

    const setEpisode = (next) => {
      if (next < 1) { toast('已经是第一集'); return; }
      if (next > d.episodes) { toast('已经是最后一集'); return; }
      saveHistory(true);
      ep = next;
      epNum.textContent = `第${ep}集`;
      info.dataset.ep = String(ep);
      info.setAttribute('href', `#/detail/${d.id}?ep=${ep}`);
      const rail = el('playerRail');
      if (rail) rail.innerHTML = actionRailHTML(d, ep);
      try { history.replaceState(null, '', `#/play/${d.id}?ep=${ep}`); } catch { /* ignore */ }
      const src = (d.videos && d.videos[ep - 1]) || d.video || '/media/oceans.mp4';
      if (video.getAttribute('src') !== src) { video.src = src; video.load(); }
      video.currentTime = 0;
      video.play().catch(() => {});
    };

    player.addEventListener('pointerdown', (e) => {
      if (e.target.closest('button, a, input')) return;
      startY = e.clientY;
      startX = e.clientX;
      moved = false;
      try { player.setPointerCapture(e.pointerId); } catch { /* ignore */ }
    });
    player.addEventListener('pointerup', (e) => {
      if (e.target.closest('button, a, input')) return;
      const dy = e.clientY - startY;
      const dx = e.clientX - startX;
      if (Math.abs(dy) > 64 && Math.abs(dy) > Math.abs(dx)) {
        moved = true;
        setEpisode(dy < 0 ? ep + 1 : ep - 1);
      }
    });
    player.addEventListener('pointercancel', () => { moved = false; });

    player.addEventListener('wheel', (e) => {
      const now = Date.now();
      if (now - wheelAt < 550) return;
      wheelAt = now;
      e.preventDefault();
      setEpisode(e.deltaY > 0 ? ep + 1 : ep - 1);
    }, { passive: false });

    player.addEventListener('click', (e) => {
      if (e.target.closest('button, a, input')) return;
      if (moved) { moved = false; return; }
      if (video.paused) video.play().catch(() => {}); else video.pause();
    });
    video.addEventListener('timeupdate', () => {
      const now = Date.now();
      if (now - lastSave > 8000) {
        lastSave = now;
        saveHistory(false);
      }
    });
    video.addEventListener('ended', () => {
      if (ep < d.episodes) setEpisode(ep + 1);
      else toast('全剧已看完，去「视频」看看别的吧');
    });
    video.addEventListener('error', () => toast('视频加载失败'));

    const begin = () => { video.play().catch(() => {}); };
    video.addEventListener('loadedmetadata', begin, { once: true });
    if (video.readyState >= 1) begin();

    const onHidden = () => { if (document.hidden) saveHistory(true); };
    document.addEventListener('visibilitychange', onHidden);
    onCleanup(() => {
      document.removeEventListener('visibilitychange', onHidden);
      saveHistory(true);
      video.pause();
    });
  }

  /* ------------------------------------------------------ 我的 */
  function mineHTML(me) {
    return `
      <div class="page page-mine">
        <div class="mine-head">
          <div class="mine-top">
            <h1>我的</h1>
            <a class="head-btn" href="#/search" aria-label="搜索">${I.search}</a>
          </div>
          <div class="profile">
            <div class="avatar"><img src="/static/img/cat-logo.png" alt=""></div>
            <div>
              <div class="p-name"><b>${esc(me.nickname)}</b><span class="p-pill">普通用户</span></div>
              <div class="p-uid">ID ${esc(me.uid)} · 已陪伴 ${Math.max(1, Math.floor((Date.now() / 1000 - (me.created_at || Date.now() / 1000)) / 86400) + 1)} 天</div>
            </div>
            <span class="mine-chev">${I.chevR}</span>
          </div>
          <div class="stats">
            <button class="stat" data-act="goHistory"><b>${me.history_count}</b><span>观看历史</span></button>
            <button class="stat" data-act="goCollections"><b>${me.favorite_count}</b><span>我的收藏</span></button>
          </div>
        </div>

        <div class="mine-body">
          <div class="menu">
            <a class="mrow" href="#/history">
              <span class="m-ico">${I.clock}</span><span class="m-label">观看历史</span><span class="m-hint">${me.history_count} 条记录</span><span class="chev">${I.chevR}</span>
            </a>
            <a class="mrow" href="#/collections">
              <span class="m-ico">${I.bookmark}</span><span class="m-label">我的收藏</span><span class="m-hint">${me.favorite_count} 部</span><span class="chev">${I.chevR}</span>
            </a>
            <a class="mrow" href="#/likes">
              <span class="m-ico">${I.heart}</span><span class="m-label">我的喜欢</span><span class="m-hint">${me.liked_count} 部</span><span class="chev">${I.chevR}</span>
            </a>
            <a class="mrow" href="#/myworks">
              <span class="m-ico">${I.film}</span><span class="m-label">我发布的视频</span><span class="chev">${I.chevR}</span>
            </a>
            <button class="mrow" data-act="clearCache">
              <span class="m-ico">${I.sparkle}</span><span class="m-label">清除缓存</span><span class="chev">${I.chevR}</span>
            </button>
            <button class="mrow" data-act="about">
              <span class="m-ico">${I.info}</span><span class="m-label">关于短剧</span><span class="chev">${I.chevR}</span>
            </button>
            <button class="mrow" data-act="logout">
              <span class="m-ico">${I.back}</span><span class="m-label">退出登录</span><span class="chev">${I.chevR}</span>
            </button>
          </div>

          <div class="mine-foot">短剧 · V2.0</div>
        </div>
      </div>`;
  }

  function guestMineHTML() {
    return `
      <div class="page page-mine">
        <div class="mine-head">
          <div class="mine-top">
            <h1>我的</h1>
            <a class="head-btn" href="#/search" aria-label="搜索">${I.search}</a>
          </div>
          <div class="profile">
            <div class="avatar"><img src="/static/img/cat-logo.png" alt=""></div>
            <div>
              <div class="p-name"><b>未登录</b></div>
              <div class="p-uid">登录同步历史、收藏与剧币</div>
            </div>
          </div>
          <div class="guest-cta">
            <button class="btn-primary" data-act="openAuth" data-mode="register">注册领 68 剧币</button>
            <button class="btn-ghost" data-act="openAuth" data-mode="login">已有账号，登录</button>
          </div>
        </div>
        <div class="mine-body">
          <div class="menu">
            <button class="mrow" data-act="openAuth" data-mode="login">
              <span class="m-ico">${I.clock}</span><span class="m-label">观看历史</span><span class="m-hint">登录可见</span><span class="chev">${I.chevR}</span>
            </button>
            <button class="mrow" data-act="openAuth" data-mode="login">
              <span class="m-ico">${I.bookmark}</span><span class="m-label">我的收藏</span><span class="m-hint">登录可见</span><span class="chev">${I.chevR}</span>
            </button>
            <button class="mrow" data-act="about">
              <span class="m-ico">${I.info}</span><span class="m-label">关于短剧</span><span class="chev">${I.chevR}</span>
            </button>
          </div>
          <div class="mine-foot">短剧 · V2.0</div>
        </div>
      </div>`;
  }

  async function renderMine() {
    let me;
    try {
      me = (await api('/api/me')).me;
    } catch (err) {
      toast(err.message || '加载失败');
      return;
    }
    store.me = me;
    if (!me) {
      view.innerHTML = guestMineHTML();
      document.title = '我的 · 短剧';
      return;
    }
    view.innerHTML = mineHTML(me);
    document.title = '我的 · 短剧';
  }

  /* ------------------------------------------------------ 搜索 */
  const HOT_WORDS = ['夜色正浓', '甜宠', '古装', '悬疑', '逆袭', '重回十八岁', '先婚后爱', '长安第一娇'];

  function searchSuggestHTML() {
    const hist = store.searchHistory;
    return `
      <div class="s-block">
        <div class="s-block-head"><h2><span class="hot-ico">🔥</span>热门搜索</h2></div>
        <div class="tags">
          ${HOT_WORDS.map((w, i) => `<button class="tag ${i < 3 ? 'hot' : ''}" data-act="useWord" data-word="${esc(w)}">${esc(w)}</button>`).join('')}
        </div>
      </div>
      ${hist.length ? `
      <div class="s-block">
        <div class="s-block-head">
          <h2>搜索历史</h2>
          <button data-act="clearSearchHistory">清空</button>
        </div>
        <div class="tags">
          ${hist.map((w) => `<button class="tag" data-act="useWord" data-word="${esc(w)}">${esc(w)}</button>`).join('')}
        </div>
      </div>` : ''}
      <div class="s-block">
        <div class="s-block-head"><h2>大家都在看</h2></div>
        <div class="rank-list">
          ${[...store.boot.dramas].sort((a, b) => b.heat - a.heat).slice(0, 6).map((d, i) => `
            <button class="rank-row" data-act="openPlay" data-id="${d.id}">
              <span class="rank-no ${i < 3 ? 'top' : ''}">${pad(i + 1)}</span>
              <span class="rank-word">${esc(d.title)}</span>
              <span class="rank-tag">${esc(d.plays)}播放</span>
            </button>`).join('')}
        </div>
      </div>
      <div style="height:28px"></div>`;
  }

  function highlight(text, q) {
    const safe = esc(text);
    if (!q) return safe;
    const re = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
    return safe.replace(re, (m) => `<mark>${m}</mark>`);
  }

  function resultHTML(dramas, q) {
    if (!dramas.length) {
      return `
        <div class="no-result">
          <div class="nr-ico">${I.search}</div>
          <h3>没有找到「${esc(q)}」</h3>
          <p>换个关键词试试，比如「甜宠」「逆袭」<br>或者直接去首页逛逛</p>
        </div>`;
    }
    return `
      <div class="result-head">找到 ${dramas.length} 部相关短剧</div>
      ${dramas.map((d) => `
        <a class="res-row" href="#/play/${d.id}" data-act="openResult" data-id="${d.id}" data-q="${esc(q)}">
          <span class="res-cover"><img src="${d.cover}" alt=""></span>
          <div class="res-main">
            <h3>${highlight(d.title, q)}</h3>
            <div class="res-meta"><b>${d.rating.toFixed(1)}分</b> · 全${d.episodes}集 · ${esc(d.plays)}播放</div>
            <div class="res-tags">
              ${d.tags.slice(0, 3).map((t) => `<span>${esc(t)}</span>`).join('')}
              <span>${esc(d.actors)}</span>
            </div>
          </div>
          <span class="res-play">${I.play}</span>
        </a>`).join('')}
      <div style="height:24px"></div>`;
  }

  function renderSearch(q) {
    const hq = (q || '').trim();
    view.innerHTML = `
      <div class="page page-search">
        <div class="search-head">
          <button class="icon-btn" data-act="back" style="background:#fff;color:#55525a;box-shadow:inset 0 0 0 1px rgba(23,23,27,.06)" aria-label="返回">${I.back}</button>
          <div class="search-box">
            ${I.search}
            <input id="searchInput" type="search" enterkeyhint="search" autocomplete="off" placeholder="搜索短剧、演员、剧情" value="${esc(hq)}">
            <button class="search-clear ${hq ? '' : 'hide'}" id="clearQ" aria-label="清空">${I.close}</button>
          </div>
          <button class="search-cancel" data-act="back">取消</button>
        </div>
        <div id="searchBody"></div>
      </div>`;
    document.title = hq ? `搜索 · ${hq}` : '搜索 · 短剧';

    const input = el('searchInput');
    const clearBtn = el('clearQ');
    let timer = null;

    const run = async (query, remember = false) => {
      const body = el('searchBody');
      if (!query) {
        body.innerHTML = searchSuggestHTML();
        return;
      }
      if (remember) pushSearchHistory(query);
      body.innerHTML = `<div style="padding:40px 0;text-align:center;font-size:11px;color:#b1ada7">搜索中…</div>`;
      try {
        const data = await api(`/api/search?q=${encodeURIComponent(query)}`);
        if (el('searchBody')) body.innerHTML = resultHTML(data.dramas, query);
        document.title = `搜索 · ${query}`;
      } catch (err) {
        body.innerHTML = `<div class="no-result"><div class="nr-ico">${I.info}</div><h3>搜索失败</h3><p>${esc(err.message)}</p></div>`;
      }
    };

    input.addEventListener('input', () => {
      const query = input.value.trim();
      clearBtn.classList.toggle('hide', !query);
      clearTimeout(timer);
      try {
        history.replaceState(null, '', query ? `#/search?q=${encodeURIComponent(query)}` : '#/search');
      } catch { /* ignore */ }
      timer = setTimeout(() => run(query), 230);
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        clearTimeout(timer);
        const query = input.value.trim();
        if (query) {
          pushSearchHistory(query);
          run(query);
          input.blur();
        }
      }
    });
    clearBtn.addEventListener('click', () => {
      input.value = '';
      clearBtn.classList.add('hide');
      input.focus();
      try { history.replaceState(null, '', '#/search'); } catch { /* ignore */ }
      el('searchBody').innerHTML = searchSuggestHTML();
    });

    if (hq) run(hq); else el('searchBody').innerHTML = searchSuggestHTML();
    if (window.matchMedia('(hover: hover)').matches) {
      setTimeout(() => input.focus(), 120);
    }
  }

  /* ------------------------------------------------------ 历史 */
  function dayLabel(ts) {
    const d = new Date(ts * 1000);
    const now = new Date();
    const start = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const diff = Math.round((start(now) - start(d)) / 86400000);
    if (diff <= 0) return '今天';
    if (diff === 1) return '昨天';
    if (diff <= 6) return '近七天';
    return `${d.getMonth() + 1}月${d.getDate()}日`;
  }
  function clockLabel(ts) {
    const d = new Date(ts * 1000);
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function historyRowHTML(item) {
    const d = item.drama;
    const pct = item.duration > 0 ? clamp((item.position / item.duration) * 100, 2, 100) : 0;
    return `
      <div class="h-row" data-row="${d.id}">
        <a class="h-cover" href="#/play/${d.id}?ep=${item.episode}"><img src="${d.cover}" alt=""></a>
        <a class="h-main" href="#/play/${d.id}?ep=${item.episode}">
          <h4>${esc(d.title)}</h4>
          <p>看到第 ${item.episode} 集 · ${dayLabel(item.updated_at)} ${clockLabel(item.updated_at)}</p>
          <div class="progress"><i style="width:${pct}%"></i></div>
        </a>
        <div class="h-actions">
          <button class="h-del" data-act="delHist" data-id="${d.id}" aria-label="删除记录">${I.trash}</button>
        </div>
      </div>`;
  }

  function renderHistoryHTML(items) {
    if (!items.length) {
      return `
        <div class="page page-history">
          ${historyHead()}
          <div class="empty">
            <div class="empty-art">${I.clock}</div>
            <h3>还没有观看记录</h3>
            <p>看过的短剧会自动保存在这里<br>方便下次接着追</p>
            <a class="btn-ghost" href="#/home">去首页看看${I.chevR}</a>
          </div>
        </div>`;
    }
    const groups = [];
    const map = new Map();
    items.forEach((it) => {
      const label = dayLabel(it.updated_at);
      if (!map.has(label)) { map.set(label, []); groups.push(label); }
      map.get(label).push(it);
    });
    return `
      <div class="page page-history">
        ${historyHead()}
        ${groups.map((g) => `
          <div class="h-group">
            <h3>${g}</h3>
            ${map.get(g).map(historyRowHTML).join('')}
          </div>`).join('')}
        <div style="height:26px"></div>
      </div>`;
  }
  function historyHead() {
    return `
      <div class="subhead">
        <button class="icon-btn" data-act="back" style="background:#fff;color:#55525a;box-shadow:inset 0 0 0 1px rgba(23,23,27,.06)" aria-label="返回">${I.back}</button>
        <h1>观看历史</h1>
        <button class="act" data-act="clearHist">清空</button>
      </div>`;
  }

  async function renderHistory() {
    let data;
    try { data = await api('/api/history'); } catch (err) { toast(err.message); return; }
    view.innerHTML = renderHistoryHTML(data.items);
    document.title = '观看历史 · 短剧';
    actions.clearHist = () => {
      if (!data.items.length) return;
      openSheet(`
        <div class="sheet-handle"></div>
        <h2>清空观看历史？</h2>
        <p class="sub">清空后将无法恢复观看进度</p>
        <div class="sheet-actions">
          <button class="cancel" data-act="closeOverlay">再想想</button>
          <button class="confirm danger" data-act="doClearHist">确认清空</button>
        </div>`);
      actions.doClearHist = async () => {
        try { await api('/api/history', { method: 'DELETE' }); } catch (err) { toast(err.message); return; }
        closeOverlay();
        toast('已清空观看历史');
        renderHistory();
      };
    };
    actions.delHist = async (node) => {
      const id = node.dataset.id;
      const row = node.closest('.h-row');
      const group = node.closest('.h-group');
      row?.remove();
      if (group && !group.querySelector('.h-row')) group.remove();
      await api(`/api/history/${id}`, { method: 'DELETE' }).catch(() => {});
      toast('已删除');
      const left = $$('.h-row').length;
      if (!left) renderHistory();
    };
  }

  /* ------------------------------------------------------ 全局动作 */
  function go(hash, replace = false) {
    if (replace) history.replaceState(null, '', hash);
    else location.hash = hash;
  }

  actions.back = () => {
    if (history.length > 1) {
      const before = location.hash;
      history.back();
      setTimeout(() => {
        if (location.hash === before) {
          go('#/home', true);
          route();
        }
      }, 400);
    } else {
      go('#/home', true);
      route();
    }
  };
  actions.closeOverlay = () => closeOverlay();
  actions.openDetail = (node) => {
    if (!node.dataset.id) return;
    const ep = node.dataset.ep;
    go(`#/detail/${node.dataset.id}${ep ? `?ep=${ep}` : ''}`);
  };
  actions.openPlay = (node) => {
    if (node.dataset.id) go(`#/play/${node.dataset.id}`);
  };
  actions.cat = (node) => {
    const cat = node.dataset.cat;
    if (!cat || cat === store.cat) return;
    // 真跳转：URL 变为 #/video?cat=xx，页面只显示该分类的剧集，返回键可回推荐
    go(`#/video?cat=${encodeURIComponent(cat)}`);
  };
  actions.useWord = (node) => {
    pushSearchHistory(node.dataset.word);
    const input = el('searchInput');
    if (input) {
      input.value = node.dataset.word;
      input.dispatchEvent(new Event('input'));
    }
  };
  actions.openResult = (node) => {
    if (node.dataset.q) pushSearchHistory(node.dataset.q);
    const href = node.getAttribute('href');
    if (href) go(href);
  };
  actions.clearSearchHistory = () => {
    store.searchHistory = [];
    saveSearchHistory();
    el('searchBody').innerHTML = searchSuggestHTML();
    toast('已清空搜索历史');
  };
  actions.goHistory = () => go('#/history');
  actions.goCollections = () => go('#/collections');
  actions.openAuth = (node) => openAuth(node.dataset.mode || 'login');
  actions.logout = () => logout();
  actions.clearCache = () => {
    store.searchHistory = [];
    saveSearchHistory();
    toast('缓存已清理');
  };
  actions.about = () => {
    openSheet(`
      <div class="sheet-handle"></div>
      <button class="sheet-close" data-act="closeOverlay">${I.close}</button>
      <h2>关于短剧</h2>
      <p class="sub">一个看短剧、发短剧的地方</p>
      <div class="pay-summary" style="margin-top:6px;display:block">
        <p style="margin:0 0 8px;font-size:12px;color:#55525a;line-height:1.9">
          刷剧 · 首页上下滑着看，一部接一部<br>
          找剧 · 按分类挑、搜剧名、看热播榜<br>
          看剧 · 一集一集滑，点赞收藏转发评论<br>
          追剧 · 历史、收藏、喜欢，随时接着看<br>
          发剧 · 自己传短剧，一集一集发，过审后大家能看<br>
          推荐 · 照你爱看的口味推剧
        </p>
      </div>
      <div class="sheet-actions">
        <button class="confirm" data-act="closeOverlay">好的</button>
      </div>`);
  };

  function actionRailHTML(d, ep) {
    return `<div class="action-rail" data-rail-id="${d.id}" data-ep="${ep || 1}">
      <button class="rail-btn ${d.liked ? 'on' : ''}" data-act="railLike" data-id="${d.id}" title="点赞" aria-label="点赞">
        <span class="rail-ico">${d.liked ? I.heartSolid : I.heart}</span>
        <span class="rail-num">${fmtNum(d.like_count || 0)}</span>
      </button>
      <button class="rail-btn ${d.fav ? 'on' : ''}" data-act="railFav" data-id="${d.id}" title="收藏" aria-label="收藏">
        <span class="rail-ico">${d.fav ? I.bookmarkSolid : I.bookmark}</span>
        <span class="rail-num">${fmtNum(d.fav_count || 0)}</span>
      </button>
      <button class="rail-btn" data-act="railShare" data-id="${d.id}" title="转发" aria-label="转发">
        <span class="rail-ico">${I.share}</span>
        <span class="rail-num">${fmtNum(d.share_count || 0)}</span>
      </button>
      <button class="rail-btn" data-act="railComment" data-id="${d.id}" data-ep="${ep || 1}" title="评论" aria-label="评论">
        <span class="rail-ico">${I.comment}</span>
        <span class="rail-num">${fmtNum(d.comment_count || 0)}</span>
      </button>
    </div>`;
  }

  function updateRail(d) {
    $$('.action-rail').forEach((rail) => {
      if (Number(rail.dataset.railId) === d.id) {
        rail.outerHTML = actionRailHTML(d, Number(rail.dataset.ep) || 1);
      }
    });
  }

  function updateDrama(id, patch) {
    [store.boot.dramas, store.boot.featured].forEach((list) => {
      const d = (list || []).find((x) => x.id === id);
      if (d) Object.assign(d, patch);
    });
  }

  async function toggleLike(id) {
    try {
      const r = await post('/api/like', { drama_id: id });
      updateDrama(id, { liked: r.liked, like_count: r.like_count });
      if (store.me) store.me.liked_count = r.liked_count;
      const d = store.boot.dramas.find((x) => x.id === id);
      if (d) updateRail(d);
      const detailBtn = el('likeBtn');
      if (detailBtn && Number(detailBtn.dataset.id) === id) {
        detailBtn.classList.toggle('on', r.liked);
        detailBtn.innerHTML = `${r.liked ? I.heartSolid : I.heart}<span id="likeCount">${fmtNum(r.like_count)}</span>`;
      }
      const meta = el('likeMeta');
      if (meta) meta.textContent = `${fmtNum(r.like_count)}人点赞`;
      toast(r.liked ? '已点赞' : '已取消点赞');
    } catch (err) {
      toast(err.message || '操作失败');
    }
  }

  async function toggleFav(id) {
    try {
      const r = await post('/api/favorite', { drama_id: id });
      updateDrama(id, { fav: r.fav, fav_count: r.fav_count });
      if (store.me) store.me.favorite_count = r.favorite_count;
      const d = store.boot.dramas.find((x) => x.id === id);
      if (d) updateRail(d);
      const detailBtn = el('favBtn');
      if (detailBtn && Number(detailBtn.dataset.id) === id) {
        detailBtn.classList.toggle('on', r.fav);
        detailBtn.innerHTML = `${r.fav ? I.bookmarkSolid : I.bookmark}<span>${r.fav ? '已收藏' : '收藏'}</span>`;
      }
      toast(r.fav ? '已收藏' : '已取消收藏');
    } catch (err) {
      toast(err.message || '操作失败');
    }
  }

  function listPageHTML(title, dramas, emptyTitle, emptyText, icon) {
    return `
      <div class="page page-list">
        <div class="subhead">
          <button class="icon-btn" data-act="back" style="background:#fff;color:#55525a;box-shadow:inset 0 0 0 1px rgba(23,23,27,.06)" aria-label="返回">${I.back}</button>
          <h1>${title}</h1>
          <span class="list-count">${dramas.length} 部</span>
        </div>
        ${dramas.length ? `<div class="grid" style="padding-top:12px">${dramas.map(cardHTML).join('')}</div>` : `
          <div class="empty">
            <div class="empty-art">${icon}</div>
            <h3>${emptyTitle}</h3>
            <p>${emptyText}<br>去首页或视频页看看吧</p>
            <a class="btn-ghost" href="#/home">去首页看看${I.chevR}</a>
          </div>`}
      </div>`;
  }

  async function renderCollections() {
    let data;
    try { data = await api('/api/favorites'); } catch (err) { toast(err.message || '加载失败'); return; }
    view.innerHTML = listPageHTML('我的收藏', data.dramas, '还没有收藏', '在详情或播放器点击「收藏」', I.bookmark);
    document.title = '我的收藏 · 短剧';
  }

  async function renderLikes() {
    let data;
    try { data = await api('/api/liked'); } catch (err) { toast(err.message || '加载失败'); return; }
    view.innerHTML = listPageHTML('我的喜欢', data.dramas, '还没有喜欢的短剧', '点赞过的短剧会出现在这里', I.heart);
    document.title = '我的喜欢 · 短剧';
  }

  async function shareDrama(d) {
    try {
      const r = await post('/api/share', { drama_id: d.id });
      d.share_count = r.share_count;
      updateRail(d);
    } catch { /* ignore */ }
    const url = `${location.origin}/?app=1#/play/${d.id}`;
    try {
      if (navigator.share) {
        await navigator.share({ title: d.title, text: `推荐你看《${d.title}》`, url });
      } else if (navigator.clipboard) {
        await navigator.clipboard.writeText(url);
        toast('链接已复制，去转发吧');
      } else {
        throw new Error('unsupported');
      }
    } catch {
      toast('分享已取消');
    }
  }

  function commentTime(ts) {
    const d = new Date(ts * 1000);
    return `${d.getMonth() + 1}月${d.getDate()}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function commentHTML(c) {
    return `<div class="comment-row">
      <img class="comment-avatar" src="/static/img/cat-logo.png" alt="">
      <div class="comment-body">
        <div class="comment-name"><b>${esc(c.nickname)}</b><span>${commentTime(c.created_at)}</span></div>
        <p class="comment-text">${esc(c.content)}</p>
      </div>
    </div>`;
  }

  async function openComments(d, ep) {
    openSheet(`
      <div class="sheet-handle"></div>
      <button class="sheet-close" data-act="closeOverlay">${I.close}</button>
      <div class="comment-sheet">
        <div class="comment-head">
          <h2>评论 <span id="commentCount">${fmtNum(d.comment_count || 0)}</span></h2>
          <p class="sub">《${esc(d.title)}》</p>
        </div>
        <div class="comment-list" id="commentList"><div class="comment-empty">加载中...</div></div>
        <div class="comment-compose">
          <img class="comment-avatar" src="/static/img/cat-logo.png" alt="">
          <input id="commentInput" maxlength="300" placeholder="说点什么...">
          <button id="commentSend" class="comment-send">发送</button>
        </div>
      </div>`);
    const list = el('commentList');
    const input = el('commentInput');
    const send = el('commentSend');
    const countEl = el('commentCount');
    const setCount = (n) => {
      d.comment_count = n;
      if (countEl) countEl.textContent = fmtNum(n);
      updateRail(d);
    };
    const load = async () => {
      const data = await api(`/api/comments?drama_id=${d.id}`);
      list.innerHTML = data.items.length
        ? data.items.map(commentHTML).join('')
        : '<div class="comment-empty">还没有评论，来抢沙发</div>';
      d.comment_count = data.count;
      if (countEl) countEl.textContent = fmtNum(data.count);
      updateRail(d);
    };
    const submit = async () => {
      const content = input.value.trim();
      if (!content) { toast('评论不能为空'); return; }
      send.disabled = true;
      try {
        const r = await post('/api/comments', { drama_id: d.id, episode: ep, content });
        input.value = '';
        const row = commentHTML(r.comment);
        if (list.querySelector('.comment-empty')) list.innerHTML = row;
        else list.insertAdjacentHTML('afterbegin', row);
        setCount(r.count);
        toast('评论已发布');
      } catch (err) {
        toast(err.message || '评论失败');
      } finally {
        send.disabled = false;
      }
    };
    send.addEventListener('click', submit);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); submit(); }
    });
    load().catch(() => { list.innerHTML = '<div class="comment-empty">评论加载失败</div>'; });
  }

  actions.fav = (node) => toggleFav(Number(node.dataset.id));
  actions.like = (node) => toggleLike(Number(node.dataset.id));
  actions.railFav = (node) => toggleFav(Number(node.dataset.id));
  actions.railLike = (node) => toggleLike(Number(node.dataset.id));
  actions.railShare = (node) => {
    const d = store.boot.dramas.find((x) => x.id === Number(node.dataset.id));
    if (d) shareDrama(d);
  };
  actions.railComment = (node) => {
    const d = store.boot.dramas.find((x) => x.id === Number(node.dataset.id));
    if (d) openComments(d, Number(node.dataset.ep) || 1);
  };

  actions.share = (node) => {
    const id = Number(node.dataset.id);
    const d = store.boot.dramas.find((x) => x.id === id);
    if (d) shareDrama(d);
  };

  /* ------------------------------------------------------ 发布作品（+ tab） */
  const WORK_STATUS = {
    pending: ['待审核', 'st-pending'],
    approved: ['已通过', 'st-approved'],
    rejected: ['未通过', 'st-rejected'],
  };

  function workRowHTML(w) {
    const [label, cls] = WORK_STATUS[w.status] || ['未知', ''];
    const eps = w.episodes || [];
    return `
      <div class="work-row">
        <img class="work-cover" src="${w.cover}" alt="">
        <div class="work-main">
          <h4>${esc(w.title)}</h4>
          <p>${w.tags.map(esc).join(' · ')} · 已传 ${eps.length} 集 / 上架 ${w.episode_count || 0} 集 · ${dayLabel(w.created_at)}</p>
          <span class="work-status ${cls}">${label}</span>
          <div class="work-eps">
            ${eps.map((e) => `<span class="we ${e.status}">第${e.episode}集·${e.status === 'approved' ? '已上架' : e.status === 'checking' ? '机审中' : e.status === 'pending' ? '审核中' : '未通过'}</span>`).join('')}
          </div>
        </div>
        <div class="work-actions">
          <button class="wa-btn" data-act="addEp" data-id="${w.id}">加一集</button>
          <button class="wa-btn primary" data-act="viewWork" data-id="${w.id}" data-status="${w.status}" data-drama="${w.drama_id}">查看</button>
        </div>
      </div>`;
  }

  function pubFormHTML() {
    const tags = (store.boot.categories || []).filter((c) => c !== '推荐');
    return `
      <div class="pub-form" id="pubForm">
        <h2>发布新作品</h2>
        <label class="pf-label">作品标题</label>
        <input class="auth-input" id="pfTitle" maxlength="60" placeholder="给作品起个名字（1-60 字）">
        <label class="pf-label">简介</label>
        <textarea class="auth-input pf-syn" id="pfSyn" maxlength="500" placeholder="写一段简介（最多 500 字）"></textarea>
        <label class="pf-label">选择标签（至少 1 个，最多 5 个）</label>
        <div class="pf-tags" id="pfTags">
          ${tags.map((t) => `<button class="chip" data-act="pfTag" data-tag="${esc(t)}">${esc(t)}</button>`).join('')}
        </div>
        <label class="pf-label">第一集视频（可选；创建后也可逐集添加）</label>
        <input class="pf-file" id="pfVideo" type="file" accept="video/mp4,video/quicktime,video/webm,.mp4,.mov,.m4v,.webm">
        <label class="pf-label">封面图（可选，不传自动生成）</label>
        <input class="pf-file" id="pfCover" type="file" accept="image/jpeg,image/png,image/webp">
        <div class="auth-err" id="pfErr"></div>
        <button class="btn-primary auth-go" id="pfSubmit" data-act="pfSubmit">提交审核</button>
        <p class="auth-note">提交后进入待审核，管理员通过后才会出现在视频页</p>
      </div>`;
  }

  function publishHTML(items) {
    const has = items.length > 0;
    return `
      <div class="page page-publish">
        <div class="subhead">
          <h1>发布作品</h1>
          <span class="list-count">${items.length} 个作品</span>
        </div>
        <button class="pub-card" data-act="openPubForm">
          <span class="pub-plus">+</span>
          <span class="pub-text">${has ? '继续发布你的下一个作品' : '发布你的第一个作品'}</span>
        </button>
        <div id="pubFormHost"></div>
        ${has ? `
        <section class="vsec">
          <div class="vsec-head"><h2>我发布的作品</h2></div>
          ${items.map(workRowHTML).join('')}
        </section>` : ''}
        <div style="height:26px"></div>
      </div>`;
  }

  async function renderPublish() {
    if (!store.me) {
      view.innerHTML = `
        <div class="page page-publish">
          <div class="subhead"><h1>发布作品</h1></div>
          <div class="empty">
            <div class="empty-art">${I.film}</div>
            <h3>登录后发布你的作品</h3>
            <p>上传视频、选择标签、写简介<br>审核通过后全站可见</p>
            <button class="btn-ghost" data-act="openAuth" data-mode="login">去登录${I.chevR}</button>
          </div>
        </div>`;
      document.title = '发布 · 短剧';
      return;
    }
    let items = [];
    try {
      items = (await api('/api/works/mine')).items;
    } catch (err) { toast(err.message); return; }
    view.innerHTML = publishHTML(items);
    document.title = '发布 · 短剧';
  }

  async function renderMyWorks() {
    if (!store.me) { openAuth('login'); return; }
    let items = [];
    try {
      items = (await api('/api/works/mine')).items;
    } catch (err) { toast(err.message); return; }
    view.innerHTML = `
      <div class="page page-list">
        <div class="subhead">
          <button class="icon-btn" data-act="back" style="background:#fff;color:#55525a;box-shadow:inset 0 0 0 1px rgba(23,23,27,.06)" aria-label="返回">${I.back}</button>
          <h1>我发布的视频</h1>
          <span class="list-count">${items.length} 个</span>
        </div>
        ${items.length ? `<div class="work-list">${items.map(workRowHTML).join('')}</div>` : `
          <div class="empty">
            <div class="empty-art">${I.film}</div>
            <h3>还没有发布过作品</h3>
            <p>去「发布」tab 上传你的第一个视频</p>
            <a class="btn-ghost" href="#/publish">去发布${I.chevR}</a>
          </div>`}
        <div style="height:26px"></div>
      </div>`;
    document.title = '我发布的视频 · 短剧';
  }

  actions.openPubForm = () => {
    const host = el('pubFormHost');
    if (!host) return;
    if (el('pubForm')) { el('pubForm').scrollIntoView({ behavior: 'smooth' }); return; }
    host.innerHTML = pubFormHTML();
    el('pubForm').scrollIntoView({ behavior: 'smooth' });
  };
  actions.pfTag = (node) => {
    const on = node.classList.toggle('active');
    const sel = $$('#pfTags .chip.active');
    if (on && sel.length > 5) { node.classList.remove('active'); toast('最多选 5 个标签'); }
  };
  actions.pfSubmit = async () => {
    const err = el('pfErr');
    const btn = el('pfSubmit');
    const title = el('pfTitle').value.trim();
    const synopsis = el('pfSyn').value.trim();
    const tags = $$('#pfTags .chip.active').map((c) => c.dataset.tag);
    const video = el('pfVideo').files[0];
    const cover = el('pfCover').files[0];
    if (!title) { err.textContent = '请填写标题'; return; }
    if (!tags.length) { err.textContent = '请至少选择 1 个标签'; return; }
    const fd = new FormData();
    fd.append('title', title);
    fd.append('synopsis', synopsis);
    fd.append('tags', JSON.stringify(tags));
    fd.append('video', video);
    if (cover) fd.append('cover', cover);
    btn.disabled = true;
    btn.textContent = '上传中…';
    err.textContent = '';
    try {
      const headers = {};
      const token = getToken();
      if (token) headers.Authorization = `Bearer ${token}`;
      const res = await fetch('/api/works', { method: 'POST', headers, body: fd });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error((data && data.error) || `上传失败 (${res.status})`);
      toast('已提交，自动机审中');
      await renderPublish();
    } catch (e2) {
      err.textContent = e2.message || '上传失败';
      btn.disabled = false;
      btn.textContent = '提交审核';
    }
  };
  actions.addEp = (node) => {
    const id = Number(node.dataset.id);
    openSheet(`
      <div class="sheet-handle"></div>
      <button class="sheet-close" data-act="closeOverlay">${I.close}</button>
      <h2>添加新一集</h2>
      <p class="sub">自动编号为下一集 · 审核通过后上架</p>
      <input class="pf-file" id="epFile" type="file" accept="video/mp4,video/quicktime,video/webm,.mp4,.mov,.m4v,.webm">
      <div class="auth-err" id="epErr"></div>
      <button class="btn-primary auth-go" id="epGo" data-act="epSubmit" data-id="${id}">上传本集</button>`);
  };
  actions.epSubmit = async (node) => {
    const id = Number(node.dataset.id);
    const err = el('epErr');
    const btn = el('epGo');
    const file = el('epFile').files[0];
    if (!file) { err.textContent = '请选择本集视频'; return; }
    const fd = new FormData();
    fd.append('video', file);
    btn.disabled = true;
    btn.textContent = '上传中…';
    try {
      const headers = {};
      const token = getToken();
      if (token) headers.Authorization = `Bearer ${token}`;
      const res = await fetch(`/api/works/${id}/episodes`, { method: 'POST', headers, body: fd });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error((data && data.error) || `上传失败 (${res.status})`);
      closeOverlay();
      toast(`第 ${data.episode.episode} 集已提交，自动机审中`);
      if (location.hash.startsWith('#/myworks')) await renderMyWorks();
      else await renderPublish();
    } catch (e2) {
      err.textContent = e2.message || '上传失败';
      btn.disabled = false;
      btn.textContent = '上传本集';
    }
  };
  actions.viewWork = async (node) => {
    const id = Number(node.dataset.id);
    const status = node.dataset.status;
    if (status === 'approved') { go(`#/play/${node.dataset.drama}`); return; }
    try {
      const data = await api(`/api/work/${id}`);
      const w = data.work;
      const [label] = WORK_STATUS[w.status] || ['未知'];
      const src = (w.episodes && w.episodes[0] && w.episodes[0].video) || w.video;
      openOverlay(`
        <div class="modal work-preview">
          <button class="sheet-close" data-act="closeOverlay">${I.close}</button>
          <h2>${esc(w.title)}</h2>
          <p class="m-sub">状态：${label} · 仅作者可预览</p>
          <video class="wp-video" src="${src}" controls playsinline></video>
          <button class="btn-primary" data-act="closeOverlay">关闭</button>
        </div>`, 'center');
    } catch (e2) { toast(e2.message); }
  };

  /* ------------------------------------------------------ 路由 */
  function parseHash() {
    const raw = location.hash.replace(/^#/, '') || '/home';
    const [path, qs] = raw.split('?');
    return { raw, path, params: new URLSearchParams(qs || '') };
  }

  let currentRaw = '';

  async function route() {
    const { raw, path, params } = parseHash();
    if (raw === currentRaw && view.dataset.rendered === '1') return;
    currentRaw = raw;
    runCleanup();
    closeOverlay();

    const parts = path.split('/').filter(Boolean);
    const page = parts[0] || 'home';
    view.dataset.rendered = '1';
    view.scrollTop = 0;
    const isDark = page === 'home' || page === 'play' || page === 'detail';
    const feedMode = page === 'home' || page === 'play';
    view.classList.toggle('video-mode', isDark);
    view.classList.toggle('feed-mode', feedMode);

    if (page === 'home') {
      showTabbar('home');
      tabbar.classList.add('dark');
      renderHomeFeed();
    } else if (page === 'video') {
      if (parts[1]) {
        const target = `#/play/${parts[1]}?ep=${params.get('ep') || 1}`;
        history.replaceState(null, '', target);
        currentRaw = target;
        hideTabbar();
        tabbar.classList.remove('dark');
        view.classList.add('video-mode', 'feed-mode');
        renderPlay(parts[1], params.get('ep'));
        return;
      }
      showTabbar('video');
      tabbar.classList.remove('dark');
      const catParam = params.get('cat');
      store.cat = catParam && store.boot.categories.includes(catParam) ? catParam : '推荐';
      renderBrowse();
    } else if (page === 'play') {
      hideTabbar();
      tabbar.classList.remove('dark');
      renderPlay(parts[1], params.get('ep'));
    } else if (page === 'detail') {
      hideTabbar();
      tabbar.classList.remove('dark');
      await renderDetail(parts[1], params.get('ep'));
    } else if (page === 'mine') {
      showTabbar('mine');
      tabbar.classList.remove('dark');
      await renderMine();
    } else if (page === 'publish') {
      showTabbar('publish');
      tabbar.classList.remove('dark');
      await renderPublish();
    } else if (page === 'myworks') {
      hideTabbar();
      tabbar.classList.remove('dark');
      await renderMyWorks();
    } else if (page === 'search') {
      hideTabbar();
      tabbar.classList.remove('dark');
      renderSearch(params.get('q') || '');
    } else if (page === 'history') {
      hideTabbar();
      tabbar.classList.remove('dark');
      await renderHistory();
    } else if (page === 'collections') {
      hideTabbar();
      tabbar.classList.remove('dark');
      await renderCollections();
    } else if (page === 'likes') {
      hideTabbar();
      tabbar.classList.remove('dark');
      await renderLikes();
    } else {
      go('#/home', true);
      currentRaw = '#/home';
      showTabbar('home');
      tabbar.classList.add('dark');
      view.classList.add('video-mode', 'feed-mode');
      renderHomeFeed();
    }
  }

  window.addEventListener('hashchange', route);

  /* ------------------------------------------------------ 启动 */
  function bootSplash() {
    view.innerHTML = `
      <div class="boot">
        <div class="boot-logo"><img src="/static/img/cat-logo.png" alt=""></div>
        <div class="boot-name">短剧</div>
        <div class="boot-slogan">全剧集 · 免费看</div>
      </div>`;
  }

  async function boot() {
    bootSplash();
    try {
      store.boot = await api('/api/bootstrap');
      store.me = store.boot.me;
      store.searchHistory = loadSearchHistory();
      if (!location.hash) history.replaceState(null, '', '#/home');
      await route();
    } catch (err) {
      view.innerHTML = `
        <div class="empty" style="padding-top:120px">
          <div class="empty-art">${I.info}</div>
          <h3>服务连接失败</h3>
          <p>${esc(err.message)}<br>请确认 Python 服务已启动</p>
          <button class="btn-ghost" data-act="reload">重试</button>
        </div>`;
      actions.reload = () => location.reload();
    }
  }

  document.addEventListener('click', (e) => {
    const node = e.target.closest('[data-act]');
    if (!node) return;
    const fn = actions[node.dataset.act];
    if (!fn) return;
    e.preventDefault();
    fn(node, e);
  });

  // 图片懒加载失败时避免破图
  document.addEventListener('error', (e) => {
    const t = e.target;
    if (t && t.tagName === 'IMG') t.style.visibility = 'hidden';
  }, true);

  boot();
})();