/* 两端 · 前端。全部数据来自 /api，实时靠一条 SSE。 */
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const TYPE = {bug:'缺陷', feature:'功能', chore:'杂项'};
const STATUS = {confirm:['待你确认','attn'], running:['执行中','run'], review:['待你验收','attn'], accepted:['已接受','ok'], cancelled:['已取消','plain']};
const COLS = [['confirm','待你确认','AI 转写好了，等你点头'], ['running','执行中','不用看 · 出结果再叫你'], ['review','待你验收','过程证据已过 · 看结果'], ['accepted','已接受','本周闭环']];
const EV = {
  'project.created':'建项目','project.updated':'改项目','project.archived':'归档项目','project.restored':'恢复项目','project.purged':'彻底删除',
  'doc.created':'建文档','doc.updated':'改文档','doc.deleted':'删文档','token.issued':'发 Token','token.revoked':'撤销 Token',
  'rule.created':'加规则','rule.updated':'改规则','intent.created':'丢现象','intent.proposed':'转写意图','intent.edited':'改意图',
  'intent.confirmed':'确认意图','task.planned':'拆任务','task.updated':'更新任务','question.asked':'提问','question.answered':'回答',
  'intent.submitted':'提交结果','intent.rejected':'打回','intent.accepted':'验收通过','intent.cancelled':'取消',
};
const KIND = {overview:'概况', config:'配置', api:'API', contract:'契约', convention:'约定', decision:'决策', experiment:'方案尝试'};

const S = { key: localStorage.getItem('ld_key') || '', projects: [], items: [], view: 'board', project: '', q: '',
  drawer: null, expanded: null, files: [], streamTimer: null, pending: 0 };

/* ---------- 基础 ---------- */
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove('show'), 2200); }
async function api(path, opts = {}) {
  const json = typeof opts.body === 'string';
  const r = await fetch(path, { ...opts, headers: { 'Authorization': 'Bearer ' + S.key, ...(json ? { 'Content-Type': 'application/json' } : {}), ...(opts.headers || {}) } });
  if (r.status === 401) { showUnlock(); throw new Error('unauthorized'); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.ok === false) { const msg = j?.error?.message || r.statusText; toast(msg); throw new Error(j?.error?.code || msg); }
  return j;
}
const rel = iso => {
  if (!iso) return '';
  const d = (Date.now() - new Date(iso).getTime()) / 1000;
  if (d < 60) return '刚刚'; if (d < 3600) return Math.floor(d / 60) + ' 分钟前'; if (d < 86400) return Math.floor(d / 3600) + ' 小时前';
  const t = new Date(iso); return `${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')} ${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`;
};
const dur = s => { if (s == null) return '—'; const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60); return h ? `${h}h ${m}m` : `${m}m`; };
const pct = v => v == null ? '—' : Math.round(v * 100) + '%';
/* 极简 Markdown：先转义再拼标签，内容里带不进 HTML。标题、列表、表格、代码块按块识别，其余按段落；
   段内单换行也换行，直接粘贴的纯文本不会被并成一段。 */
function mdInline(s) {
  const stash = [];
  const keep = html => { stash.push(html); return '\x00' + (stash.length - 1) + '\x00'; };
  const link = u => '<a href="' + u + '" target="_blank" rel="noopener noreferrer">' + u + '</a>';
  s = s.replace(/`([^`\n]+)`/g, (_, c) => keep('<code>' + c + '</code>'));
  s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)\n]+)\)/g, (_, t, u) => keep('<a href="' + u + '" target="_blank" rel="noopener noreferrer">' + t + '</a>'));
  s = s.replace(/https?:\/\/[^\s<）)，。；、]+/g, u => { const m = u.match(/^(.*?)([.,;:!?]*)$/); return keep(link(m[1])) + m[2]; });
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
  return s.replace(/\x00(\d+)\x00/g, (_, n) => stash[n]);
}
function md(text) { return mdBlocks(esc(text || '').replace(/\r\n?/g, '\n').split('\n')); }
/* mdBlocks 处理的是已转义的行；引用里的内容递归调用它，所以不会重复转义 */
function mdBlocks(L) {
  const is = {
    h: l => /^#{1,6}\s+\S/.test(l),
    ul: l => /^\s*[-*+]\s+\S/.test(l),
    ol: l => /^\s*\d{1,3}[.)]\s+\S/.test(l),
    row: l => /^\s*\|.*\|\s*$/.test(l),
    sep: l => /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(l),
    hr: l => /^\s*([-*_])(\s*\1){2,}\s*$/.test(l),
    fence: l => /^\s*```[\w-]*\s*$/.test(l),
    quote: l => /^ {0,3}&gt; ?/.test(l),                                   // 行首的 > 已被转义成 &gt;
  };
  const tableAt = i => is.row(L[i]) && i + 1 < L.length && is.sep(L[i + 1]);
  const cell = r => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => mdInline(c.trim()));
  /* 列表按缩进分层：比上一层缩进更深的，挂到上一项下面；同一层换了类型（如 - 换成 1.），另起一个列表 */
  const nest = items => {
    const roots = []; const stack = [{ind: items[0].ind, lists: roots}];
    for (const it of items) {
      while (stack.length > 1 && it.ind < stack[stack.length - 1].ind) stack.pop();
      let top = stack[stack.length - 1];
      if (it.ind > top.ind) {
        const host = top.lists[top.lists.length - 1]; const last = host && host.items[host.items.length - 1];
        if (last) { if (!last.subs) last.subs = []; stack.push({ind: it.ind, lists: last.subs}); top = stack[stack.length - 1]; }
      }
      let list = top.lists[top.lists.length - 1];
      if (!list || list.tag !== it.tag) { list = {tag: it.tag, items: []}; top.lists.push(list); }
      list.items.push({t: it.t});
    }
    return roots;
  };
  const renderLists = lists => lists.map(n => `<${n.tag}>` + n.items.map(it => `<li>${mdInline(it.t)}${it.subs ? renderLists(it.subs) : ''}</li>`).join('') + `</${n.tag}>`).join('');
  const out = [];
  for (let i = 0; i < L.length;) {
    const l = L[i];
    if (!l.trim()) { i++; continue; }
    if (is.fence(l)) { const buf = []; i++; while (i < L.length && !is.fence(L[i])) buf.push(L[i++]); i++; out.push('<pre><code>' + buf.join('\n') + '</code></pre>'); continue; }
    if (is.h(l)) { const n = Math.min(6, l.match(/^#+/)[0].length + 2); out.push(`<h${n}>${mdInline(l.replace(/^#+\s+/, ''))}</h${n}>`); i++; continue; }
    if (is.hr(l)) { out.push('<hr>'); i++; continue; }
    if (is.quote(l)) { const buf = []; while (i < L.length && is.quote(L[i])) buf.push(L[i++].replace(/^ {0,3}&gt; ?/, '')); out.push('<blockquote>' + mdBlocks(buf) + '</blockquote>'); continue; }
    if (tableAt(i)) {
      const head = cell(l); i += 2; const rows = [];
      while (i < L.length && is.row(L[i])) rows.push(cell(L[i++]));
      out.push('<div class="tbl"><table><thead><tr>' + head.map(c => '<th>' + c + '</th>').join('') + '</tr></thead><tbody>' + rows.map(r => '<tr>' + head.map((_, k) => '<td>' + (r[k] || '') + '</td>').join('') + '</tr>').join('') + '</tbody></table></div>');
      continue;
    }
    if (is.ul(l) || is.ol(l)) {
      const items = [];
      while (i < L.length && (is.ul(L[i]) || is.ol(L[i]))) {
        const raw = L[i++]; const ordered = is.ol(raw);
        items.push({ind: raw.match(/^\s*/)[0].replace(/\t/g, '    ').length, tag: ordered ? 'ol' : 'ul',
                    t: raw.replace(ordered ? /^\s*\d{1,3}[.)]\s+/ : /^\s*[-*+]\s+/, '').replace(/^\[ \]\s*/, '☐ ').replace(/^\[[xX]\]\s*/, '☑ ')});
      }
      out.push(renderLists(nest(items)));
      continue;
    }
    const buf = [];
    while (i < L.length && L[i].trim() && !is.h(L[i]) && !is.ul(L[i]) && !is.ol(L[i]) && !is.hr(L[i]) && !is.fence(L[i]) && !is.quote(L[i]) && !tableAt(i)) buf.push(L[i++]);
    out.push('<p>' + buf.map(mdInline).join('<br>') + '</p>');
  }
  return out.join('');
}
/* 看板卡片上的两行预览：去掉 Markdown 标记，只留文字；小标题和下一行并成「标题：内容」，省一行。 */
const stripMd = text => {
  const rows = (text || '').replace(/\r\n?/g, '\n').split('\n').map(l => {
    const h = /^#{1,6}\s+\S/.test(l);
    const t = l.trim().replace(/^#{1,6}\s+/, '').replace(/^>\s?/, '').replace(/^(?:[-*+]|\d{1,3}[.)])\s+(?:\[[ xX]\]\s*)?/, '')
      .replace(/^\|?(?:\s*:?-+:?\s*\|)+\s*:?-*:?\s*\|?$/, '').replace(/^\||\|$/g, '').replace(/\|/g, ' · ')
      .replace(/\*\*(.+?)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1').replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '$1').replace(/\s+/g, ' ').trim();
    return { h, t };
  }).filter(r => r.t && !/^([-*_])\1*$/.test(r.t) && !/^```/.test(r.t));
  const out = [];
  for (const r of rows) {
    const last = out[out.length - 1];
    if (r.h || !last || !last.pending) out.push({ t: r.t, pending: r.h });
    else { last.t += '：' + r.t; last.pending = false; }
  }
  return out.map(r => r.t).join('\n');
};
const idOf = () => 'ev' + Math.random().toString(36).slice(2, 8);

/* ---------- 解锁 ---------- */
function showUnlock() { $('#unlock').classList.remove('hidden'); $('#app').classList.add('hidden'); $('#unlockKey').value = ''; $('#unlockKey').focus(); }
async function tryUnlock() {
  S.key = $('#unlockKey').value.trim();
  try { await api('/api/me'); localStorage.setItem('ld_key', S.key); $('#unlock').classList.add('hidden'); $('#app').classList.remove('hidden'); await boot(); }
  catch (e) { $('#unlockErr').textContent = e.message === 'unauthorized' ? '钥匙不对' : e.message; }
}

/* ---------- 启动与数据 ---------- */
async function boot() {
  await refresh();
  connectStream();
}
async function refresh() {
  const b = await api('/api/board');
  const old = Object.fromEntries(S.projects.map(p => [p.id, p]));
  S.projects = b.projects.map(p => { const o = old[p.id] || {}; const ui = Object.fromEntries(Object.entries(o).filter(([k]) => k.startsWith("_"))); return { ...p, ...ui }; }); S.items = b.items;
  renderFilter(); renderAll();
}
function schedule(fn, ms = 200) { clearTimeout(S._t); S._t = setTimeout(fn, ms); }
function onData() { schedule(async () => { try { await refresh(); if (S.drawer) await openDrawer(S.drawer, true); } catch (e) {} }); }
async function connectStream() {
  if (!S.key) return;
  try {
    const r = await fetch('/api/events/stream', { headers: { 'Authorization': 'Bearer ' + S.key } });
    if (!r.ok) throw new Error('stream ' + r.status);
    const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
    while (true) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let i; while ((i = buf.indexOf('\n\n')) >= 0) { const chunk = buf.slice(0, i); buf = buf.slice(i + 2); const line = chunk.split('\n').find(l => l.startsWith('data:')); if (line) onData(); }
    }
  } catch (e) {} finally { setTimeout(connectStream, 3000); }
}

/* ---------- 顶栏 ---------- */
function renderFilter() {
  const sel = $('#projectFilter'); const cur = S.project;
  sel.innerHTML = '<option value="">全部项目</option>' + S.projects.filter(p => p.status === 'active').map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('');
  sel.value = cur;
  const fp = $('#fProject'); if (fp) { fp.innerHTML = S.projects.filter(p => p.status === 'active').map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join(''); }
}
function attention() {
  const it = S.items.filter(inScope);
  return { confirm: it.filter(i => i.status === 'confirm').length, review: it.filter(i => i.status === 'review').length, running: it.filter(i => i.status === 'running').length, blocked: it.filter(i => i.status === 'running' && i.blocked).length };
}
function inScope(i) { return (!S.project || i.project_id === S.project) && (!S.q || (i.phenomenon + i.expectation + i.label + i.dont_touch).toLowerCase().includes(S.q)); }

/* ---------- 看板 ---------- */
const CHECK_RANK = { fail: 0, running: 1, skipped: 2, pass: 3 };   // 卡片放不下全部检查项时，没通过的排在前面
const CARD_CHECKS = 3;                                             // 卡片上最多显示几个，其余折成「+N」，详情里看全部
const checkBadge = c => `<span class="badge ${c.status === 'pass' ? 'ok' : c.status === 'fail' ? 'bad' : 'run'}">${ic(c.status === 'pass' ? 'check' : c.status === 'fail' ? 'x' : 'clock', 'xs')}${esc(c.name)}</span>`;
function card(i) {
  const attn = i.status === 'confirm' || i.status === 'review';
  const cls = `card ${attn ? 'is-attn' : i.status === 'running' ? 'is-quiet' : ''}`;
  const all = i.checks || [];
  const hidden = all.length - CARD_CHECKS;
  const checks = [...all].sort((a, b) => (CHECK_RANK[a.status] ?? 9) - (CHECK_RANK[b.status] ?? 9)).slice(0, CARD_CHECKS).map(checkBadge).join('')
    + (hidden > 0 ? `<span class="badge plain more" title="还有 ${hidden} 项检查没显示，点开看全部">+${hidden}</span>` : '');
  let foot = '';
  if (i.status === 'running') foot = `${i.blocked ? `<span class="badge attn">${ic('alert', 'xs')}在等你 · ${i.open_questions} 个问题</span>` : i.tasks_total ? `<div class="progress"><i style="width:${Math.round(100 * i.tasks_done / i.tasks_total)}%"></i></div><span class="small muted">${i.tasks_done}/${i.tasks_total}</span>` : '<span class="badge run">正在做</span>'}`;
  else if (i.status === 'review') foot = checks || '<span class="badge plain">看结果</span>';
  else if (i.status === 'accepted') foot = (i.checks || []).length ? checks : '';
  return `<div class="${cls}" data-id="${i.id}" tabindex="0">
    <div class="row"><span class="id">${esc(i.label)}</span><span class="badge plain">${TYPE[i.type] || i.type}</span><span class="badge ${STATUS[i.status][1]}">${STATUS[i.status][0]}</span></div>
    <h4>${esc(i.phenomenon)}</h4>
    <div class="kv"><span class="k">期望</span><span class="v clamp">${esc(stripMd(i.expectation))}</span>${i.dont_touch ? `<span class="k">不要碰</span><span class="v clamp">${esc(stripMd(i.dont_touch.split('\n\n打回原因')[0]))}</span>` : ''}</div>
    <div class="foot">${foot}<span class="spacer"></span><span class="small muted">${ic(i.last_actor === '你' ? 'user' : 'bot', 'xs')} ${esc(i.last_actor)} · ${rel(i.updated_at)}</span></div>
  </div>`;
}
function renderBoard() {
  const a = attention(); const strip = $('#attnStrip');
  if (a.confirm || a.review || a.blocked) {
    strip.className = 'attn-strip';
    strip.innerHTML = `${ic('alert')}<strong>需要你</strong><span>${[a.confirm && `${a.confirm} 条意图待确认`, a.review && `${a.review} 条结果待验收`, a.blocked && `${a.blocked} 条在等你回答`].filter(Boolean).join(' · ')}</span><span class="muted small">—— 其余 ${a.running - a.blocked} 条正在执行，不用看。</span><span class="spacer"></span>
      ${a.confirm ? `<button class="btn sm" data-go="confirm">去确认</button>` : ''}${a.blocked ? `<button class="btn sm attn" data-go="blocked">去回答</button>` : ''}${a.review ? `<button class="btn sm attn" data-go="review">去验收</button>` : ''}`;
    strip.querySelectorAll('[data-go]').forEach(b => b.onclick = () => { const it = S.items.find(i => inScope(i) && (b.dataset.go === 'blocked' ? i.blocked : i.status === b.dataset.go)); if (it) openDrawer(it.id); });
  } else {
    strip.className = 'attn-strip quiet';
    strip.innerHTML = `${ic('check')}<strong>没有需要你的</strong><span class="muted small">${a.running} 条在跑，出结果会出现在这里。</span>`;
  }
  const items = S.items.filter(inScope);
  $('#board').innerHTML = COLS.map(([st, name, hint]) => {
    const list = items.filter(i => i.status === st);
    return `<div class="col ${st === 'confirm' || st === 'review' ? 'is-attn' : st === 'running' ? 'is-quiet' : ''}">
      <div class="col-head"><h3>${name}</h3><span class="n">${list.length}</span><span class="hint">${hint}</span></div>
      ${list.map(card).join('') || '<div class="empty">空</div>'}</div>`;
  }).join('');
  $$('#board .card').forEach(c => { c.onclick = () => openDrawer(c.dataset.id); c.onkeydown = e => { if (e.key === 'Enter') openDrawer(c.dataset.id); }; });
  $('#tabBoardCount').textContent = a.confirm + a.review;
  $('#tabBoardCount').className = 'count' + (a.confirm + a.review ? ' attn' : '');
  $('#tabProjectCount').textContent = S.projects.filter(p => p.status === 'active').length;
}

/* ---------- 详情 ---------- */
async function openDrawer(id, silent) {
  let d; try { d = await api('/api/work-items/' + id); } catch (e) { return; }
  S.drawer = id; d._silent = silent;
  const st = STATUS[d.status];
  $('#drawerHead').innerHTML = `<div style="flex:1;min-width:0"><div class="sub"><span class="mono">${esc(d.label)}</span><span class="badge plain">${TYPE[d.type]}</span><span class="badge ${st[1]}" id="dStatus">${ic({confirm:'alert', running:'bot', review:'eye', accepted:'check', cancelled:'x'}[d.status], 'xs')}${st[0]}</span>${d.blocked ? `<span class="badge attn">${ic('alert', 'xs')}在等你 · ${d.open_questions} 个问题</span>` : ''}<span class="small muted">${esc(d.project_name)}</span></div><h2>${esc(d.phenomenon)}</h2></div><button class="icon-btn" id="drawerClose" aria-label="关闭">${ic('x')}</button>`;
  const you = S._edit === d.id ? editForm(d) : `<div class="you-block">
      <div class="you-item"><span class="k">现象</span><span class="v md">${md(d.phenomenon)}</span></div>
      <div class="you-item"><span class="k">期望</span><span class="v md">${md(d.expectation)}</span></div>
      <div class="you-item"><span class="k">不要碰</span><span class="v md ${d.dont_touch ? '' : 'empty-text'}">${d.dont_touch ? md(d.dont_touch) : '没说，AI 会自己判断'}</span></div></div>
      ${d.raw_input && d.raw_input.text && d.raw_input.text !== d.phenomenon ? `<div class="raw">你的原话：${esc(d.raw_input.text)}</div>` : ''}`;
  const mats = d.materials.length ? d.materials.map(m => `<div class="mrow">${m.kind === 'image' ? `<img src="${m.url}" alt="">` : ic('file')}<a href="${m.url}" target="_blank">${esc(m.filename)}</a><span class="small muted">${Math.max(1, Math.round(m.size / 1024))} KB</span></div>`).join('') : '<div class="small muted">没有附件</div>';
  const submitted = [...d.events].reverse().find(e => e.type === 'intent.submitted');
  const tasks = d.tasks.length ? d.tasks.map(t => `<div class="task"><span class="tick ${t.state === 'done' ? 'done' : t.state === 'doing' ? 'run' : ''}">${t.state === 'done' ? ic('check') : ''}</span><span style="${t.state === 'done' ? 'color:var(--ink-3);text-decoration:line-through' : ''}">${esc(t.title)}${t.note ? `<span class="small muted"> · ${esc(t.note)}</span>` : ''}</span><span class="badge plain">${{todo:'待办', doing:'进行中', done:'完成', failed:'失败'}[t.state]}</span></div>`).join('') : '<div class="small muted">AI 还没有拆任务</div>';
  const chips = (arr) => arr.length ? `<div class="chips">${arr.map(c => `<span class="badge ${c.status === 'pass' ? 'ok' : c.status === 'fail' ? 'bad' : 'run'}">${ic(c.status === 'pass' ? 'check' : c.status === 'fail' ? 'x' : 'clock', 'xs')}${esc(c.name)}</span>${c.detail ? `<span class="small muted" style="align-self:center">${esc(c.detail)}</span>` : ''}`).join('')}</div>` : '<div class="small muted">还没有</div>';
  const questions = d.questions.length ? d.questions.map(q => qBox(q, d)).join('') : '<div class="small muted">没有提问</div>';
  const tl = d.events.map(e => `<div class="ev ${e.actor_kind === 'human' ? 'you' : ''}"><div class="meta"><span>${esc(e.actor_name)}</span><span>${rel(e.at)}</span><span>${EV[e.type] || e.type}</span></div><div class="txt">${evText(e)}</div></div>`).join('');
  $('#drawerBody').innerHTML = `
    <div class="sec"><div class="sec-title">${ic('user')}<span>你说的</span><span class="ln"></span>${d.status === 'confirm' && S._edit !== d.id ? `<button class="btn sm ghost" id="dEdit">${ic('edit')}改意图</button>` : ''}</div>${you}</div>
    <div class="sec"><div class="sec-title">${ic('clip')}<span>材料</span><span class="ln"></span></div>${mats}</div>
    <div class="sec"><div class="sec-title">${ic('bot')}<span>AI 做的</span><span class="ln"></span><span class="who">${ic('bot', 'xs')} ${esc(d.last_actor)}</span></div>${tasks}${submitted ? `<div class="snapshot md"><div class="label">提交说明</div>${md(submitted.payload.summary) || '（没有写说明）'}</div>` : ''}</div>
    <div class="sec"><div class="sec-title">${ic('shield')}<span>证据</span><span class="ln"></span></div><div class="ev-grid">
      <div class="ev-box"><h4>${ic('bot')}过程证据</h4><div class="for">AI 自报的测试、Lint 等检查项，平台不重跑</div>${chips(d.evidence.process)}</div>
      <div class="ev-box result"><h4>${ic('eye')}结果证据</h4><div class="for">给你看的东西：截图、对比、说明</div>${chips(d.evidence.result)}</div></div></div>
    <div class="sec"><div class="sec-title">${ic('alert')}<span>提问</span><span class="ln"></span></div>${questions}</div>
    <div class="sec"><div class="sec-title">${ic('history')}<span>审计</span><span class="ln"></span></div><div class="timeline">${tl}</div></div>`;
  renderFoot(d);
  document.body.classList.add('drawer-open');
  $('#drawerClose').onclick = closeDrawer;
  const ed = $('#dEdit'); if (ed) ed.onclick = () => { S._edit = d.id; openDrawer(id); };
  bindEdit(d); bindQuestions(d);
}
function editForm(d) {
  return `<div class="edit-form">
    <label class="small muted">现象</label><textarea data-f="phenomenon">${esc(d.phenomenon)}</textarea>
    <label class="small muted">期望</label><textarea data-f="expectation">${esc(d.expectation)}</textarea>
    <label class="small muted">不要碰</label><textarea data-f="dont_touch">${esc(d.dont_touch)}</textarea>
    <div style="display:flex;gap:8px;justify-content:flex-end"><button class="btn sm" id="eCancel">取消</button><button class="btn sm primary" id="eSave">${ic('check')}保存</button></div></div>`;
}
function bindEdit(d) {
  const sv = $('#eSave'); if (!sv) return;
  $('#eCancel').onclick = () => { S._edit = null; openDrawer(d.id); };
  sv.onclick = async () => {
    const g = f => $(`#drawerBody [data-f="${f}"]`).value;
    try { await api(`/api/work-items/${d.id}/edit`, { method: 'POST', body: JSON.stringify({ version: d.version, phenomenon: g('phenomenon'), expectation: g('expectation'), dont_touch: g('dont_touch') }) }); toast('已保存'); S._edit = null; await openDrawer(d.id); refresh(); } catch (e) {}
  };
}
function qBox(q, d) {
  const open = !q.answered_at;
  const opts = (q.options || []).map(o => `<button class="btn sm" data-answer="${q.id}" data-opt="${esc(o.value)}">${esc(o.label)}</button>`).join('');
  return `<div class="q-box ${open ? '' : 'done'}"><div class="qh">${ic(q.kind === 'confirm' ? 'user-check' : 'info', 'xs')}<span>${q.kind === 'confirm' ? '要你拍板' : '只要一个信息'}</span><span>·</span><span>${esc(q.asked_by)}</span><span>·</span><span>${rel(q.created_at)}</span></div>
    <div class="qb md">${md(q.body)}</div>
    ${open ? `<div class="opts">${opts}</div><textarea data-q="${q.id}" placeholder="或者直接写回答"></textarea><div style="text-align:right"><button class="btn sm attn" data-answer="${q.id}">${ic('check')}回答</button></div>` : `<div class="ans"><b>你回答：</b>${esc(q.answer)} <span class="small muted">· ${rel(q.answered_at)}</span></div>`}</div>`;
}
function bindQuestions(d) {
  $$('#drawerBody [data-opt]').forEach(b => b.onclick = () => answer(b.dataset.answer, d, null, b.textContent.trim()));
  $$('#drawerBody [data-answer]:not([data-opt])').forEach(b => b.onclick = () => answer(b.dataset.answer, d, $(`#drawerBody [data-q="${b.dataset.answer}"]`).value));
  $$('#drawerBody [data-q]').forEach(t => t.onkeydown = e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) answer(t.dataset.q, d, t.value); });
}
async function answer(qid, d, text, opt) {
  try { await api(`/api/questions/${qid}/answer`, { method: 'POST', body: JSON.stringify({ answer: opt || text }) }); toast('已回答'); await openDrawer(d.id); refresh(); } catch (e) {}
}
function evText(e) {
  const p = e.payload || {};
  switch (e.type) {
    case 'intent.created': return `${TYPE[p.type] || ''} #${p.number}`;
    case 'intent.edited': return '改了 ' + Object.keys(p.fields || {}).map(k => ({phenomenon:'现象', expectation:'期望', dont_touch:'不要碰', type:'类型'}[k] || k)).join('、');
    case 'intent.proposed': return '把原文转写成三段式';
    case 'task.planned': return (p.tasks || []).map(t => t.title).join(' · ');
    case 'task.updated': return `任务 ${p.seq} → ${{todo:'待办', doing:'进行中', done:'完成', failed:'失败'}[p.state] || p.state}${p.note ? '：' + esc(p.note) : ''}`;
    case 'question.asked': return esc(p.kind === 'confirm' ? '要你拍板' : '要一个信息');
    case 'question.answered': return esc(p.answer);
    case 'intent.submitted': return esc(p.summary || '') + (p.checks || []).map(c => ` · ${c.name} ${c.status}`).join('');
    case 'intent.rejected': return '原因：' + esc(p.reason || '（没写）');
    case 'intent.cancelled': return p.reason ? '原因：' + esc(p.reason) : '';
    case 'project.created': case 'project.updated': return esc(p.name || '');
    case 'project.archived': return `${esc(p.name || '')}，收回 ${p.revoked_grants ?? 0} 个授权`;
    case 'project.purged': return esc(p.name || '');
    case 'doc.created': case 'doc.updated': return esc(p.title || '文档') + (p.fields ? ' · ' + p.fields.join('、') : '');
    case 'token.issued': return `${esc(p.agent_name)} · ${p.grants} 个项目`;
    case 'token.revoked': return esc(p.agent_name);
    case 'rule.created': return esc(p.body || '');
    default: return '';
  }
}
function renderFoot(d) {
  const f = $('#drawerFoot'); const v = d.version;
  const cancel = `<button class="ibtn danger" id="dCancel" aria-label="取消">${ic('x')}</button>`;
  if (d.status === 'confirm') f.innerHTML = `<span class="small muted" style="flex:1">确认后 AI 才开始跑</span><button class="btn danger" id="dReject">${ic('back')}改意图</button><button class="btn attn" id="dConfirm">${ic('check')}确认意图</button>${cancel}`;
  else if (d.status === 'running') f.innerHTML = `<span class="small muted" style="flex:1">执行中 · 不用看，出结果再叫你</span>${cancel}`;
  else if (d.status === 'review') f.innerHTML = `<div class="reject-box" id="rejectBox"><textarea id="rejectReason" placeholder="打回原因，会写进“不要碰”"></textarea><div style="display:flex;gap:8px;justify-content:flex-end"><button class="btn sm" id="rCancel">先不打回</button><button class="btn sm danger" id="rSend">${ic('back')}打回并写回意图</button></div></div><span class="small muted" style="flex:1">看结果，过程证据是 AI 自报的</span><button class="btn danger" id="dReject">${ic('back')}打回</button><button class="btn attn" id="dAccept">${ic('check')}验收通过</button>${cancel}`;
  else f.innerHTML = `<span class="small muted" style="flex:1">${d.status === 'accepted' ? '已闭环' : '已取消'}</span><button class="btn" id="dClose">关闭</button>`;
  const on = (sel, fn) => { const el = $(sel); if (el) el.onclick = fn; };
  const act = async (path, body) => { try { await api(`/api/work-items/${d.id}/${path}`, { method: 'POST', body: JSON.stringify(body) }); toast('已记录'); await openDrawer(d.id); refresh(); } catch (e) { await openDrawer(d.id); } };
  on('#dConfirm', () => act('confirm', { version: v }));
  on('#dAccept', () => act('accept', { version: v }));
  on('#dCancel', () => { if (confirm('取消这条工作项？')) act('cancel', { version: v }); });
  on('#dClose', closeDrawer);
  on('#dReject', () => { if (d.status === 'confirm') { S._edit = d.id; openDrawer(d.id); } else { $('#rejectBox').classList.add('show'); } });
  on('#rCancel', () => $('#rejectBox').classList.remove('show'));
  on('#rSend', () => act('reject', { version: v, reason: $('#rejectReason').value }));
}
function closeDrawer() { S.drawer = null; document.body.classList.remove('drawer-open'); }

/* ---------- 丢现象 ---------- */
function openModal() {
  renderFilter();
  $('#fPhen').value = $('#fExpect').value = $('#fDont').value = ''; S.files = []; renderFiles();
  openModal('#intentModal'); $('#fPhen').focus();
}
function openModal(sel) { if (typeof sel !== 'string') sel = '#intentModal'; document.body.classList.add('modal-open'); $$('.modal').forEach(m => m.classList.toggle('show', '#' + m.id === sel)); }
function closeModal() { document.body.classList.remove('modal-open'); $$('.modal').forEach(m => m.classList.remove('show')); }
function renderFiles() { $('#fileChips').innerHTML = S.files.map((f, i) => `<span class="badge plain">${esc(f.name)}<span class="x" data-i="${i}">${ic('x', 'xs')}</span></span>`).join(''); $$('#fileChips .x').forEach(x => x.onclick = () => { S.files.splice(+x.dataset.i, 1); renderFiles(); }); }
async function uploadFiles(list) {
  for (const file of list) {
    const fd = new FormData(); fd.append('file', file); fd.append('project_id', $('#fProject').value);
    try { const m = await api('/api/materials', { method: 'POST', body: fd }); S.files.push({ id: m.id, name: file.name }); }
    catch (e) {}
  }
  renderFiles();
}
async function submitIntent() {
  const body = { project_id: $('#fProject').value, type: $('#fType').value, phenomenon: $('#fPhen').value.trim(), expectation: $('#fExpect').value.trim(), dont_touch: $('#fDont').value.trim(), material_ids: S.files.map(f => f.id) };
  if (!body.phenomenon || !body.expectation) { toast('现象和期望都要写'); return; }
  try { const it = await api('/api/work-items', { method: 'POST', body: JSON.stringify(body) }); closeModal(); await refresh(); toast('已丢进去，等 AI 转写'); openDrawer(it.id); } catch (e) {}
}

/* ---------- 指标 ---------- */
async function renderMetrics() {
  const m = await api('/api/metrics?window=7');
  const card = (icon, k, v, d, tip, wide) => `<div class="metric ${wide ? 'wide' : ''}"><div class="k">${ic(icon)}${k}<span class="q" title="${esc(tip)}">?</span></div><div class="v">${v}</div><div class="d">${d}</div></div>`;
  const cmp = (cur, prev, fmt, goodDown) => { if (cur == null || prev == null) return '<span class="muted">上周 —</span>'; const diff = cur - prev; if (Math.abs(diff) < 1e-9) return '与上周持平'; const better = goodDown ? diff < 0 : diff > 0; return `<span class="${better ? 'trend-down' : 'trend-up-warn'}">${diff > 0 ? '↑' : '↓'} ${fmt(Math.abs(diff))}</span> <span class="muted">较上周</span>`; };
  $('#metrics').innerHTML = [
    card('clock', '周期时间', dur(m.cycle_time.value), cmp(m.cycle_time.value, m.cycle_time.prev, dur, true), '确认意图到验收通过的中位时长'),
    card('repeat', '返工率', pct(m.rework_rate.value), cmp(m.rework_rate.value, m.rework_rate.prev, pct, true), '打回次数 ÷ 验收通过次数'),
    card('shield', '检查通过率', pct(m.checks_pass_rate.value), cmp(m.checks_pass_rate.value, m.checks_pass_rate.prev, pct, false), 'AI 自报的测试、Lint 等检查项里通过的比例'),
    card('layers', '在制品', m.wip.value, `<span class="muted">${Object.entries(m.wip.by_status).map(([k, v]) => `${STATUS[k][0]} ${v}`).join(' · ') || '没有'}</span>`, '待确认 + 执行中 + 待验收'),
    card('hourglass', '阻塞时长', dur(m.blocked_seconds.value), `${cmp(m.blocked_seconds.value, m.blocked_seconds.prev, dur, true)}<br><span class="muted">其中等回答 ${pct(m.confirm_wait_share.value)}</span>`, 'AI 提问后在等你的时间之和'),
    card('branch', '意图漂移率', pct(m.drift_rate.value), cmp(m.drift_rate.value, m.drift_rate.prev, pct, true), '确认前你改过意图的比例，衡量 AI 转写偏了多少'),
    card('user-check', '确认型回答', pct(m.confirm_answer_share.value), cmp(m.confirm_answer_share.value, m.confirm_answer_share.prev, pct, true), '回答里“要你拍板”的比例，降下来说明规则在起作用'),
    card('book', '规则沉淀', m.rules_distilled.value, cmp(m.rules_distilled.value, m.rules_distilled.prev, String, false), '从提问里沉淀出来的规则数'),
  ].join('');
}

/* ---------- 项目 ---------- */
async function renderProjects() {
  const root = $('#projectList');
  root.innerHTML = S.projects.map(p => {
    const open = S.expanded === p.id;
    const o = p.open; const st = `${o.confirm || 0} 条待确认 · ${o.running || 0} 条执行中 · ${o.review || 0} 条待验收 · ${p.docs_count} 篇文档 · ${p.tokens} 个有效 Token`;
    return `<div class="prow ${p.archived ? 'archived' : ''}" data-p="${p.id}">
      <div class="pmain" data-role="toggle"><span class="caret ${open ? 'open' : ''}">${ic('chevron-right', 'lg')}</span><span class="nm">${esc(p.name)} ${p.status === 'archived' ? '<span class="badge plain">已归档</span>' : ''}</span><div class="ds">${esc(p.description)}</div>${p.repo_url ? `<div class="rp">${ic('branch', 'xs')} ${esc(p.repo_url)}</div>` : ''}<div class="st">${st}</div></div>
      <div class="ops">${p._edit ? '' : `<button class="ibtn" data-p="edit" aria-label="编辑">${ic('edit')}</button>`}${p.status === 'archived' ? `<button class="ibtn" data-p="restore" aria-label="恢复">${ic('restore')}</button><button class="ibtn danger" data-p="purge" aria-label="${p._confirm ? '再点一次确认彻底删除' : '彻底删除'}">${ic('trash')}</button>` : `<button class="ibtn" data-p="archive" aria-label="归档（可恢复）">${ic('archive')}</button>`}</div>
      ${p._edit ? `<div class="pform" style="grid-column:1/-1"><input data-f="name" value="${esc(p.name)}" aria-label="名称"><input data-f="description" value="${esc(p.description)}" aria-label="说明"><input data-f="repo_url" value="${esc(p.repo_url || '')}" aria-label="仓库地址"><div style="display:flex;gap:6px"><button class="btn sm primary" data-p="save">${ic('check')}保存</button><button class="btn sm" data-p="cancelEdit">取消</button></div></div>` : ''}
      ${p._confirm ? `<div class="confirm-del" style="grid-column:1/-1"><span>彻底删除会连同工作项、文档、事件一起删掉，不可恢复。</span><button class="btn sm" data-p="cancelPurge">取消</button><button class="btn sm danger" data-p="purge2">${ic('trash')}确认删除</button></div>` : ''}
      ${open ? `<div class="docs" data-role="docs"></div>` : ''}
    </div>`;
  }).join('') + `<div class="pform add"><input id="pNewName" placeholder="新项目名"><input id="pNewDesc" placeholder="一句话说明"><input id="pNewRepo" placeholder="仓库地址（可空）"><button class="btn sm primary" id="pAddBtn">${ic('plus')}新建</button></div>`;
  $$('#projectList [data-role=toggle]').forEach(t => t.onclick = async () => { const id = t.closest('.prow').dataset.p; S.expanded = S.expanded === id ? null : id; await renderProjects(); });
  $$('#projectList .prow').forEach(row => bindProject(row));
  $('#pAddBtn').onclick = async () => { const n = $('#pNewName').value.trim(); if (!n) return toast('先写项目名'); try { await api('/api/projects', { method: 'POST', body: JSON.stringify({ name: n, description: $('#pNewDesc').value, repo_url: $('#pNewRepo').value }) }); toast('已新建'); await refresh(); renderProjects(); } catch (e) {} };
  for (const p of S.projects) if (S.expanded === p.id) await renderDocs(p.id);
}
async function renderDocs(pid) {
  const p = S.projects.find(x => x.id === pid); const box = $(`#projectList [data-p="${pid}"] [data-role=docs]`); if (!box) return;
  let docs; try { docs = await api(`/api/projects/${pid}/docs`); } catch (e) { return; }
  const ro = p.status === 'archived';
  const view = p._doc ? docs.find(d => d.id === p._doc) : null;
  if (view && !p._docEdit) {
    box.innerHTML = `<button class="btn ghost sm" data-d="back">${ic('chevron-left')}全部文档（${docs.length}）</button><div class="doc-view"><div class="doc-hd"><h4>${ic(KIND_IC[view.kind] || 'file')}${esc(view.title)} <span class="badge plain">${KIND[view.kind] || view.kind}</span></h4><div class="doc-meta"><span>${ic(view.by === '你' ? 'user' : 'bot', 'xs')} ${esc(view.by)}</span><span>${ic('clock', 'xs')} 更新于 ${rel(view.updated_at)}</span>${view.repo_path ? `<span class="repo">${ic('branch', 'xs')} 仓库内：${esc(view.repo_path)}</span>` : ''}<span class="spacer"></span>${ro ? '' : `<button class="ibtn" data-d="edit" aria-label="编辑">${ic('edit')}</button><button class="ibtn danger" data-d="del" aria-label="${p._cdoc === view.id ? '再点一次确认删除' : '删除'}">${ic('trash')}</button>`}</div></div><div class="doc-body md">${md(view.body) || '<span class="muted">（空）</span>'}</div></div>`;
  } else {
    const form = (p._docEdit === 'new' || (view && p._docEdit)) ? `<div class="doc-form"><div style="display:grid;grid-template-columns:1fr 160px;gap:8px"><input type="text" data-f="title" placeholder="标题" value="${view ? esc(view.title) : ''}"><select class="select" data-f="kind">${Object.entries(KIND).map(([k, v]) => `<option value="${k}" ${view && view.kind === k ? 'selected' : ''}>${v}</option>`).join('')}</select></div><input type="text" data-f="repo_path" placeholder="仓库路径（可选，如 docs/protocol-v2.md）" value="${view ? esc(view.repo_path || '') : ''}"><textarea data-f="body" placeholder="内容（Markdown）">${view ? esc(view.body) : ''}</textarea><div style="display:flex;gap:8px;justify-content:flex-end"><button class="btn sm" data-d="cancel">取消</button><button class="btn sm primary" data-d="save">${ic('check')}保存</button></div></div>` : '';
    box.innerHTML = `<div class="docs-head"><span class="small muted">项目文档 · ${docs.length} 篇${ro ? ' · 已归档，只读' : ''}</span><span class="spacer"></span>${ro ? '' : `<button class="btn sm" data-d="new">${ic('plus')}新增文档</button>`}</div>
      ${docs.map(d => `<div class="doc-row"><span class="t" data-d="open" data-id="${d.id}">${ic(KIND_IC[d.kind] || 'file')}${esc(d.title)}</span><span class="badge plain">${KIND[d.kind] || d.kind}</span><span class="m">${ic(d.by === '你' ? 'user' : 'bot', 'xs')} ${esc(d.by)} · ${ic('clock', 'xs')} ${rel(d.updated_at)}</span><span class="repo">${d.repo_path ? ic('branch', 'xs') + ' ' + esc(d.repo_path) : ''}</span></div>`).join('') || '<div class="doc-empty">还没有文档。项目概况、配置、契约、做过的尝试和决策，都可以放在这里。</div>'}
      ${view ? '' : form}`;
    if (!view && p._docEdit !== 'new' && !p._docEdit) { /* 列表 */ }
  }
  const q = r => box.querySelector(`[data-d="${r}"]`);
  box.querySelectorAll('[data-d=open]').forEach(t => t.onclick = () => { p._doc = t.dataset.id; p._docEdit = null; p._cdoc = null; renderProjects(); });
  const on = (r, fn) => { const el = q(r); if (el) el.onclick = fn; };
  on('back', () => { p._doc = null; p._docEdit = null; p._cdoc = null; renderProjects(); });
  on('new', () => { p._doc = null; p._docEdit = 'new'; renderProjects(); });
  on('edit', () => { p._docEdit = view.id; renderProjects(); });
  on('cancel', () => { p._docEdit = null; if (!p._doc) renderProjects(); else renderProjects(); });
  on('del', () => { if (p._cdoc === view.id) { api(`/api/docs/${view.id}`, { method: 'DELETE' }).then(() => { p._doc = null; p._cdoc = null; refresh(); renderProjects(); toast('已删除'); }); } else { p._cdoc = view.id; renderProjects(); } });
  on('save', async () => {
    const g = f => box.querySelector(`[data-f="${f}"]`).value;
    const body = { title: g('title').trim(), kind: g('kind'), repo_path: g('repo_path') || null, body: g('body') };
    if (!body.title) return toast('先写标题');
    try {
      if (p._docEdit === 'new') { const d = await api(`/api/projects/${pid}/docs`, { method: 'POST', body: JSON.stringify(body) }); p._doc = d.id; }
      else await api(`/api/docs/${view.id}`, { method: 'PATCH', body: JSON.stringify(body) });
      p._docEdit = null; toast('已保存'); refresh(); renderProjects();
    } catch (e) {}
  });
}
const KIND_IC = {overview:'info', config:'sliders', api:'braces', contract:'file-check', convention:'list-checks', decision:'flag', experiment:'flask'};
async function bindProject(row) {
  const p = S.projects.find(x => x.id === row.dataset.p);
  row.querySelectorAll('[data-p]').forEach(b => b.onclick = async () => {
    const a = b.dataset.p;
    if (a === 'edit') { p._edit = true; renderProjects(); }
    else if (a === 'cancelEdit') { p._edit = false; renderProjects(); }
    else if (a === 'save') { const g = f => row.querySelector(`[data-f="${f}"]`).value; await api(`/api/projects/${p.id}`, { method: 'PATCH', body: JSON.stringify({ name: g('name'), description: g('description'), repo_url: g('repo_url') }) }); p._edit = false; toast('已保存'); refresh(); renderProjects(); }
    else if (a === 'archive') { await api(`/api/projects/${p.id}`, { method: 'DELETE' }); toast('已归档，授权已收回'); refresh(); renderProjects(); }
    else if (a === 'restore') { await api(`/api/projects/${p.id}/restore`, { method: 'POST' }); toast('已恢复'); refresh(); renderProjects(); }
    else if (a === 'purge') { p._confirm = true; renderProjects(); }
    else if (a === 'cancelPurge') { p._confirm = false; renderProjects(); }
    else if (a === 'purge2') { await api(`/api/projects/${p.id}/purge`, { method: 'POST' }); S.expanded = null; toast('已彻底删除'); refresh(); renderProjects(); }
  });
}

/* ---------- 接入 ---------- */
let ACCESS = null;
async function renderAccess() {
  ACCESS = await api('/api/access');
  $('#endpointText').textContent = ACCESS.endpoint || (location.origin + '/mcp') + '（未设置 PUBLIC_URL，按这个地址配）';
  $('#tokenList').innerHTML = ACCESS.tokens.length ? `<table><thead><tr><th>Agent</th><th>名称</th><th>项目权限</th><th>最近使用</th><th></th></tr></thead><tbody>${ACCESS.tokens.map(t => `<tr class="${t.revoked_at ? 'revoked' : ''}"><td><div class="name">${ic('bot', 'xs')} ${esc(t.agent_name)}</div><div class="desc mono">${esc(t.prefix)}…</div></td><td>${esc(t.name)}<div class="desc">${t.revoked_at ? '已撤销 ' + rel(t.revoked_at) : ''}</div></td><td>${(t.grants || []).map(g => `<span class="badge ${g.permission === 'write' ? 'attn' : 'plain'}">${esc(g.name)} · ${g.permission === 'write' ? '读写' : '只读'}</span>`).join(' ') || '<span class="small muted">没有授权项目</span>'}</td><td class="small muted">${t.last_used_at ? rel(t.last_used_at) : '从未'}</td><td>${t.revoked_at ? '' : `<button class="ibtn sm danger" data-rev="${t.id}" aria-label="撤销 Token">${ic('ban')}</button>`}</td></tr>`).join('')}</tbody></table>` : '<div class="small muted">还没有 Token。点右上角新建，把原文交给 agent。</div>';
  $$('#tokenList [data-rev]').forEach(b => b.onclick = async () => { if (!confirm('撤销这个 Token？agent 会立刻失去访问。')) return; await api(`/api/tokens/${b.dataset.rev}`, { method: 'DELETE' }); toast('已撤销'); renderAccess(); });
  $('#rules').innerHTML = ACCESS.rules.map(r => `<div class="rule ${r.enabled ? '' : 'off'}"><span class="rid">R-${String(r.id.slice(0, 4)).toUpperCase()}</span><span class="rt">${esc(r.body)}</span><button class="switch" role="switch" aria-checked="${r.enabled}" data-rule="${r.id}" aria-label="启用"></button></div>`).join('') || '<div class="small muted">还没有规则</div>';
  $$('#rules [data-rule]').forEach(s => s.onclick = async () => { await api(`/api/rules/${s.dataset.rule}`, { method: 'PATCH', body: JSON.stringify({ enabled: s.getAttribute('aria-checked') !== 'true' }) }); renderAccess(); });
}
function renderTokenForm() {
  const box = $('#tokenForm'); if (!box.classList.contains('hidden')) { box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  box.innerHTML = `<div class="tok-form"><input id="tAgent" placeholder="agent 名，例如 claude-code"><input id="tName" placeholder="这把钥匙叫什么，例如 本机 Claude Code"></div>
    ${S.projects.map(p => `<div class="grant-row"><span>${esc(p.name)}${p.status === 'archived' ? '（已归档）' : ''}</span><select class="select" data-grant="${p.id}" style="height:28px"><option value="">不授权</option><option value="read">只读</option><option value="write">读写</option></select></div>`).join('')}
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:var(--s-3)"><button class="btn sm" id="tCancel">取消</button><button class="btn sm primary" id="tCreate">${ic('check')}创建</button></div>`;
  $('#tCancel').onclick = () => box.classList.add('hidden');
  $('#tCreate').onclick = async () => {
    const grants = $$('#tokenForm [data-grant]').map(s => ({ project_id: s.dataset.grant, permission: s.value })).filter(g => g.permission);
    if (!grants.length) return toast('至少给一个项目授权');
    try {
      const t = await api('/api/tokens', { method: 'POST', body: JSON.stringify({ agent_name: $('#tAgent').value, name: $('#tName').value, grants }) });
      box.classList.add('hidden'); $('#tokenPlain').textContent = t.token;
      $('#tokenCmd').textContent = `claude mcp add --transport http liangduan ${ACCESS.endpoint || location.origin + '/mcp'} --header "Authorization: Bearer ${t.token}"`;
      openModal('#tokenModal'); renderAccess();
    } catch (e) {}
  };
}

/* ---------- 事件流 ---------- */
async function renderEvents() {
  const type = $('#evType').value || undefined;
  const rows = await api(`/api/events?limit=200${S.project ? '&project=' + S.project : ''}${type ? '&type=' + type : ''}`);
  $('#evBody').innerHTML = rows.map(e => `<tr class="${e.actor_kind === 'human' ? 'you' : ''}"><td class="t">${rel(e.at)}</td><td class="t">${EV[e.type] || e.type}</td><td>${esc(e.actor_name)}</td><td class="what">${evText(e) || '<span class="muted">—</span>'}</td></tr>`).join('') || '<tr><td colspan="4" class="muted small">还没有事件</td></tr>';
  const cur = $('#evType').value; $('#evType').innerHTML = '<option value="">全部</option>' + Object.entries(EV).map(([k, v]) => `<option value="${k}">${v}</option>`).join(''); $('#evType').value = cur;
}

/* ---------- 视图切换 ---------- */
function renderAll() {
  renderBoard();
  if (S.view === 'metrics') renderMetrics();
  if (S.view === 'projects') renderProjects();
  if (S.view === 'access') renderAccess();
  if (S.view === 'events') renderEvents();
}

/* ---------- 绑定 ---------- */
window.addEventListener('DOMContentLoaded', () => {
  $('#unlockBtn').onclick = tryUnlock; $('#unlockKey').onkeydown = e => { if (e.key === 'Enter') tryUnlock(); };
  $$('.tab').forEach(t => t.onclick = () => { S.view = t.dataset.view; $$('.tab').forEach(x => x.setAttribute('aria-selected', x === t)); $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + S.view)); renderAll(); });
  $('#projectFilter').onchange = e => { S.project = e.target.value; renderBoard(); if (S.view === 'events') renderEvents(); };
  $('#search').oninput = e => { S.q = e.target.value.trim().toLowerCase(); renderBoard(); };
  $('#newIntentBtn').onclick = openModal; $('#modalCancel').onclick = closeModal; $('#modalSubmit').onclick = submitIntent;
  $('#drawerBackdrop').onclick = closeDrawer;
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { closeDrawer(); closeModal(); } if (e.key === 'n' && !e.target.matches('input,textarea') && S.view === 'board' && !document.body.classList.contains('drawer-open')) { e.preventDefault(); openModal(); } });
  const drop = $('#drop'), fi = $('#fileInput');
  drop.onclick = () => fi.click(); drop.onkeydown = e => { if (e.key === 'Enter') fi.click(); };
  fi.onchange = () => { uploadFiles([...fi.files]); fi.value = ''; };
  ['dragover', 'dragenter'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', e => uploadFiles([...e.dataTransfer.files]));
  $('#newTokenBtn').onclick = renderTokenForm;
  $('#tokenClose').onclick = closeModal;
  $('#tokenCopy').onclick = () => { navigator.clipboard?.writeText($('#tokenPlain').textContent); toast('已复制'); };
  $('#ruleAdd').onclick = async () => { const b = $('#ruleText').value.trim(); if (!b) return; await api('/api/rules', { method: 'POST', body: JSON.stringify({ body: b }) }); $('#ruleText').value = ''; toast('已添加'); renderAccess(); };
  $('#evRefresh').onclick = renderEvents; $('#evType').onchange = renderEvents;
  (async () => { if (S.key) { try { await api('/api/me'); $('#unlock').classList.add('hidden'); $('#app').classList.remove('hidden'); await boot(); return; } catch (e) {} } showUnlock(); })();
});
