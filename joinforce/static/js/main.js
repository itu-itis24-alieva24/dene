const toggle = document.getElementById('menu-toggle');
const navigation = document.getElementById('navigation');
const narrowScreen = window.matchMedia('(max-width: 860px)');

function syncNavigation() {
  const isOpen = document.body.classList.contains('nav-open');
  toggle.setAttribute('aria-expanded', String(isOpen));
  // A closed off-screen menu must not receive keyboard focus.
  navigation.inert = narrowScreen.matches && !isOpen;
}
function closeMenu(restoreFocus = false) {
  const focusInMenu = navigation.contains(document.activeElement);
  document.body.classList.remove('nav-open');
  syncNavigation();
  if (restoreFocus || focusInMenu) toggle.focus();
}
toggle.addEventListener('click', () => {
  document.body.classList.toggle('nav-open');
  syncNavigation();
  if (document.body.classList.contains('nav-open')) navigation.querySelector('a').focus();
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && document.body.classList.contains('nav-open')) closeMenu(true);
  if (event.key === 'Tab' && narrowScreen.matches && document.body.classList.contains('nav-open')) {
    const links = [...navigation.querySelectorAll('a, button')];
    const first = links[0];
    const last = links[links.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault(); last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault(); first.focus();
    }
  }
});
document.addEventListener('click', event => {
  if (!event.target.closest('#navigation') && !event.target.closest('#menu-toggle')) closeMenu();
});
narrowScreen.addEventListener('change', () => closeMenu());
syncNavigation();

for (const form of document.querySelectorAll('[data-roster-form]')) {
  const choices = [...form.querySelectorAll('input[name="user_ids"]')];
  const saved = JSON.parse(form.dataset.savedIds);
  const required = Number(form.dataset.required);
  const status = form.querySelector('.selection-status');
  const count = form.querySelector('[data-selection-count]');
  const message = form.querySelector('[data-selection-message]');
  const sameIds = (left, right) => left.length === right.length && left.every(id => right.includes(id));
  function updateSelection() {
    const selected = choices.filter(input => input.checked).map(input => Number(input.value));
    const dirty = !sameIds(selected, saved);
    const over = selected.length > required;
    count.textContent = `${selected.length}/${required} oyuncu seçili`;
    let text = dirty ? 'Kaydedilmemiş değişiklikler var.' : 'Seçimler kayıtlı kadroyla aynı.';
    if (over) text += ` ${selected.length - required} oyuncu fazla; kaydetmeden önce seçimi azalt.`;
    else if (selected.length < required) text += ` ${required - selected.length} oyuncu eksik.`;
    message.textContent = text;
    status.classList.toggle('is-dirty', dirty);
    status.classList.toggle('is-over', over);
  }
  form.addEventListener('change', updateSelection);
  form.addEventListener('reset', () => requestAnimationFrame(updateSelection));
  window.addEventListener('pageshow', updateSelection);
  updateSelection();
}

// Presentation-only controls; server-side authorization and validation stay authoritative.
document.getElementById('menu-close')?.addEventListener('click', () => closeMenu(true));
for (const b of document.querySelectorAll('[data-match-filter]')) b.addEventListener('click', () => {
 let count=0;
 document.querySelectorAll('[data-match-status]').forEach(row => {row.hidden=b.dataset.matchFilter!=='all' && row.dataset.matchStatus!==b.dataset.matchFilter;if(!row.hidden)count++;});
 document.querySelectorAll('[data-match-group]').forEach(group => {group.hidden=![...group.querySelectorAll('[data-match-status]')].some(row=>!row.hidden);});
 document.querySelectorAll('[data-match-filter]').forEach(button=>button.setAttribute('aria-pressed',String(button===b)));
 document.querySelector('[data-filter-count]').textContent=`${count} maç`;
 document.querySelector('[data-filter-empty]').hidden=count>0;
});
document.querySelector('[data-team-search]')?.addEventListener('input',event=>{
 const term=event.target.value.toLocaleLowerCase('tr');let count=0;
 document.querySelectorAll('[data-team-name]').forEach(row=>{row.hidden=!row.dataset.teamName.toLocaleLowerCase('tr').includes(term);if(!row.hidden)count++;});
 document.querySelector('[data-search-count]').textContent=`${count} takım gösteriliyor`;
});
document.querySelector('[data-copy-profile]')?.addEventListener('click',async()=>{
 const status=document.querySelector('[data-copy-status]');
 try {await navigator.clipboard.writeText(window.location.href);status.textContent='Profil bağlantısı kopyalandı.';}
 catch {status.textContent=`Bağlantı: ${window.location.href}`;}
});
for(const form of document.querySelectorAll('[data-score-preview]')) {
 const preview=form.querySelector('.score-preview');
 const update=()=>{const a=form.querySelector('[name=score1]');const b=form.querySelector('[name=score2]');
 if(!a.value||!b.value||!a.validity.valid||!b.validity.valid||Number(a.value)===Number(b.value)){preview.textContent='İki farklı, sıfır veya üzeri skor gir.';return;}
 const winner=Number(a.value)>Number(b.value)?form.dataset.team1:form.dataset.team2;
 preview.textContent=form.dataset.target==='şampiyonluk'?`Bu sonuçla ${winner} şampiyon olur.`:`Bu sonuçla ${winner}, ${form.dataset.target} eşleşmesine yükselir.`;
 };form.addEventListener('input',update);update();
}
document.querySelector('[data-clear-schedule]')?.addEventListener('change',e=>{
 const field=document.getElementById('scheduled_at');if(e.target.checked){field.dataset.previous=field.value;field.value='';field.readOnly=true;}else {field.readOnly=false;field.value=field.dataset.previous||'';}
});
const comparisonGame=document.querySelector('[data-comparison-select]');
comparisonGame?.addEventListener('change',()=>{const address=new URL(window.location.href);address.search='';address.searchParams.set('game_id',comparisonGame.value);window.location.assign(address);});
document.querySelector('.game-reload')?.addEventListener('click',()=>{for(const field of document.querySelectorAll('.comparison-picker select[name^=team_]'))field.disabled=true;});
