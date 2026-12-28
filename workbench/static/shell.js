/* Eight native navigation links remain the source of truth for routes and selection. */
(() => {
  'use strict';
  const side = document.querySelector('.mast');
  const inner = side.querySelector('.mast-inner');
  const nav = side.querySelector('.workbench-nav');
  const routes = [...nav.querySelectorAll('a')];
  const current = nav.querySelector('[aria-current="page"]');
  const mobile = matchMedia('(max-width: 970px)');
  const narrow = matchMedia('(max-width: 1199px)');
  const groups = [
    ['运营总览', ['/today','/dashboard']],
    ['直播管理', ['/','/schedule','/review']],
    ['创作与资料', ['/scripts','/graphics','/knowledge']],
  ];
  const hints = {
    '/today': '逐场待办、开播准备', '/dashboard': '趋势、排名、来电、场观',
    '/': '导入截图、查重、写入飞书', '/schedule': '月历、工时、对账',
    '/review': '逐字稿、场次分析、主播改进', '/scripts': '口播、提词、草稿',
    '/graphics': '生图、素材、参考图', '/knowledge': '搜索资料、报价、产品',
  };
  const icon = key => '<svg class="shore-icon" aria-hidden="true"><use href="/shore-icons.svg#' + key + '"/></svg>';
  const create = (tag, css, html) => {
    const node = document.createElement(tag);
    node.className = css;
    node.innerHTML = html;
    if (tag === 'button') node.type = 'button';
    return node;
  };
  const toolbar = create('div', 'desk-bar', '');
  const location = create('div', 'desk-location', '');
  const toggle = create('button', 'desk-tool desk-toggle', '');
  const clock = create('time', 'desk-time', '');
  const tools = inner.querySelector('.tools');
  const settings = tools?.querySelector('#settings') || create('a', 'desk-settings', icon('settings-2') + '飞书设置');
  if (!tools) settings.href = '/?settings=feishu';
  settings.classList.add('desk-settings');
  settings.setAttribute('aria-label', '飞书设置');
  settings.title = '飞书设置';
  const search = create('button', 'desk-search', icon('search') + '<span>快速查找</span><kbd>Ctrl K</kbd>');
  const more = create('button', 'desk-more', icon('ellipsis') + '<span>更多</span>');
  const help = create('button', 'desk-tool', icon('circle-help'));
  help.title = '使用指南';
  help.setAttribute('aria-label', help.title);
  inner.querySelector('.brand').after(search);
  let category = '';
  for (const [group, paths] of groups) {
    nav.append(create('span', 'desk-caption', group));
    for (const path of paths) {
      const link = routes.find(a => a.pathname === path);
      if (!link) continue;
      if (link === current) category = group;
      const label = link.textContent.trim();
      link.title = label;
      link.dataset.name = label;
      link.setAttribute('aria-label', label);
      link.replaceChildren(link.querySelector('svg'), create('span', 'desk-label', label));
      nav.append(link);
    }
  }
  nav.append(more);
  if (!routes.slice(0,4).includes(current)) more.classList.add('selected');
  location.append(toggle, create('span','desk-category', category), create('span','desk-chevron',icon('chevron-right')),
    create('strong', 'desk-current', current.title));
  const utilities = create('div','desk-utilities','');
  if (tools) {
    const status = tools.querySelector('.cli');
    if (status) utilities.append(status);
    tools.remove();
  }
  utilities.append(clock, help);
  toolbar.append(location, utilities);
  side.after(toolbar);
  const range = document.querySelector('#orbit-range');
  if (range) {
    range.hidden = false;
    toolbar.insertBefore(range, utilities);
  }
  toolbar.prepend(search);
  const brand = inner.querySelector('.brand');
  toolbar.prepend(brand);
  const foot = create('div','desk-foot','');
  foot.append(settings, create('div','desk-place',icon('house') + '<span>本机运行</span>'));
  inner.append(foot);
  const format = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  });
  function tick() {
    const now = new Date();
    clock.dateTime = now.toISOString();
    clock.textContent = '北京时间  ' + format.format(now);
  }
  tick();
  setInterval(tick, 15000);

  let folded = true;
  try { folded = localStorage.getItem('livestream.nav.folded') !== '0'; } catch {}
  function syncLayout() {
    const compact = !mobile.matches && (folded || narrow.matches);
    document.body.classList.toggle('desk-compact', compact);
    toggle.title = narrow.matches ? '全部功能' : compact ? '展开侧栏' : '收起侧栏';
    toggle.setAttribute('aria-label', toggle.title);
    if (narrow.matches) {
      toggle.removeAttribute('aria-expanded');
      toggle.setAttribute('aria-haspopup', 'dialog');
    } else {
      toggle.removeAttribute('aria-haspopup');
      toggle.setAttribute('aria-expanded', String(!compact));
    }
    toggle.innerHTML = icon(narrow.matches ? 'menu' : compact ? 'panel-left-open' : 'panel-left-close');
    // Keep the registration settings button available on small screens.
    if (range) {
      if (mobile.matches) document.querySelector('.coast-hero').prepend(range);
      else toolbar.insertBefore(range, utilities);
    }
    if (mobile.matches) {
      inner.prepend(brand);
      inner.append(search);
      if (tools) inner.insertBefore(settings, search);
    } else {
      toolbar.prepend(brand, search);
      foot.prepend(settings);
    }
  }
  toggle.addEventListener('click', () => {
    if (narrow.matches) { openMenu(true); return; }
    folded = !folded;
    try { localStorage.setItem('livestream.nav.folded', folded ? '1' : '0'); } catch {}
    syncLayout();
    window.dispatchEvent(new Event('resize'));
  });
  mobile.addEventListener('change', syncLayout);
  narrow.addEventListener('change', syncLayout);
  syncLayout();

  const palette = create('dialog', 'desk-palette',
    '<div class="desk-query">' + icon('search') +
    '<input type="search" aria-label="搜索功能" autocomplete="off" placeholder="搜索页面或操作…">' +
    '<button type="button" class="desk-tool" aria-label="关闭菜单">' + icon('x') + '</button></div>' +
    '<div class="desk-results"></div><p class="desk-none" hidden>未找到相关功能，请试试「排班」或「素材」。</p>' +
    '<div class="desk-tips">↑ ↓ 选择　 Enter 打开　 Esc 关闭</div>');
  const guide = create('dialog', 'desk-guide',
    '<div class="dialog-head"><h2>使用指南</h2><button type="button" class="desk-tool" aria-label="关闭指南">' + icon('x') + '</button></div>' +
    '<div class="dialog-body"><h3>开播前</h3><p>在「直播排班」核对班次和月度目标。在「业务知识库」确认最新报价，再准备话术和封面。</p>' +
    '<h3>下播后</h3><p>把脱敏截图拖进「直播登记」，核对场次并确认后才写入飞书。已在其他渠道登记的场次，直接刷新飞书实播即可。</p>' +
    '<h3>复盘与统计</h3><p>排班页刷新当月工时。看板和复盘共用实播数据，可从「逐场明细」打开对应复盘。</p>' +
    '<p class="desk-guide-keys"><kbd>Ctrl K</kbd> 快速查找页面　<kbd>Esc</kbd> 关闭菜单</p></div>');
  guide.setAttribute('aria-label', '使用指南');
  for (const opener of [more, search, help]) opener.setAttribute('aria-haspopup','dialog');
  for (const dialog of [palette, guide]) {
    document.body.append(dialog);
    dialog.querySelector('button').addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', e => {
      if (e.target !== dialog) return;
      const bounds = dialog.getBoundingClientRect();
      if (e.clientX < bounds.left || e.clientX > bounds.right ||
          e.clientY < bounds.top || e.clientY > bounds.bottom) dialog.close();
    });
  }
  const query = palette.querySelector('input');
  const results = palette.querySelector('.desk-results');
  results.id = 'desk-results';
  query.setAttribute('aria-controls', results.id);
  let choices = [], cursor = 0;
  function select(index) {
    if (!choices.length) return;
    cursor = (index + choices.length) % choices.length;
    choices.forEach((choice, i) => choice.classList.toggle('pointed', i === cursor));
    choices[cursor].scrollIntoView({block:'nearest'});
    query.setAttribute('aria-activedescendant', choices[cursor].id);
  }
  function filter() {
    const term = query.value.trim().toLowerCase();
    query.removeAttribute('aria-activedescendant');
    choices = [...results.children].filter(item => {
      item.hidden = !item.textContent.toLowerCase().includes(term);
      return !item.hidden;
    });
    palette.querySelector('.desk-none').hidden = !!choices.length;
    select(0);
  }
  function openMenu(secondary = false) {
    if (document.querySelector('dialog[open]')) return;
    query.value = '';
    results.replaceChildren();
    const order = secondary ? [...routes.slice(4), ...routes.slice(0,4)] : routes;
    for (const [i,link] of order.entries()) {
      const row = create('a', 'desk-result', '');
      row.href = link.href;
      row.id = 'desk-route-' + i;
      row.append(link.querySelector('svg').cloneNode(true), create('span','',link.title),
        create('small','',hints[link.pathname]), create('span','desk-go',icon('arrow-right')));
      if (link === current) row.setAttribute('aria-current','page');
      results.append(row);
    }
    const config = create('a','desk-result',icon('settings-2') + '<span>飞书设置</span><small>连接、表头与时长格式</small>');
    config.id = 'desk-route-config';
    config.href = '/?settings=feishu';
    if (tools) config.addEventListener('click', e => { e.preventDefault(); palette.close(); settings.click(); });
    results.append(config);
    palette.setAttribute('aria-label', secondary ? (mobile.matches ? '更多功能' : '全部功能') : '快速查找');
    // Open the phone menu without summoning the software keyboard over its links.
    if (secondary) results.firstElementChild.autofocus = true;
    palette.showModal();
    filter();
    if (secondary) choices[0].focus();
    else query.focus();
  }
  query.addEventListener('input', filter);
  query.addEventListener('keydown', e => {
    if (e.isComposing || !choices.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault(); select(cursor + (e.key === 'ArrowDown' ? 1 : -1));
    } else if (e.key === 'Enter') {
      e.preventDefault(); choices[cursor].click();
    }
  });
  search.title = '快速查找 (Ctrl K)';
  search.setAttribute('aria-label','快速查找');
  search.setAttribute('aria-keyshortcuts','Control+k Meta+k');
  search.addEventListener('click', () => openMenu());
  more.addEventListener('click', () => openMenu(true));
  help.addEventListener('click', () => guide.showModal());
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && !e.isComposing) {
      if (document.querySelector('dialog[open]') && !palette.open) return;
      e.preventDefault();
      if (palette.open) palette.close();
      else openMenu();
    }
  });
})();
