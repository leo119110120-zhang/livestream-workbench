/* Motion decorates the rendered values. No animation is an action or a source of data. */
(() => {
  'use strict';
  const reduce = matchMedia('(prefers-reduced-motion: reduce)');
  const segments = '[data-segments], .segments, #recent, .tabs, .report-tabs, .k-tabs, .graphics-kinds';
  const cards = '[data-glass], .card, .panel, .flow-node, .orbit-stat, .schedule-host';
  const digits = '[data-roll], .kpi > strong, .schedule-host-actual > strong';

  // Separate X and Y springs keep existing hover transforms and hit areas intact.
  const presses = new WeakMap();
  document.addEventListener('click', event => {
    const target = event.target.closest('button, .primary, .flow-node, [role=button], .graphics-choice input');
    if (!target || reduce.matches || target.disabled || target.matches('.trend-point,.graphics-grip')) return;
    const item = target.closest('.graphics-choice') || target;
    presses.get(item)?.cancel();
    const force = item.matches('.flow-node,.rank,.schedule-event') ? .50 : 1;
    const frames = [[0, 0], [.16, 1], [.4, -.63], [.63, .29], [.83, -.12], [1, 0]];
    presses.set(item, item.animate(frames.map(([offset, amplitude]) => ({
      offset, easing: 'cubic-bezier(.33,0,.3,1)',
      scale: (1 + .054 * amplitude * force) + ' ' + (1 - .105 * amplitude * force),
    })), {duration: 465}));
  }, true);

  // One reflection, one geometry read per frame, no changes to the card's own content.
  const glint = document.createElement('div');
  glint.className = 'kin-glint';
  glint.setAttribute('aria-hidden','true');
  document.body.append(glint);
  let hovered, point, lightFrame;
  function hideLight() {
    cancelAnimationFrame(lightFrame);
    hovered = point = lightFrame = null;
    glint.classList.remove('lit');
  }
  function moveLight() {
    lightFrame = null;
    const {card,x,y} = point;
    if (!card.isConnected) return hideLight();
    const box = card.getBoundingClientRect();
    if (hovered !== card) {
      const style = getComputedStyle(card);
      glint.style.borderRadius = style.borderRadius;
      glint.style.clipPath = style.clipPath;
      hovered = card;
    }
    glint.style.transform = 'translate3d(' + box.left + 'px,' + box.top + 'px,0)';
    glint.style.width = box.width + 'px';
    glint.style.height = box.height + 'px';
    glint.style.setProperty('--kx', (x - box.left) + 'px');
    glint.style.setProperty('--ky', (y - box.top) + 'px');
    glint.classList.add('lit');
  }
  document.addEventListener('pointermove', event => {
    if (reduce.matches || event.pointerType === 'touch') return;
    const card = event.target.closest(cards);
    if (!card || event.buttons) {
      if (point) hideLight();
      return;
    }
    point = {card, x:event.clientX, y:event.clientY};
    if (!lightFrame) lightFrame = requestAnimationFrame(moveLight);
  }, {passive:true});
  document.addEventListener('pointerleave',hideLight);
  document.addEventListener('scroll',hideLight,true);
  window.addEventListener('blur',hideLight);

  // The dashboard rebuilds some chart panels on selection. Keep those pill positions
  // by chart name, otherwise let state follow the actual DOM element.
  const pillPositions = new WeakMap(), chartPositions = new Map();
  const sizeWatch = new ResizeObserver(() => schedule());
  function placePill(group) {
    const active = group.querySelector(':scope > [aria-pressed=true], :scope > [aria-selected=true], :scope > label:has(input:checked)');
    if (!active || !active.offsetWidth || reduce.matches) {
      group.classList.remove('kin-pills','kin-slide');
      return;
    }
    if (!pillPositions.has(group)) sizeWatch.observe(group);
    group.classList.add('kin-pills');
    const chart = group.closest('.chart')?.className;
    const old = pillPositions.get(group) || chartPositions.get(chart);
    // Offset metrics deliberately ignore the button's press animation.
    const index = Array.prototype.indexOf.call(group.children, active);
    const inset = group.matches('.tabs') ? 8 : 0;
    const next = {x:active.offsetLeft, y:active.offsetTop + inset,
      w:active.offsetWidth, h:active.offsetHeight - inset * 2, index};
    if (old && pillPositions.has(group) && Object.keys(next).every(k => old[k] === next[k])) return;
    pillPositions.set(group, next);
    if (chart) chartPositions.set(chart, next);
    const set = (name,v) => group.style.setProperty('--kin-' + name, v);
    for (const k of ['x','y','w','h']) set(k,next[k]+'px');
    group.classList.remove('kin-slide');
    if (old && old.index !== index) {
      const x = old.x + old.w/2 - next.x - next.w/2;
      const y = old.y + old.h/2 - next.y - next.h/2;
      const stretch = Math.min(Math.abs(x) / next.w * .49, .7);
      const pose = (dx,dy,sx,sy) => 'translate('+dx+'px,'+dy+'px) scale('+sx+','+sy+')';
      set('start',pose(x,y,old.w/next.w,old.h/next.h));
      set('reach',pose(x*.48,y*.48,1+stretch,.91));
      set('bounce',pose(-x*.06,-y*.06,.94,1.05));
      void group.offsetWidth;
      group.classList.add('kin-slide');
    }
  }

  // Mask just the digits with CSS ranges. The real value, units, separators,
  // selection, keyboard copy and screen-reader output all stay in place.
  const mask = window.Highlight && CSS.highlights ? new Highlight() : null;
  if (mask) CSS.highlights.set('kin-mask',mask);
  const rolling = new Map(), previous = new WeakMap(), metricValues = new Map();
  function finish(el) {
    const run = rolling.get(el);
    if (!run) return;
    clearTimeout(run.timer);
    for (const [range,reel] of run.reels) {
      mask.delete(range);
      reel.remove();
    }
    el.classList.remove('kin-anchor');
    rolling.delete(el);
  }
  function roll(el) {
    const node = [...el.childNodes].find(n => n.nodeType === Node.TEXT_NODE && /\d/.test(n.data));
    const value = node?.data || '';
    if (previous.get(el) === value && (!rolling.has(el) || rolling.get(el).node === node)) return;
    finish(el);
    if (value && !el.getClientRects().length) return;
    const metric = el.closest('.kpi, .schedule-host');
    const key = metric && metric.parentNode.id + ':' + Array.prototype.indexOf.call(metric.parentNode.children,metric);
    const prior = previous.get(el) ?? metricValues.get(key);
    previous.set(el,value);
    if (key) metricValues.set(key,value);
    if (!value || value === prior || !mask || reduce.matches || value.length > 30) return;
    const box = el.getBoundingClientRect();
    if (box.bottom < 0 || box.top > innerHeight) return;
    if (getComputedStyle(el).position === 'static') el.classList.add('kin-anchor');
    const reels = [];
    const fragment = document.createDocumentFragment();
    for (let i = 0; i < value.length; i++) {
      const current = value[i];
      const before = prior?.[prior.length - value.length + i];
      if (!/\d/.test(current) || current === before) continue;
      const range = new Range();
      range.setStart(node,i);
      range.setEnd(node,i+1);
      const cell = range.getBoundingClientRect();
      if (!cell.height || !cell.width) continue;
      const reel = document.createElement('span');
      reel.className = 'kin-reel';
      reel.setAttribute('aria-hidden','true');
      const count = before && /\d/.test(before) ? (+current - +before + 10) % 10 : 5 + (i % 4);
      reel.dataset.reel = Array.from({length:count+1}, (_,j) => (+current + 10 - count + j) % 10).join('\n');
      reel.style.left = (cell.left - box.left - el.clientLeft) + 'px';
      reel.style.top = (cell.top - box.top - el.clientTop) + 'px';
      reel.style.width = (cell.width + 1) + 'px';
      reel.style.height = reel.style.lineHeight = cell.height + 'px';
      reel.style.setProperty('--kin-end', (-cell.height * count) + 'px');
      reel.style.setProperty('--kin-time', (570 + Math.min(i,9)*43) + 'ms');
      reels.push([range,reel]);
      mask.add(range);
      fragment.append(reel);
    }
    el.append(fragment);
    rolling.set(el,{node,reels,timer:setTimeout(() => finish(el),1000)});
  }

  let frame = 0;
  function schedule() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (hovered && !hovered.isConnected) hideLight();
      for (const el of rolling.keys()) if (!el.isConnected || reduce.matches) finish(el);
      document.querySelectorAll(segments).forEach(placePill);
      document.querySelectorAll(digits).forEach(roll);
      document.querySelectorAll('button:disabled,button.kin-busy').forEach(button => {
        button.classList.toggle('kin-busy', button.disabled && /…$/.test(button.textContent.trim()));
      });
    });
  }
  const watch = new MutationObserver(schedule);
  watch.observe(document.body,{subtree:true,childList:true,characterData:true,
    attributeFilter:['aria-pressed','aria-selected','hidden','disabled','checked']});
  document.addEventListener('change', schedule);
  window.addEventListener('resize',() => {
    hideLight();
    for (const el of rolling.keys()) finish(el);
    schedule();
  });
  reduce.addEventListener('change', () => { hideLight(); schedule(); });
  schedule();
})();
