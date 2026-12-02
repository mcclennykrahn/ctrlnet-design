(function () {
  'use strict';
  // 多工程管理面板：仪表盘（工程库，/api/library）与中性编辑页（已存工程，/api/editor/projects）共用。
  // 所有用户可控的文字（工程名、CRS）都用 textContent 写入，不拼 HTML。
  const root = document.getElementById('project-manager');
  if (!root) return;
  const mode = root.dataset.mode === 'editor' ? 'editor' : 'library';
  const $ = (sel) => root.querySelector(sel);
  const list = $('.pm-list'), recentBox = $('.pm-recent'), status = $('.pm-status');
  const q = $('.pm-q'), sort = $('.pm-sort'), order = $('.pm-order'), arch = $('.pm-archived');
  const create = $('.pm-create');
  const A = mode === 'editor'
    ? {list: '/api/editor/projects', recent: '/api/editor/projects/recent', key: (p) => p.name}
    : {list: '/api/library/projects', recent: '/api/library/recent', key: (p) => p.key};
  let timer = 0;

  function say(text, bad) { status.textContent = text || ''; status.className = 'pm-status' + (bad ? ' error' : ''); }
  async function call(method, url, body) {
    const r = await fetch(url, {method, headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: body === undefined ? undefined : JSON.stringify(body)});
    let data = {};
    try { data = await r.json(); } catch (e) { /* empty body */ }
    if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : ('HTTP ' + r.status));
    return data;
  }
  function when(v) {
    if (!v) return '—';
    const d = new Date(v);
    return isNaN(d) ? String(v) : d.toLocaleString('zh-CN', {hour12: false});
  }
  function cell(tr, text, cls) { const td = document.createElement('td'); td.textContent = text; if (cls) td.className = cls; tr.appendChild(td); return td; }
  function btn(label, fn, title) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'btn btn-gray pm-btn'; b.textContent = label; if (title) b.title = title;
    b.addEventListener('click', async () => { b.disabled = true; try { await fn(); } catch (e) { say(e.message, true); } finally { b.disabled = false; } });
    return b;
  }
  function refreshEditorSelect() { const b = document.getElementById('refresh-projects'); if (b) b.click(); }

  const actions = {
    open: async (p) => {
      if (mode === 'editor') {
        await call('POST', '/api/editor/projects/load', {name: p.name});
        say('已读取 ' + p.name + '，正在刷新页面…');
      } else {
        await call('POST', '/api/library/projects/' + encodeURIComponent(p.key) + '/open');
        say('已打开 ' + p.name + '，正在刷新页面…');
      }
      setTimeout(() => location.reload(), 300);
    },
    copy: async (p) => {
      const name = window.prompt('副本的工程名', p.name + ' 副本');
      if (!name) return;
      if (mode === 'editor') await call('POST', '/api/editor/projects/copy', {name: p.name, new_name: name});
      else await call('POST', '/api/library/projects/' + encodeURIComponent(p.key) + '/copy', {name});
      refreshEditorSelect(); await load(); say('已复制为 ' + name);
    },
    rename: async (p) => {
      const name = window.prompt('新的工程名', p.name);
      if (!name || name === p.name) return;
      if (mode === 'editor') await call('POST', '/api/editor/projects/rename', {name: p.name, new_name: name});
      else await call('POST', '/api/library/projects/' + encodeURIComponent(p.key) + '/rename', {name});
      refreshEditorSelect(); await load(); say('已重命名为 ' + name);
    },
    archive: async (p) => {
      if (!window.confirm('归档“' + p.name + '”？归档后可在“显示归档”里恢复，文件不会被删除。')) return;
      if (mode === 'editor') await call('POST', '/api/editor/projects/archive', {name: p.name, confirm: true});
      else await call('POST', '/api/library/projects/' + encodeURIComponent(p.key) + '/archive', {confirm: true});
      refreshEditorSelect(); await load(); say('已归档 ' + p.name);
    },
    restore: async (p) => {
      if (mode === 'editor') await call('POST', '/api/editor/projects/restore', {name: p.name});
      else await call('POST', '/api/library/projects/' + encodeURIComponent(p.key) + '/restore');
      refreshEditorSelect(); await load(); say('已恢复 ' + p.name);
    },
    purge: async (p) => {
      const typed = window.prompt('永久删除不能恢复。请逐字输入工程名“' + p.name + '”确认：');
      if (typed === null) return;
      if (mode === 'editor') await call('POST', '/api/editor/projects/purge', {name: p.name, confirm_name: typed});
      else await call('DELETE', '/api/library/projects/' + encodeURIComponent(p.key) + '?confirm_name=' + encodeURIComponent(typed));
      await load(); say('已永久删除 ' + p.name);
    },
  };

  function render(rows, archived) {
    list.textContent = '';
    if (!rows.length) {
      const tr = document.createElement('tr'); const td = document.createElement('td');
      td.colSpan = 7; td.className = 'pm-empty'; td.textContent = archived ? '归档里没有工程' : '没有符合条件的工程';
      tr.appendChild(td); list.appendChild(tr); return;
    }
    rows.forEach((p) => {
      const tr = document.createElement('tr');
      tr.dataset.key = A.key(p);
      if (p.current) tr.classList.add('pm-current');
      const name = cell(tr, p.name + (p.current ? '（当前）' : '') + (p.external ? '（库外）' : ''), 'pm-name');
      if (p.status && p.status !== 'ok') { name.title = p.error || '不可读'; tr.classList.add('pm-bad'); }
      cell(tr, p.crs || '—');
      cell(tr, p.n_points == null ? '—' : String(p.n_points), 'num');
      cell(tr, p.n_observations == null ? '—' : String(p.n_observations), 'num');
      cell(tr, when(archived ? p.archived_at : p.updated_at));
      cell(tr, when(p.last_opened_at));
      const td = document.createElement('td'); td.className = 'pm-actions';
      const bad = p.status && p.status !== 'ok';
      if (archived) {
        td.appendChild(btn('恢复', () => actions.restore(p)));
        td.appendChild(btn('永久删除', () => actions.purge(p), '需逐字输入工程名确认'));
      } else {
        if (!bad) td.appendChild(btn(mode === 'editor' ? '读取' : '打开', () => actions.open(p)));
        if (!bad) td.appendChild(btn('复制', () => actions.copy(p)));
        if (!bad) td.appendChild(btn('重命名', () => actions.rename(p)));
        if (!p.external && !p.current) td.appendChild(btn('归档', () => actions.archive(p), '可恢复'));
      }
      tr.appendChild(td); list.appendChild(tr);
    });
  }

  async function load() {
    const archived = !!arch.checked;
    const params = new URLSearchParams({sort: sort.value});
    if (q.value.trim()) params.set('q', q.value.trim());
    if (order.dataset.order) params.set('order', order.dataset.order);
    if (archived) params.set('archived', 'true');
    const data = await call('GET', A.list + '?' + params.toString());
    render(data.projects || [], archived);
    $('.pm-root').textContent = data.root ? '工程库：' + data.root : '';
    say((data.projects || []).length + ' 个' + (archived ? '已归档' : '') + '工程');
    if (!archived) {
      const r = await call('GET', A.recent + '?limit=5');
      recentBox.textContent = '';
      (r.recent || []).forEach((p) => {
        const b = btn(p.name, () => actions.open(p), '最近打开：' + when(p.last_opened_at));
        b.classList.add('pm-chip'); recentBox.appendChild(b);
      });
      recentBox.hidden = !(r.recent || []).length;
    } else { recentBox.hidden = true; }
  }
  const safeLoad = () => load().catch((e) => say(e.message, true));
  q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(safeLoad, 200); });
  sort.addEventListener('change', safeLoad);
  arch.addEventListener('change', safeLoad);
  order.addEventListener('click', () => {
    order.dataset.order = order.dataset.order === 'asc' ? 'desc' : (order.dataset.order === 'desc' ? '' : 'asc');
    order.textContent = order.dataset.order === 'asc' ? '升序' : (order.dataset.order === 'desc' ? '降序' : '默认顺序');
    safeLoad();
  });
  if (create) {
    $('.pm-new').addEventListener('click', async () => {
      const name = create.querySelector('.pm-new-name').value.trim();
      const crs = create.querySelector('.pm-new-crs').value.trim();
      if (!name) { say('请先写工程名', true); return; }
      try {
        await call('POST', '/api/library/projects', {name, crs: crs || null, open: true});
        say('已新建并打开 ' + name + '，正在刷新页面…'); setTimeout(() => location.reload(), 300);
      } catch (e) { say(e.message, true); }
    });
  }
  root.addEventListener('toggle', () => { if (root.open && !root.dataset.loaded) { root.dataset.loaded = '1'; safeLoad(); } });
  window.ctrlnetProjectPanel = {reload: safeLoad, mode};
  if (root.open) { root.dataset.loaded = '1'; safeLoad(); }
})();
