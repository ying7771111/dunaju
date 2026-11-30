/* 短剧后台 · 管理端逻辑 */
(() => {
  'use strict';
  const $ = (s) => document.querySelector(s);
  const TKEY = 'hg_admin_token';
  const getToken = () => { try { return localStorage.getItem(TKEY) || ''; } catch { return ''; } };
  const setToken = (t) => { try { t ? localStorage.setItem(TKEY, t) : localStorage.removeItem(TKEY); } catch { /* ignore */ } };
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
  const fmtTime = (ts) => {
    const d = new Date(ts * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  };

  let page = 'stats';
  let workFilter = 'pending';
  let commentFilter = 'pending';
  let mode = 'login';

  function setMode(m) {
    mode = m;
    $('#tabLogin').classList.toggle('on', m === 'login');
    $('#tabReg').classList.toggle('on', m === 'register');
    $('#lgCdk').hidden = m !== 'register';
    $('#lgBtn').textContent = m === 'login' ? '登录' : '注册并进入后台';
    $('#lgErr').textContent = '';
  }

  async function api(url, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    const t = getToken();
    if (t) headers.Authorization = `Bearer ${t}`;
    const res = await fetch(url, { ...opts, headers });
    const data = await res.json().catch(() => null);
    if (res.status === 401 || res.status === 403) {
      showLogin(data && data.error);
      throw new Error((data && data.error) || '需要管理员登录');
    }
    if (!res.ok) throw new Error((data && data.error) || `请求失败 (${res.status})`);
    return data;
  }
  const post = (url, body) => api(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });

  function showLogin(msg) {
    $('#app').hidden = true;
    $('#login').hidden = false;
    if (msg) $('#lgErr').textContent = msg;
  }
  function showApp() {
    $('#login').hidden = true;
    $('#app').hidden = false;
  }

  /* ---------------- 数据看板 ---------------- */
  function barsHTML(values, labels, hot) {
    const max = Math.max(...values, 1);
    return `<div class="bars">${values.map((v, i) => `
      <div class="bar ${hot && v === max && v > 0 ? 'hot' : ''}">
        <i style="height:${Math.round((v / max) * 100)}%" title="${v}"></i>
        <span>${labels[i]}</span>
      </div>`).join('')}</div>`;
  }
  function dayLabels() {
    const out = [];
    for (let i = 6; i >= 0; i--) {
      const d = new Date(Date.now() - i * 86400000);
      out.push(`${d.getMonth() + 1}-${String(d.getDate()).padStart(2, '0')}`);
    }
    return out;
  }
  async function renderStats() {
    const s = await api('/api/admin/stats');
    const labels = dayLabels();
    $('#body').innerHTML = `
      <div class="cards">
        <div class="card"><div class="k">总用户</div><div class="v">${s.users}</div></div>
        <div class="card"><div class="k">机审中（集）</div><div class="v blue">${s.works_checking || 0}</div></div>
        <div class="card"><div class="k">待审核视频（集）</div><div class="v orange">${s.works_pending}</div></div>
        <div class="card"><div class="k">已通过视频（集）</div><div class="v green">${s.works_approved}</div></div>
        <div class="card"><div class="k">未通过视频（集）</div><div class="v red">${s.works_rejected}</div></div>
        <div class="card"><div class="k">待处理评论</div><div class="v orange">${s.comments_pending}</div></div>
        <div class="card"><div class="k">已处理评论</div><div class="v green">${s.comments_approved}</div></div>
        <div class="card"><div class="k">累计播放</div><div class="v blue">${s.plays_total}</div></div>
      </div>
      <div class="panel"><h2>播放次数趋势（近 7 天）</h2>${barsHTML(s.plays_trend, labels, true)}</div>
      <div class="panel"><h2>内容概览</h2>
        <p style="color:#8a9099;font-size:12.5px">上架内容 ${s.dramas} 部（含审核通过的用户作品）· 作品审核通过后自动进入前台视频流与推荐池</p>
      </div>`;
  }

  /* ---------------- 视频审核（按集） ---------------- */
  const WSTATUS = { pending: ['待审核', 'pending'], approved: ['已通过', 'approved'], rejected: ['未通过', 'rejected'] };
  function openPreview(src, title) {
    closePreview();
    const wrap = document.createElement('div');
    wrap.className = 'vwrap';
    wrap.id = 'vwrap';
    wrap.innerHTML = `<div class="vbox"><h3>${esc(title)}</h3><video src="${src}" controls autoplay></video><button class="op del vclose">关闭</button></div>`;
    wrap.addEventListener('click', (e) => {
      if (e.target === wrap || e.target.closest('.vclose')) closePreview();
    });
    document.body.appendChild(wrap);
  }
  function closePreview() {
    const w = document.querySelector('#vwrap');
    if (w) { const v = w.querySelector('video'); if (v) v.pause(); w.remove(); }
  }
  async function renderWorks() {
    const data = await api(`/api/admin/works?status=${workFilter}`);
    $('#body').innerHTML = `
      <div class="filters">
        ${[['checking', '机审中'], ['pending', '待审核'], ['approved', '已通过'], ['rejected', '未通过'], ['all', '全部']].map(([k, label]) =>
          `<button class="fbtn ${workFilter === k ? 'on' : ''}" data-act="wfilter" data-k="${k}">${label}</button>`).join('')}
      </div>
      <div class="panel">
        ${data.items.length ? data.items.map((w) => `
          <div class="wblock">
            <div class="row" style="border-bottom:0">
              <img src="${w.cover}" alt="">
              <div class="info">
                <h3>${esc(w.title)}</h3>
                <p>作者：${esc(w.author)} · ${w.tags.map(esc).join(' / ')} · 已上架 ${w.episode_count} 集</p>
                <p class="syn">${esc(w.synopsis)}</p>
              </div>
            </div>
            ${w.episodes.map((e) => `
              <div class="row eprow">
                <div class="info"><h3>第 ${e.episode} 集</h3><p>上传于 ${fmtTime(e.created_at)}</p>
                  ${e.safety_note ? `<p class="safety-note">机审：${esc(e.safety_note)}</p>` : ''}</div>
                <div class="ops">
                  <button class="op ok" data-act="wplay" data-src="${e.video}" data-title="${esc(w.title)} 第${e.episode}集">观看</button>
                  ${e.status === 'pending' ? `
                    <button class="op ok" data-act="wreview" data-id="${e.id}" data-action="approve">通过</button>
                    <button class="op no" data-act="wreview" data-id="${e.id}" data-action="reject">拒绝</button>`
                    : e.status === 'checking' ? `<span class="badge checking">机审中</span>`
                    : `<span class="badge ${e.status}">${e.status === 'approved' ? '已通过' : '未通过'}</span>`}
                </div>
              </div>`).join('')}
          </div>`).join('') : '<div class="empty">该状态下暂无视频</div>'}
      </div>`;
  }

  /* ---------------- 评论审核 ---------------- */
  async function renderComments() {
    const data = await api(`/api/admin/comments?status=${commentFilter}`);
    $('#body').innerHTML = `
      <div class="filters">
        ${[['pending', '未处理'], ['approved', '已通过'], ['all', '全部']].map(([k, label]) =>
          `<button class="fbtn ${commentFilter === k ? 'on' : ''}" data-act="cfilter" data-k="${k}">${label}</button>`).join('')}
      </div>
      <div class="panel">
        ${data.items.length ? data.items.map((c) => `
          <div class="row">
            <div class="info">
              <h3>《${esc(c.drama_title)}》 第${c.episode}集 · ${esc(c.nickname)}</h3>
              <p>${fmtTime(c.created_at)}</p>
              <div class="quote">${esc(c.content)}</div>
            </div>
            ${c.review_status === 'pending' ? `
            <div class="ops">
              <button class="op ok" data-act="creview" data-id="${c.id}" data-action="approve">通过</button>
              <button class="op del" data-act="creview" data-id="${c.id}" data-action="delete">删除</button>
            </div>` : `<span class="badge approved">已通过</span>`}
          </div>`).join('') : '<div class="empty">该状态下暂无评论</div>'}
      </div>`;
  }

  /* ---------------- CDK 管理 ---------------- */
  async function renderCdks() {
    const data = await api('/api/admin/cdks');
    $('#body').innerHTML = `
      <div class="panel">
        <h2>可用 CDK（${data.items.length} 个）· 11 位随机码，注册用掉即删除并自动补一个</h2>
        <div class="filters">
          <button class="fbtn on" data-act="cdkgen">生成一批（10 个）</button>
        </div>
        ${data.items.length ? data.items.map((c) => `
          <div class="row">
            <div class="info"><h3 style="font-family:Consolas,monospace;letter-spacing:2px">${esc(c.code)}</h3>
            <p>生成于 ${fmtTime(c.created_at)}</p></div>
            <div class="ops">
              <button class="op ok" data-act="cdkcopy" data-code="${esc(c.code)}">复制</button>
              <button class="op del" data-act="cdkdel" data-code="${esc(c.code)}">作废</button>
            </div>
          </div>`).join('') : '<div class="empty">暂无可用 CDK，点上方生成</div>'}
      </div>`;
  }

  /* ---------------- 评论规则（敏感词） ---------------- */
  async function renderCrules() {
    const r = await api('/api/admin/comment-rules');
    $('#body').innerHTML = `
      <div class="panel">
        <h2>敏感词 / 禁词过滤</h2>
        <div class="filters">
          <button class="fbtn ${r.mode === 'reject' ? 'on' : ''}" data-act="crmode" data-k="reject">命中即拒发</button>
          <button class="fbtn ${r.mode === 'replace' ? 'on' : ''}" data-act="crmode" data-k="replace">命中替换为 *</button>
        </div>
        <p style="color:#8a9099;font-size:12px;margin-bottom:10px">每行一个词（不区分大小写，最多 500 个）；保存后立即对新评论生效</p>
        <textarea id="crWords" style="width:100%;height:220px;border:1px solid #e3e6eb;border-radius:10px;padding:12px;font:13px/1.7 Consolas,monospace;outline:none">${esc(r.words.join('\n'))}</textarea>
        <div class="filters" style="margin-top:12px">
          <button class="fbtn on" data-act="crsave">保存规则（当前 ${r.words.length} 词）</button>
        </div>
      </div>`;
    window.__crMode = r.mode;
  }

  /* ---------------- 视频违规词库 ---------------- */
  async function renderVwords() {
    const data = await api('/api/admin/video-words');
    $('#body').innerHTML = `
      <div class="panel">
        <h2>视频违规词库（${data.items.length} 词）</h2>
        <p style="color:#8a9099;font-size:12px;margin-bottom:10px">上传视频机审时，简介与 OCR 字幕命中任一词即自动判为「未通过」。每行一个词，不区分大小写。</p>
        <textarea id="vwInput" placeholder="输入违规词，每行一个" style="width:100%;height:120px;border:1px solid #e3e6eb;border-radius:10px;padding:12px;font:13px/1.7 Consolas,monospace;outline:none"></textarea>
        <div class="filters" style="margin-top:12px">
          <button class="fbtn on" data-act="vwadd">添加词条</button>
        </div>
      </div>
      <div class="panel">
        ${data.items.length ? data.items.map((w) => `
          <div class="row">
            <div class="info"><h3 style="font-family:Consolas,monospace">${esc(w.word)}</h3><p>添加于 ${fmtTime(w.created_at)}</p></div>
            <div class="ops"><button class="op del" data-act="vwdel" data-id="${w.id}">删除</button></div>
          </div>`).join('') : '<div class="empty">词库为空，添加后机审才会做违规词匹配</div>'}
      </div>`;
  }

  const RENDER = { stats: renderStats, works: renderWorks, vwords: renderVwords, comments: renderComments, cdks: renderCdks, crules: renderCrules };
  const TITLES = { stats: '数据看板', works: '视频审核', vwords: '视频违规词库', comments: '评论审核', cdks: 'CDK 管理', crules: '评论规则' };
  async function render() {
    $('#pageTitle').textContent = TITLES[page];
    document.querySelectorAll('.nav').forEach((n) => n.classList.toggle('on', n.dataset.page === page));
    try {
      await RENDER[page]();
    } catch (e) {
      if ($('#app').hidden) return;
      $('#body').innerHTML = `<div class="empty">${esc(e.message)}</div>`;
    }
  }

  document.addEventListener('click', async (e) => {
    const nav = e.target.closest('.nav');
    if (nav) { page = nav.dataset.page; render(); return; }
    const node = e.target.closest('[data-act]');
    if (!node) return;
    const act = node.dataset.act;
    try {
      if (act === 'wfilter') { workFilter = node.dataset.k; render(); }
      else if (act === 'cfilter') { commentFilter = node.dataset.k; render(); }
      else if (act === 'wreview') {
        await post('/api/admin/episodes/review', { id: Number(node.dataset.id), action: node.dataset.action });
        render();
      } else if (act === 'wplay') {
        openPreview(node.dataset.src, node.dataset.title);
      } else if (act === 'creview') {
        if (node.dataset.action === 'delete' && !confirm('删除后该评论将从作品和审核队列中移除，确认？')) return;
        await post('/api/admin/comments/review', { id: Number(node.dataset.id), action: node.dataset.action });
        render();
      } else if (act === 'cdkgen') {
        await post('/api/admin/cdks/generate', {});
        render();
      } else if (act === 'cdkdel') {
        if (!confirm('作废该 CDK？')) return;
        await post('/api/admin/cdks/delete', { code: node.dataset.code });
        render();
      } else if (act === 'cdkcopy') {
        try {
          await navigator.clipboard.writeText(node.dataset.code);
          node.textContent = '已复制';
          setTimeout(() => { node.textContent = '复制'; }, 1200);
        } catch { prompt('复制此 CDK：', node.dataset.code); }
      } else if (act === 'crmode') {
        window.__crMode = node.dataset.k;
        document.querySelectorAll('[data-act="crmode"]').forEach((b) => b.classList.toggle('on', b.dataset.k === window.__crMode));
      } else if (act === 'crsave') {
        const words = document.querySelector('#crWords').value.split('\n');
        const r = await post('/api/admin/comment-rules', { mode: window.__crMode || 'reject', words });
        alert(`已保存：${r.count} 个词，模式 ${r.mode === 'reject' ? '拒发' : '替换'}`);
        render();
      } else if (act === 'vwadd') {
        const words = document.querySelector('#vwInput').value.split('\n');
        const r = await post('/api/admin/video-words', { words });
        alert(`已添加 ${r.added.length} 个词${r.duplicate ? `，${r.duplicate} 个重复跳过` : ''}`);
        render();
      } else if (act === 'vwdel') {
        if (!confirm('删除该违规词？')) return;
        await post('/api/admin/video-words/delete', { id: Number(node.dataset.id) });
        render();
      }
    } catch (err) { alert(err.message); }
  });

  $('#refresh').addEventListener('click', render);
  $('#logout').addEventListener('click', () => { setToken(''); showLogin(); });
  // 任何未捕获脚本错误都显示出来，避免"点了没反应"无从排查
  window.addEventListener('error', (e) => {
    const el = $('#lgErr');
    if (el && !$('#login').hidden) el.textContent = '脚本错误: ' + (e.message || '未知');
  });
  $('#lgBtn').addEventListener('click', async () => {
    const btn = $('#lgBtn');
    btn.disabled = true;
    btn.textContent = '登录中…';
    $('#lgErr').textContent = '';
    try {
      const username = $('#lgUser').value.trim();
      const password = $('#lgPass').value;
      if (!username || !password) throw new Error('请输入账号和密码');
      const payload = { username, password };
      if (mode === 'register') payload.cdk = $('#lgCdk').value.trim();
      const r = await fetch(mode === 'login' ? '/api/login' : '/api/admin/register', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }).then((res) => res.json());
      if (!r.token) throw new Error(r.error || '登录失败');
      setToken(r.token);
      await api('/api/admin/stats'); // 校验管理员身份
      $('#adminName').textContent = r.me.nickname;
      showApp();
      render();
    } catch (e) {
      setToken('');
      $('#lgErr').textContent = e.message || '登录失败';
    } finally {
      btn.disabled = false;
      btn.textContent = '登录';
    }
  });
  [$('#lgUser'), $('#lgPass'), $('#lgCdk')].forEach((inp) => inp.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') $('#lgBtn').click();
  }));
  $('#tabLogin').addEventListener('click', () => setMode('login'));
  $('#tabReg').addEventListener('click', () => setMode('register'));

  if (getToken()) {
    showApp();
    render();
  } else {
    showLogin();
  }
})();
