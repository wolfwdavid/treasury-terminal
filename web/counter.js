'use strict';
// Counter (Chinatown demo). Talks to /api/counter; falls back to a read-only fixture when the API is down.
const API = '/api/counter';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// Missing money stays visibly missing; never rendered as $0.
const usd = n => n == null ? 'unknown' : (n < 0 ? '-' : '') + '$' + Math.abs(n).toLocaleString('en-US', { maximumFractionDigits: 2 });
const BCP47 = { yue: 'zh-HK', cmn: 'zh-CN', en: 'en-US' };
const CHIPS = {
  yue: ['今日賣咗幾多？', '叫咗幾多貨？送貨確認咗未？', '我買唔買得起150蚊嘅貨？交租前夠唔夠？'],
  cmn: ['今天卖了多少？', '我买得起这批150块的货吗？房租前够不够？'],
  en: ['What did we sell today?', 'What was ordered? Is delivery confirmed?', 'Can I afford a $150 order before rent?'],
};
const PH = { yue: '問下個助手…', cmn: '问问助手…', en: 'Ask about sales, orders, rent…' };
const C = { state: null, offline: false, lang: 'yue', rec: null, listening: false, step: 0 };
// guided start: 0 = only the guide card, 1 = + totals and chat, 2 = everything
try { C.step = Math.min(2, Number(localStorage.getItem('ctr_step')) || 0); } catch { /* storage blocked */ }
function setStep(n) { C.step = n; try { localStorage.setItem('ctr_step', String(n)); } catch { /* ignore */ } renderGuide(); }
function renderGuide() {
  document.querySelectorAll('[data-min]').forEach(n => { n.hidden = C.step < Number(n.dataset.min); });
  $('more').textContent = C.step >= 2 ? 'SIMPLE VIEW' : 'SHOW EVERYTHING';
  const q = (C.state?.events ?? []).filter(e => e.type !== 'correction' && e.review_state === 'unresolved' && e.type !== 'supplier_order');
  if (q.length) {
    $('guide-msg').textContent = 'I think I saw a sale at the counter. Can you confirm the amount?';
    $('guide-ev').innerHTML = evHtml(q[0], `<div class="acts"><input type="number" min="0" step="0.01" inputmode="decimal" placeholder="$ amount" aria-label="Confirmed amount" value="${q[0].amount ?? ''}">
      <button class="btn ok" data-act="confirm">CONFIRM</button><button class="btn danger" data-act="reject">NOT A SALE</button></div>`).replace(/id="ev-/, 'id="g-ev-');
  } else {
    $('guide-msg').textContent = C.step ? `All caught up. Confirmed sales today: ${usd(C.state?.totals?.confirmed_sales)}. Ask me anything about today.` : 'Watching the counter. Nothing to confirm yet.';
    $('guide-ev').innerHTML = '';
  }
}
try { C.lang = BCP47[localStorage.getItem('ctr_lang')] ? localStorage.getItem('ctr_lang') : 'yue'; } catch { /* storage blocked */ }

async function call(path, body) {
  // static hosting (GitHub Pages): the same engine runs in the browser (counter-local.js)
  if (C.offline && window.CounterLocal) return window.CounterLocal.handle(path, body);
  let r;
  try { r = await fetch(API + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); }
  catch (e) { if (window.CounterLocal) { C.offline = true; return window.CounterLocal.handle(path, body); } throw e; }
  // static host (GitHub Pages answers 404/405 to API calls): switch to the in-browser engine instead of failing
  if ([404, 405, 501].includes(r.status) && window.CounterLocal) { C.offline = true; return window.CounterLocal.handle(path, body); }
  if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 160)}`);
  return r.json();
}
async function load() {
  try { C.state = await call('/state'); C.offline = false; }
  catch {
    C.offline = true;
    try { C.state = window.CounterLocal ? await window.CounterLocal.handle('/state') : C.state ?? await (await fetch('fixtures/counter_state.json')).json(); } catch { C.state = null; }
  }
  render();
}
// Every mutation re-reads /state so totals always come from the server.
async function act(path, body, errEl) {
  if (C.offline && !window.CounterLocal) { if (errEl) errEl.textContent = 'API offline: fixture view is read-only.'; return null; }
  try { const r = await call(path, body); await load(); return r; }
  catch (e) { if (errEl) errEl.textContent = e.message; else alert(e.message); return null; }
}

const corrections = () => (C.state?.events ?? []).filter(e => e.type === 'correction' && e.corrects);
function amountHtml(ev) {
  const fix = corrections().filter(c => c.corrects === ev.id).sort((a, b) => String(a.observed_at).localeCompare(String(b.observed_at))).pop();
  return fix ? `<span class="c-amt"><s>${usd(ev.amount)}</s>${usd(fix.amount)}</span> <span class="dim">corrected ${esc(String(fix.observed_at).slice(0, 16).replace('T', ' '))}</span>`
    : `<span class="c-amt">${usd(ev.amount)}</span>`;
}
function evHtml(ev, actions = '') {
  const qty = ev.quantity == null ? '' : `${ev.quantity} ${ev.unit && ev.unit !== ev.item ? esc(ev.unit) + ' ' : ''}`;
  return `<div class="c-ev" id="ev-${esc(ev.id)}" data-id="${esc(ev.id)}">
    <div class="t"><span>${esc(ev.type.replace(/_/g, ' ').toUpperCase())} · ${qty}${esc(ev.item ?? 'item unknown')}</span>${ev.type === 'price_inquiry' ? `<span class="dim">quoted ${usd(ev.amount)} · not a sale</span>` : amountHtml(ev)}</div>
    <div class="o" lang="${esc(ev.language === 'cmn' ? 'zh-CN' : ev.language === 'yue' ? 'zh-HK' : 'en')}">${esc(ev.transcript_original)}</div>
    <div class="e">${esc(ev.transcript_en)}</div>
    <div class="m"><span class="c-src">${esc(ev.source?.label)}</span> ${esc(ev.source?.kind)}:${esc(ev.source?.ref)} · ${esc(ev.language)} · ${esc(String(ev.observed_at).slice(11, 16))} · <b>${esc(ev.review_state)}</b>${ev.due_date ? ` · due ${esc(ev.due_date)}` : ''}${ev.supplier ? ` · ${esc(ev.supplier)}` : ''}</div>
    ${actions}<div class="c-flash"></div></div>`;
}

function render() {
  const s = C.state;
  $('api-state').hidden = !C.offline;
  if (!s) { $('shop-name').textContent = 'No data (API and fixture unavailable)'; return; }
  $('shop-name').textContent = s.shop?.name ?? '—';
  $('shop-label').textContent = s.shop?.label ?? 'SYNTHETIC DEMO SHOP';
  const t = s.totals ?? {};
  $('sales').textContent = usd(t.confirmed_sales);
  $('unres').textContent = `${t.unresolved_count ?? '?'} UNRESOLVED`;
  $('cash').textContent = s.opening_cash == null ? 'MISSING' : usd(s.opening_cash);
  $('cash').className = s.opening_cash == null ? 'warn' : '';
  const evs = (s.events ?? []).filter(e => e.type !== 'correction');

  const queue = evs.filter(e => e.review_state === 'unresolved' && e.type !== 'supplier_order');
  $('review').innerHTML = queue.length ? queue.map(e => evHtml(e, `<div class="acts">
      <input type="number" min="0" step="0.01" inputmode="decimal" placeholder="$ amount" aria-label="Confirmed amount" value="${e.amount ?? ''}">
      <button class="btn ok" data-act="confirm">CONFIRM AMOUNT</button><button class="btn danger" data-act="reject">REJECT</button></div>`)).join('')
    : '<div class="c-empty">Nothing waiting for review.</div>';

  const orders = t.supplier_orders ?? [];
  $('orders').innerHTML = orders.length ? orders.map(o => `<div class="c-ev"><div class="t"><span>${esc(o.quantity ?? '?')} ${o.unit && o.unit !== o.item ? esc(o.unit) : ''} ${esc(o.item)}</span>
      <span class="${o.confirmed ? 'up' : 'warn'}">${o.confirmed === true ? 'DELIVERY CONFIRMED' : o.confirmed === false ? 'NOT CONFIRMED' : 'CONFIRMATION UNKNOWN'}</span></div></div>`).join('')
    : '<div class="c-empty">No supplier orders recorded.</div>';

  const obs = s.obligations ?? [];
  $('obligations').innerHTML = obs.length ? obs.map(o => `<div class="c-ev"><div class="t"><span>${esc(o.label)} · due ${esc(o.due_date)}</span><span class="c-amt">${usd(o.amount)}</span></div></div>`).join('')
    : '<div class="c-empty">No obligations recorded.</div>';

  $('history').innerHTML = evs.length ? evs.map(e => evHtml(e, `<div class="acts">
      ${e.source?.kind === 'staged_clip' ? '<button class="btn" data-act="play">▶ PLAY STAGED CLIP</button>' : ''}
      ${e.type === 'sale' && e.review_state === 'confirmed' ? '<input type="number" min="0" step="0.01" inputmode="decimal" placeholder="$ new" aria-label="Corrected amount"><button class="btn ghost" data-act="correct">CORRECT</button>' : ''}</div>`)).join('')
    : '<div class="c-empty">No counter events yet.</div>';

  const cov = s.coverage ?? {};
  $('coverage').textContent = `${String(cov.from ?? '?').slice(11, 16)}–${String(cov.to ?? '?').slice(11, 16)}${(cov.gaps ?? []).length ? ` · ${cov.gaps.length} gap(s)` : ''}`;
  renderLang();
  renderGuide();
}

function renderLang() {
  document.querySelectorAll('.c-langs button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.lang === C.lang)));
  $('chips').innerHTML = CHIPS[C.lang].map(q => `<button type="button">${esc(q)}</button>`).join('');
  $('ask-q').placeholder = PH[C.lang];
  $('ask-q').lang = BCP47[C.lang];
  $('mic').setAttribute('aria-pressed', String(C.listening));
  orb(C.listening ? 'listening' : null);
}

// Android lists voices late (voiceschanged) and as zh_CN / cmn-Hans-CN / yue-HK; keep a cache and normalise tags
let VOICES = [];
if ('speechSynthesis' in window) {
  const loadVoices = () => { VOICES = speechSynthesis.getVoices(); };
  loadVoices(); speechSynthesis.addEventListener?.('voiceschanged', loadVoices);
}
const norm = s => String(s || '').toLowerCase().replaceAll('_', '-');
function pickVoice(lang) {
  const vs = VOICES.length ? VOICES : speechSynthesis.getVoices(), tag = BCP47[lang].toLowerCase();
  const exact = vs.find(v => norm(v.lang) === tag)
    ?? (lang === 'yue' ? vs.find(v => /yue|cantonese|粵|粤/i.test(v.lang + v.name)) : null)
    ?? (lang === 'cmn' ? vs.find(v => /^cmn|zh-hans|zh-cn|普通话|mandarin/i.test(norm(v.lang) + ' ' + v.name)) : null);
  if (exact) return { voice: exact, note: '' };
  const near = vs.find(v => v.lang?.toLowerCase().startsWith(tag.slice(0, 2)));
  return { voice: near ?? null, note: lang === 'yue' ? `No Cantonese (zh-HK) voice installed; speaking with ${near ? near.name : 'the default voice'}.` : '' };
}
function speak(text) {
  if (!('speechSynthesis' in window) || !text) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text), { voice, note } = pickVoice(C.lang);
  u.lang = BCP47[C.lang]; if (voice) u.voice = voice;
  $('voice-note').textContent = note;
  u.onstart = () => orb('speaking'); u.onend = u.onerror = () => orb(null);
  setTimeout(() => { if (!speechSynthesis.speaking) orb(null); }, 30000); // Android sometimes never fires onend
  speechSynthesis.speak(u);
}
// Android Chrome only speaks after a user gesture has started speech once: prime it on the first tap
let primed = false;
document.addEventListener('pointerdown', () => {
  if (primed || !('speechSynthesis' in window)) return;
  primed = true; const u = new SpeechSynthesisUtterance(' '); u.volume = 0; speechSynthesis.speak(u);
}, { capture: true });
function toggleMic() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { $('voice-note').textContent = 'Voice input needs Chrome or Edge (on Android: Chrome). Type or tap a question instead.'; return; }
  if (C.listening) { C.rec?.stop(); return; }
  const rec = new SR();
  Object.assign(rec, { lang: BCP47[C.lang], interimResults: true, maxAlternatives: 1, continuous: false });
  let sent = false, last = '';  // Android can deliver the final result twice, or end with only an interim one
  const send = t => { if (!sent && t.trim()) { sent = true; ask(t); } };
  rec.onresult = e => { const r = e.results[e.results.length - 1]; last = r[0].transcript; $('ask-q').value = last; if (r.isFinal) send(last); };
  rec.onerror = e => { $('voice-note').textContent = e.error === 'not-allowed' ? 'Microphone permission denied: allow it in the browser’s site settings.' : e.error === 'no-speech' ? 'Didn’t catch that. Tap the orb and try again.' : `Mic: ${e.error}`; };
  rec.onend = () => { C.listening = false; renderLang(); send(last); };
  C.rec = rec; C.listening = true; renderLang();
  window.speechSynthesis?.cancel();
  rec.start();
}

// voice orb states: listening | thinking | speaking | idle
const ORB_TXT = { listening: 'LISTENING…', thinking: 'THINKING…', speaking: 'SPEAKING' };
function orb(state) {
  $('mic').classList.remove('listening', 'thinking', 'speaking');
  if (state) $('mic').classList.add(state);
  $('orb-state').textContent = ORB_TXT[state] ?? 'TAP TO SPEAK';
}
async function ask(question) {
  if (!question.trim()) return;
  const thread = $('answer');
  thread.insertAdjacentHTML('beforeend', `<div class="b me" lang="${BCP47[C.lang]}">${esc(question)}</div>`);
  thread.insertAdjacentHTML('beforeend', '<div class="b bot"><span class="dots"><i></i><i></i><i></i></span></div>');
  const box = thread.lastElementChild; $('ask-q').value = '';
  box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  if (C.offline && !window.CounterLocal) { box.innerHTML = '<div class="c-miss">API offline: answers are computed on the server, so none is shown here.</div>'; return; }
  orb('thinking');
  try {
    const r = await call('/ask', { question, lang: C.lang });
    const ids = r.supporting_event_ids ?? [], miss = r.missing ?? [];
    const figs = Object.entries(r.figures ?? {}).filter(([, v]) => typeof v !== 'object' || v === null);
    orb(null);
    box.innerHTML = `<div class="c-ans"><div class="a" lang="${BCP47[C.lang]}">${esc(r.answer)}</div>
      ${r.answer_en && C.lang !== 'en' ? `<div class="en">EN: ${esc(r.answer_en)}</div>` : ''}
      ${miss.length ? `<div class="c-miss">MISSING: ${miss.map(m => esc(m.replace(/_/g, ' '))).join(', ')}. Not treated as zero.</div>` : ''}
      ${figs.length ? `<div class="dim">${figs.map(([k, v]) => `${esc(k.replace(/_/g, ' '))}: <b>${typeof v === 'number' ? (/count/.test(k) ? v : usd(v)) : esc(v ?? 'unknown')}</b>`).join(' · ')}</div>` : ''}
      ${ids.length ? `<div class="c-chips">${ids.map(i => `<button type="button" class="c-chip" data-ev="${esc(i)}">${esc(i)}</button>`).join('')}</div>` : ''}</div>`;
    speak(r.answer);
    box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (e) { orb(null); box.innerHTML = `<div class="c-miss">${esc(e.message)}</div>`; }
}
function highlight(id) {
  document.querySelectorAll('.c-ev.hl').forEach(n => n.classList.remove('hl'));
  const n = document.querySelector(`#history [data-id="${CSS.escape(id)}"]`) ?? document.getElementById('ev-' + id);
  if (n) { showPane(n.closest('.c-pane')?.id); n.classList.add('hl'); n.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
}

async function onEventAction(btn) {
  const card = btn.closest('.c-ev'), id = card.dataset.id, flash = card.querySelector('.c-flash');
  const ev = C.state.events.find(e => e.id === id), input = card.querySelector('input');
  const amt = input?.value === '' || input == null ? null : Number(input.value);
  if (btn.dataset.act === 'play') {
    const before = C.state.totals?.confirmed_sales, n = C.state.events.length;
    // Same dedupe_key as the recorded event: the server must return the existing event, not add one.
    if (await act('/events', ev, flash) == null) return;
    const after = C.state.totals?.confirmed_sales, added = C.state.events.length - n;
    const f = document.querySelector(`#history [data-id="${CSS.escape(id)}"] .c-flash`);
    if (f) f.textContent = `Replayed ${ev.source.ref}: ${added ? `${added} new event(s)` : 'already recorded, no new event'} · confirmed sales ${usd(before)} → ${usd(after)}`;
  } else if (btn.dataset.act === 'confirm') {
    if (amt == null || !(amt >= 0)) { flash.textContent = 'Enter the amount actually received before confirming.'; return; }
    if (await act(`/events/${encodeURIComponent(id)}/review`, { state: 'confirmed', amount: amt }, flash) != null && C.step < 1) setStep(1);
  } else if (btn.dataset.act === 'reject') {
    if (await act(`/events/${encodeURIComponent(id)}/review`, { state: 'rejected' }, flash) != null && C.step < 1) setStep(1);
  } else if (btn.dataset.act === 'correct') {
    if (amt == null || !(amt >= 0)) { flash.textContent = 'Enter the corrected amount.'; return; }
    await act(`/events/${encodeURIComponent(id)}/correct`, { amount: amt }, flash);
  }
}

document.addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.act) onEventAction(b);
  else if (b.dataset.lang) { C.lang = b.dataset.lang; try { localStorage.setItem('ctr_lang', C.lang); } catch { /* ignore */ } renderLang(); }
  else if (b.dataset.ev) highlight(b.dataset.ev);
  else if (b.closest('#chips')) { $('ask-q').value = b.textContent; ask(b.textContent); }
});
$('ask-form').addEventListener('submit', e => { e.preventDefault(); ask($('ask-q').value); });
$('mic').addEventListener('click', toggleMic);
$('rec').addEventListener('click', () => { const on = $('rec').getAttribute('aria-pressed') !== 'true'; $('rec').setAttribute('aria-pressed', String(on)); $('rec').textContent = on ? '● REC' : 'PAUSED'; });
$('unres').addEventListener('click', () => { showPane('review-sec'); $('review-sec').scrollIntoView({ behavior: 'smooth' }); });
// phone: one records pane at a time (tabs); desktop shows all panes
function showPane(id) {
  if (!id) return;
  document.querySelectorAll('.c-tabs [data-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === id)));
  document.querySelectorAll('.c-pane').forEach(p => p.classList.toggle('on', p.id === id));
}
document.querySelectorAll('.c-tabs [data-tab]').forEach(b => b.addEventListener('click', () => showPane(b.dataset.tab)));
showPane('review-sec');
$('cash-rm').addEventListener('click', () => act('/opening_cash', { amount: null }));
$('cash-set').addEventListener('click', () => act('/opening_cash', { amount: 500 }));
$('reset').addEventListener('click', async () => { if (await act('/reset', {}) != null) { $('answer').innerHTML = ''; setStep(0); } });
$('more').addEventListener('click', () => setStep(C.step < 2 ? 2 : (C.state?.totals?.unresolved_count ? 0 : 1)));
if ('speechSynthesis' in window) speechSynthesis.getVoices(); // warm the async voice list
function paintTheme() { const l = document.documentElement.dataset.theme === 'light'; $('theme').textContent = l ? '☾' : '☀'; document.querySelector('meta[name=theme-color]')?.setAttribute('content', l ? '#f5f5f7' : '#05070b'); }
$('theme').addEventListener('click', () => {
  const l = document.documentElement.dataset.theme !== 'light';
  if (l) document.documentElement.dataset.theme = 'light'; else delete document.documentElement.dataset.theme;
  try { localStorage.setItem('ctr_theme', l ? 'light' : 'dark'); } catch { /* ignore */ }
  paintTheme();
});
paintTheme();
load();
