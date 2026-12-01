const panel = document.querySelector('.bracket-panel');
const tree = document.querySelector('[data-bracket-tree]');
const list = document.querySelector('[data-bracket-list]');
if (panel) {
 for (const button of panel.querySelectorAll('[data-bracket-view]')) button.addEventListener('click', () => {
  const isTree = button.dataset.bracketView === 'tree'; tree.hidden = !isTree; list.hidden = isTree;
  panel.querySelectorAll('[data-bracket-view]').forEach(b => b.setAttribute('aria-pressed', String(b === button)));
 });
 document.getElementById('bracket-round').addEventListener('change', event => {
  panel.querySelectorAll('[data-round]').forEach(round => { round.hidden = event.target.value !== 'all' && round.dataset.round !== event.target.value; });
 });
 const full = panel.querySelector('[data-bracket-fullscreen]');
 full.addEventListener('click', async () => {
  try { if (document.fullscreenElement) await document.exitFullscreen(); else await panel.requestFullscreen(); }
  catch { panel.classList.toggle('expanded-bracket'); full.textContent = panel.classList.contains('expanded-bracket') ? 'Görünümü kapat' : 'Tam ekran'; }
 });
 document.addEventListener('fullscreenchange', () => { full.textContent = document.fullscreenElement ? 'Tam ekrandan çık' : 'Tam ekran'; });
 document.addEventListener('keydown', e => { if(e.key==='Escape') {panel.classList.remove('expanded-bracket');if(!document.fullscreenElement) full.textContent='Tam ekran';} });
}

// Keep each connector attached to the actual match and destination side, even
// when names wrap, rounds are filtered or the panel changes size/fullscreen.
if (panel) {
 const columns = panel.querySelector('.bracket-columns');
 const svg = panel.querySelector('.bracket-connections');
 const ns = 'http://www.w3.org/2000/svg';
 let scheduled = false;
 function drawConnections() {
  scheduled = false;
  if (tree.hidden || !columns.getClientRects().length) return;
  const origin = columns.getBoundingClientRect();
  const width = columns.offsetWidth, height = columns.offsetHeight;
  svg.setAttribute('width', width); svg.setAttribute('height', height);
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  const cards = new Map([...columns.querySelectorAll('[data-match-id]')].map(card => [card.dataset.matchId, card]));
  const fragment = document.createDocumentFragment();
  for (const source of cards.values()) {
   const target = cards.get(source.dataset.nextMatch);
   if (!target || !source.getClientRects().length || !target.getClientRects().length) continue;
   const destination = target.querySelector(`[data-side="${source.dataset.nextSide}"]`);
   if (!destination) continue;
   const advanced = source.dataset.completed === 'true' && !!source.dataset.winner
     && destination.dataset.registrationId === source.dataset.winner;
   const winner = [...source.querySelectorAll('[data-side]')].find(side => side.dataset.registrationId === source.dataset.winner);
   const sides = [...source.querySelectorAll('[data-side]')];
   const from = advanced && winner ? winner.getBoundingClientRect()
     : {top:sides[0].getBoundingClientRect().top, bottom:sides[1].getBoundingClientRect().bottom};
   const to = destination.getBoundingClientRect();
   const x1 = source.getBoundingClientRect().right - origin.left;
   const y1 = (from.top + from.bottom) / 2 - origin.top;
   const x2 = target.getBoundingClientRect().left - origin.left;
   const y2 = (to.top + to.bottom) / 2 - origin.top;
   // Separate the two incoming vertical rails so bright paths never mask a
   // pending path that happens to share the same channel.
   const bend = x1 + (x2-x1) * (source.dataset.nextSide === '1' ? .38 : .68);
   const path = document.createElementNS(ns, 'path');
   path.setAttribute('d', `M ${x1} ${y1} H ${bend} V ${y2} H ${x2}`);
   path.setAttribute('class', `bracket-connection${advanced ? ' is-advanced' : ''}`);
   path.dataset.source = source.dataset.matchId; path.dataset.target = source.dataset.nextMatch;
   path.dataset.side = source.dataset.nextSide;
   fragment.appendChild(path);
   const tip = document.createElementNS(ns, 'path');
   tip.setAttribute('d', `M ${x2-6} ${y2-4} L ${x2} ${y2} L ${x2-6} ${y2+4} Z`);
   tip.setAttribute('class', `connection-tip${advanced ? ' is-advanced' : ''}`);
   fragment.appendChild(tip);
  }
  svg.replaceChildren(fragment);
 }
 const redraw = () => { if (!scheduled) { scheduled=true;requestAnimationFrame(drawConnections); } };
 const positions = new ResizeObserver(redraw);
 positions.observe(columns);
 columns.querySelectorAll('[data-match-id]').forEach(card => positions.observe(card));
 panel.addEventListener('click',redraw);
 panel.addEventListener('change',redraw);
 window.addEventListener('resize',redraw);
 document.addEventListener('fullscreenchange',redraw);
 document.fonts.ready.then(redraw);
 redraw();
}
