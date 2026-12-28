// Treasury Terminal UI. Every number comes from the snapshot / API; missing fields render as '—'.
const S = { snap: null, proposals: new Map(), runId: null, runPending: false, killed: false, tab: 'forecast', sort: { key: 'amount_usd', dir: -1 } };
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const ok = v => v != null && !Number.isNaN(Number(v));
const usd = v => !ok(v) ? '—' : Math.abs(v) >= 1e6 ? `$${(v / 1e6).toFixed(2)}M` : Math.abs(v) >= 1e3 ? `$${(v / 1e3).toFixed(0)}k` : `$${Number(v).toFixed(0)}`;
const num = (v, d = 2) => ok(v) ? Number(v).toFixed(d) : '—';
const pct = (v, d = 1) => ok(v) ? `${(v * 100).toFixed(d)}%` : '—';
const prob = v => ok(v) ? Number(v).toFixed(2) : '—';

async function getJSON(url, opts) {
  const r = await fetch(url, opts);
  const body = await r.json().catch(() => null);
  if (!r.ok) throw Object.assign(new Error(body?.detail ?? `${r.status} ${r.statusText}`), { status: r.status });
  return body;
}
// static hosting (GitHub Pages) has no API: say so instead of surfacing "405 Method Not Allowed"
const STATIC_MSG = 'This is the static demo (no server), so the agent, approvals and reset are off here. Run it locally for the full agent, or open the Counter page, which works fully in the browser.';
// `who` (an approver name or 'admin') picks the bearer token: typed once per tab, kept in sessionStorage, never shipped in this file
const tokKey = who => `tt_tok_${who}`;
const tokGet = who => { try { return sessionStorage.getItem(tokKey(who)); } catch { return null; } };
const tokSet = (who, t) => { try { t ? sessionStorage.setItem(tokKey(who), t) : sessionStorage.removeItem(tokKey(who)); } catch { /* storage blocked: asked again next time */ } };
const send = (url, body, tok) => getJSON(url, { method: 'POST', headers: { 'Content-Type': 'application/json', ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: JSON.stringify(body ?? {}) });
const post = (url, body, who) => S.live === false ? Promise.reject(new Error(STATIC_MSG))
  : send(url, body, who && tokGet(who))
      .catch(e => {
        if (who && (e.status === 401 || e.status === 403)) tokSet(who, null); // wrong or mismatched token: forget it
        if (who && e.status === 401) {
          const t = (prompt(`Access token for ${who}`) ?? '').trim();
          if (t) { tokSet(who, t); return send(url, body, t).catch(e2 => { if (e2.status === 401 || e2.status === 403) tokSet(who, null); throw e2; }); }
        }
        throw e;
      })
      .catch(e => { if (e.status === 405 || e.status === 404) throw new Error(STATIC_MSG); throw e; });

/* ---------------- boot ---------------- */
async function boot() {
  const t0 = performance.now();
  let snap, live = true;
  try { snap = await getJSON('/api/snapshot'); } catch { live = false; snap = await getJSON('fixtures/sample_snapshot.json').catch(() => ({})); }
  S.live = live;
  $('boot-list').innerHTML = [...(snap.sources ?? []), { label: live ? 'Snapshot API' : 'Offline fixture (API unreachable)', ok: live, stale: false }]
    .map((s, i) => `<li style="animation-delay:${i * 180}ms"><b class="${s.stale ? 'down' : s.ok ? 'up' : 'warn'}">${s.stale ? '[ !! ]' : s.ok ? '[ OK ]' : '[ ~~ ]'}</b>${esc(s.label ?? s.key)} <span class="dim">${esc(s.data_date ?? '')}</span></li>`).join('');
  setSnapshot(snap);
  loadProposals(); loadHealth(); connectStream();
  setTimeout(() => $('boot').classList.add('done'), Math.max(0, 1500 - (performance.now() - t0)));
}

function setSnapshot(snap) {
  S.snap = snap ?? {};
  for (const f of [renderTop, renderTicker, renderKpis, renderGauges, renderRates, renderDelta, renderAlerts, renderTab]) {
    try { f(); } catch (e) { console.warn('render failed', f.name, e); }
  }
}

/* ---------------- topbar ---------------- */
function renderTop() {
  const s = S.snap;
  $('asof').textContent = s.asof ?? '—';
  $('pills').innerHTML = (s.sources ?? []).map(src => {
    const cls = src.stale ? 'stale' : src.ok ? 'ok' : 'cache';
    const tag = src.stale ? 'STALE' : src.ok ? 'LIVE' : 'CACHE';
    return `<span class="pill ${cls}" title="${esc(src.label)} · data ${esc(src.data_date)}">${esc(src.key)} ${tag}</span>`;
  }).join('') + (S.live ? '' : '<span class="pill cache">FIXTURE</span>')
    + (S.atlas ? '<span class="pill ok" title="MongoDB Atlas: snapshots, invoices, audit chain">ATLAS</span>' : '');
  // static hosting (GitHub Pages): no server, so say so instead of LIVE
  if (!S.live) document.querySelector('.live').innerHTML = '<i class="dot" style="background:var(--warn)"></i>STATIC DEMO <span class="dim">SNAPSHOT</span> <b id="asof">' + esc(s.asof ?? '—') + '</b>';
}
function tickClock() {
  $('clock').textContent = new Date().toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour12: false });
}
async function loadHealth() {
  try {
    const h = await getJSON('/api/health');
    const p = h?.provider ?? h?.llm_provider ?? h?.llm ?? '—';
    // e.g. gemma4:e4b on ollama -> "GEMMA 4 · LOCAL · HYBRID"
    const name = String(h?.model ?? p).split(':')[0].replace(/([a-z])(\d)/i, '$1 $2').toUpperCase();
    $('llm').textContent = p === 'none' ? 'RULES' : [name, p === 'ollama' ? 'LOCAL' : 'CLOUD', h?.mode].filter(Boolean).join(' · ').toUpperCase();
    if (h?.killed) setKilled(true);
    if (h?.atlas && !S.atlas) { S.atlas = true; renderTop(); }
  } catch { $('llm').textContent = 'offline'; }
}

/* ---------------- ticker ---------------- */
function renderTicker() {
  const m = S.snap.market ?? {};
  const items = [];
  for (const [k, v] of Object.entries(m.rates ?? {})) items.push([k, `${num(v)}%`]);
  for (const [k, v] of Object.entries(m.tbills ?? {})) items.push([`${k.toUpperCase()} CEY`, `${num(v?.cey)}%`]);
  for (const [k, v] of Object.entries(m.fx_pairs ?? {})) items.push([k, num(v, k.endsWith('JPY') ? 2 : 4)]);
  for (const a of (S.snap.alerts ?? []).slice(0, 4)) items.push([a.tier, a.title]);
  const html = items.map(([k, v]) => `<span><b>${esc(k)}</b>${esc(v)}</span>`).join('');
  $('ticker-track').innerHTML = html + html; // duplicated for seamless loop
}

/* ---------------- left rail ---------------- */
function renderKpis() {
  const k = S.snap.kpis ?? {};
  const cells = [
    ['Operating Cash', usd(k.operating_cash), `buffer ${usd(k.buffer)}`],
    ['Runway', ok(k.coverage_weeks) ? `${num(k.coverage_weeks, 1)}w` : '—', 'cash / avg weekly disb.'],
    ['Idle Cash', usd(k.idle_cash), `investable ${usd(k.investable)}`],
    ['Blended Yield', ok(k.blended_yield) ? `${num(k.blended_yield)}%` : '—', 'ladder CEY'],
    ['Cash-at-Risk', usd(k.cash_at_risk), 'P5 min balance'],
    ['DSO / ADD', `${num(k.dso, 1)} / ${num(k.add, 1)}`, `best-possible ${num(k.bpdso, 1)}`],
    ['Next Payment Run', usd(k.next_payment_run_usd), k.next_payment_run_date ?? '—'],
    ['AP On Hold', usd(k.ap_held_usd), `POS 7d ${usd(k.pos_7d_sales)}`],
    ['Data Quality', ok(k.dq_score) ? `${num(k.dq_score, 0)} · ${k.dq_grade ?? '—'}` : '—',
      `${S.snap.quality?.overall?.n_failed_critical ?? '—'} critical checks failing`],
  ];
  $('kpis').innerHTML = cells.map(([l, v, s]) => `<div class="kpi"><div class="lbl">${l}</div><div class="v">${esc(v)}</div><div class="s">${esc(s)}</div></div>`).join('');
}

function gauge(label, value, shown, fill, amberAt, redAt, limitPos) {
  const cls = fill >= redAt ? 'red' : fill >= amberAt ? 'amber' : '';
  const w = ok(fill) ? Math.min(100, Math.max(0, fill * 100)) : 0;
  return `<div class="gauge"><div class="row"><span class="lbl">${label}</span><b>${esc(shown)}</b></div>
    <div class="meter"><i class="${cls}" style="width:${w}%"></i>${ok(limitPos) ? `<u style="left:${Math.min(100, limitPos * 100)}%"></u>` : ''}</div></div>`;
}
function renderGauges() {
  const k = S.snap.kpis ?? {}, pol = S.snap.policy ?? {}, sc = S.snap.scores ?? [];
  // coverage: risk rises as weeks fall toward policy minimum; meter shows risk = min/cov
  const minW = pol.min_buffer_weeks, cov = k.coverage_weeks;
  const covRisk = ok(minW) && ok(cov) && cov > 0 ? minW / cov : null;
  const varShare = ok(k.fx_var95) && k.operating_cash ? k.fx_var95 / k.operating_cash : null;
  const amts = sc.map(r => r.amount_usd ?? 0), tot = amts.reduce((a, b) => a + b, 0);
  const top5 = tot ? [...amts].sort((a, b) => b - a).slice(0, 5).reduce((a, b) => a + b, 0) / tot : null;
  const lc = k.low_conf_ar_share, lcMax = pol.max_low_conf_ar_share;
  $('gauges').innerHTML =
    gauge('Liquidity coverage', cov, ok(cov) ? `${num(cov, 1)}w (min ${minW ?? '—'})` : '—', covRisk, 0.5, 1, 1) +
    gauge('FX VaR95 / cash', varShare, `${usd(k.fx_var95)} · ${pct(varShare)}`, varShare == null ? null : varShare * 10, 0.5, 1) +
    gauge('AR top-5 concentration', top5, pct(top5), top5, 0.5, 0.7) +
    gauge('Low-confidence AR', lc, `${pct(lc)} (max ${pct(lcMax, 0)})`, ok(lc) && lcMax ? lc / lcMax * 0.8 : null, 0.6, 0.8, 0.8);
}

function renderRates() {
  const m = S.snap.market ?? {}, tr = m.trends ?? {};
  const arrow = t => t?.dir === 'up' ? '<span class="up">▲</span>' : t?.dir === 'down' ? '<span class="down">▼</span>' : '<span class="dim">■</span>';
  const rows = [
    ['SOFR', `${num(m.rates?.SOFR)}%`, 'sp-sofr', m.spark?.SOFR, null],
    ['EFFR', `${num(m.rates?.EFFR)}%`, null, null, null],
    ['13W CEY', `${num(m.tbills?.['13w']?.cey)}%`, 'sp-dtb3', m.spark?.DTB3, tr.DTB3],
    ['4W CEY', `${num(m.tbills?.['4w']?.cey)}%`, null, null, null],
    ['EURUSD', num(m.fx_pairs?.EURUSD, 4), 'sp-eur', m.spark?.EURUSD, tr.EURUSD],
    ['GBPUSD', num(m.fx_pairs?.GBPUSD, 4), null, null, null],
    ['USDJPY', num(m.fx_pairs?.USDJPY, 2), null, null, null],
  ];
  $('rates').innerHTML = rows.map(([l, v, id, , t]) => `<div class="rate"><span class="lbl">${l} ${t ? arrow(t) : ''}</span>${id ? `<div id="${id}" class="spark"></div>` : '<span></span>'}<span class="num">${esc(v)}</span></div>`).join('');
  rows.forEach(([, , id, data]) => id && Charts.spark(id, data, id === 'sp-eur' ? Charts.C.gold : Charts.C.cyan));
}

/* ---------------- center tabs ---------------- */
function renderTab() {
  ({ forecast: renderForecast, payables: renderPayables, intake: renderIntake, quality: renderQuality, scores: renderScores, variance: renderVariance, fx: renderFx, audit: renderAudit })[S.tab]?.();
}

function renderForecast() {
  const f = S.snap.forecast ?? {}, l = S.snap.ladder ?? {};
  const minWk = (f.weeks ?? []).find(w => w.week === f.min_week);
  $('fc-head').innerHTML = [
    ['Opening', usd(f.opening_cash)], ['Buffer', usd(f.buffer)], ['Cash-at-risk (P5 min)', usd(f.cash_at_risk)],
    ['Min week', f.min_week != null ? `W${f.min_week} ${minWk?.week_start ?? ''}` : '—'],
    ['Ladder', `${usd(l.total)} · +${usd(l.pickup_usd)}`], ['P(breach)', pct(l.p_breach)],
  ].map(([a, b]) => `<div class="stat"><span class="lbl">${a}</span><b>${esc(b)}</b></div>`).join('');
  Charts.forecast('ch-forecast', f);
}

const COLS = [
  ['customer_name', 'Customer'], ['invoice_id', 'Invoice'], ['amount_usd', 'Amount', 'n'], ['days_to_due', 'Due in', 'n'],
  ['p_lr', 'LR', 'n'], ['p_beta', 'Bayes (CI)'], ['p_surv', 'Survival', 'n'], ['rules_pts', 'Rules'], ['p_ens', 'Ensemble', 'n'], ['low_confidence', 'Flag'],
];
function renderScores() {
  const mm = S.snap.model_metrics ?? {};
  $('metrics').innerHTML = ['lr', 'beta', 'surv', 'rules', 'ens'].map(k =>
    `<div class="stat"><span class="lbl">${k.toUpperCase()} AUC / Brier</span><b class="${k === 'ens' ? 'gold' : ''}">${num(mm[k]?.auc, 3)} / ${num(mm[k]?.brier, 3)}</b></div>`).join('') +
    `<div class="stat"><span class="lbl">Holdout n</span><b>${esc(mm.n_holdout)}</b></div>`;
  const { key, dir } = S.sort;
  const rows = [...(S.snap.scores ?? [])].sort((a, b) => {
    const x = a[key], y = b[key];
    return (typeof x === 'string' ? String(x).localeCompare(y ?? '') : (x ?? -Infinity) - (y ?? -Infinity)) * dir;
  });
  const head = `<thead><tr>${COLS.map(([k, l, c]) => `<th data-k="${k}" class="${c ?? ''} ${k === key ? 'sorted' : ''}">${l}${k === key ? (dir > 0 ? ' ▲' : ' ▼') : ''}</th>`).join('')}</tr></thead>`;
  const body = rows.map(r => {
    const lo = r.beta_lo ?? 0, hi = r.beta_hi ?? 0;
    const due = r.days_to_due;
    return `<tr class="click" data-c="${esc(r.customer_id)}" data-i="${esc(r.invoice_id)}">
      <td>${esc(r.customer_name)}</td><td class="dim">${esc(r.invoice_id)}</td><td class="n">${usd(r.amount_usd)}</td>
      <td class="n ${due < 0 ? 'down' : ''}">${ok(due) ? `${due}d` : '—'}</td>
      <td class="n">${prob(r.p_lr)}</td>
      <td>${prob(r.p_beta)}<span class="ci" title="${prob(lo)}–${prob(hi)}"><i style="left:${lo * 100}%;width:${(hi - lo) * 100}%"></i><u style="left:${(r.p_beta ?? 0) * 100}%"></u></span></td>
      <td class="n">${prob(r.p_surv)}</td>
      <td><span class="grade g-${esc(r.grade)}">${esc(r.grade)}</span> <span class="dim">${num(r.rules_pts, 0)}</span></td>
      <td class="n"><b class="${r.p_ens < 0.5 ? 'down' : r.p_ens < 0.7 ? 'warn' : 'up'}">${prob(r.p_ens)}</b></td>
      <td>${r.low_confidence ? '<span class="flag">LOW-CONF</span>' : ''}</td></tr>`;
  }).join('');
  $('score-table').innerHTML = head + `<tbody>${body || '<tr><td colspan="10" class="empty">No open invoices scored</td></tr>'}</tbody>`;
}

function openDrawer(customerId, invoiceId) {
  const cust = (S.snap.trends?.customers ?? []).find(c => c.customer_id === customerId);
  const inv = (S.snap.scores ?? []).find(r => r.invoice_id === invoiceId);
  const name = cust?.name ?? inv?.customer_name ?? customerId;
  $('drawer-body').innerHTML = `
    <div class="lbl">Customer ${esc(customerId)}</div>
    <h3>${esc(name)}</h3>
    <div class="stat-row">
      <div class="stat"><span class="lbl">Status</span><b class="${cust?.status === 'alarm' ? 'down' : cust?.status === 'improving' ? 'up' : ''}">${esc(cust?.status?.toUpperCase())}</b></div>
      <div class="stat"><span class="lbl">Theil-Sen slope</span><b>${num(cust?.slope)} d/inv</b></div>
      <div class="stat"><span class="lbl">CUSUM alarm @</span><b>${cust?.alarm_idx != null ? `#${cust.alarm_idx + 1}` : '—'}</b></div>
      <div class="stat"><span class="lbl">Lead (invoices)</span><b>${esc(cust?.lead_invoices)}</b></div>
    </div>
    <div class="lbl">Invoice ${esc(invoiceId)} · ${usd(inv?.amount_usd)} · ensemble ${prob(inv?.p_ens)} · P(paid 30d) ${prob(inv?.p_paid_30d)}</div>
    <div class="rules">${(inv?.rules_fired ?? []).map(r => `<span>${esc(r)}</span>`).join('') || '<em class="dim">no rules fired</em>'}</div>`;
  $('drawer').hidden = false;
  if (cust) Charts.cusum('ch-cusum', cust); else $('ch-cusum').textContent = 'No trend history for this customer';
}

const REASON = { NO_WAREHOUSE_SIGNATURE: 'NO WAREHOUSE SIGNATURE', NO_DRIVER_SIGNATURE: 'NO DRIVER SIGNATURE', DUPLICATE: 'DUPLICATE', SHORT_SHIP: 'SHORT SHIP', PRICE_VARIANCE: 'PRICE VARIANCE', DATA_QUALITY: 'DATA QUALITY' };
function renderPayables() {
  const p = S.snap.payables ?? {}, t = p.totals ?? {}, inv = p.invoices ?? [];
  $('ap-head').innerHTML = [['Open AP', usd(t.open_usd)], ['On hold', usd(t.held_usd)], ['Next run', usd(t.next_run_usd)],
    ['Discounts taken', usd(t.discount_savings_usd)], ['Hurdle', ok(p.hurdle_pct) ? `${num(p.hurdle_pct)}%` : '—']]
    .map(([a, b]) => `<div class="stat"><span class="lbl">${a}</span><b>${esc(b)}</b></div>`).join('');
  $('ap-runs').innerHTML = (p.runs ?? []).map((r, i) => `<div class="run ${i ? '' : 'next'}"><span class="lbl">${esc(r.weekday)} ${esc(r.date)}</span>
    <b>${usd(r.total_usd)}</b><div class="dim">${esc(r.n_invoices)} invoices${r.discounts_usd ? ` · −${usd(r.discounts_usd)} disc.` : ''}</div>
    ${r.held_usd ? `<div class="down">${usd(r.held_usd)} held</div>` : ''}</div>`).join('') || '<div class="empty">No payables in snapshot.</div>';
  $('ap-held').innerHTML = '<thead><tr><th>Invoice</th><th>Vendor</th><th>Source</th><th class="n">Amount</th><th>Reason</th><th>Detail</th></tr></thead><tbody>' +
    inv.filter(i => i.hold).map(i => `<tr><td>${esc(i.invoice_no)}</td><td>${esc(i.vendor)}</td><td>${esc(i.source)}</td><td class="n">${usd(i.amount_usd)}</td>
      <td>${(i.exceptions ?? []).map(e => `<span class="reason">${esc(REASON[e.code] ?? e.code)}</span>`).join('')}</td>
      <td class="dim">${(i.exceptions ?? []).map(e => esc(e.detail)).join('; ')}</td></tr>`).join('') + '</tbody>';
  const disc = inv.filter(i => i.discount?.pct);
  const take = disc.filter(i => i.discount.take), apr = Math.max(...disc.map(i => i.discount.annualized_pct ?? 0), 0);
  $('ap-disc').innerHTML = [['Annualized return', disc.length ? `${num(apr)}%` : '—'], ['13w T-bill CEY', ok(p.tbill_13w_cey) ? `${num(p.tbill_13w_cey)}%` : '—'],
    ['Taking', `${take.length} / ${disc.length}`], ['Saved', usd(take.reduce((a, i) => a + i.discount.saving_usd, 0))]]
    .map(([a, b]) => `<div class="stat"><span class="lbl">${a}</span><b>${esc(b)}</b></div>`).join('');
  $('ap-disc-table').innerHTML = '<thead><tr><th>Invoice</th><th>Vendor</th><th class="n">Amount</th><th>Pay by</th><th class="n">Annualized</th><th class="n">Saving</th><th>Decision</th></tr></thead><tbody>' +
    disc.map(i => { const d = i.discount; return `<tr><td>${esc(i.invoice_no)}</td><td>${esc(i.vendor)}</td><td class="n">${usd(i.amount_usd)}</td><td>${esc(d.deadline)}</td>
      <td class="n">${ok(d.annualized_pct) ? `${num(d.annualized_pct)}%` : '—'}</td><td class="n">${usd(d.saving_usd)}</td>
      <td class="${d.take ? 'up' : 'dim'}">${d.take ? 'TAKE' : !d.eligible ? 'WINDOW CLOSED' : i.hold ? 'ON HOLD' : 'PASS'}</td></tr>`; }).join('') + '</tbody>';
}
function renderQuality() {
  const el = $('quality-mount');
  if (!window.QualityPanel) return;
  if (!el.dataset.mounted) { window.QualityPanel.mount(el, S.snap); el.dataset.mounted = '1'; }
  else window.QualityPanel.update(S.snap);
}
function renderIntake() {
  const el = $('intake-mount');
  if (!el.dataset.mounted && window.IntakePanel) { window.IntakePanel.mount(el); el.dataset.mounted = '1'; }
}

function renderVariance() {
  const v = S.snap.variance ?? {};
  $('var-head').innerHTML = [['WAPE', pct(v.wape)], ['Bias', pct(v.bias)]]
    .map(([a, b]) => `<div class="stat"><span class="lbl">${a}</span><b>${b}</b></div>`).join('');
  Charts.waterfall('ch-waterfall', v.waterfall);
  $('var-table').innerHTML = `<thead><tr><th>Week</th><th class="n">Forecast</th><th class="n">Actual</th><th class="n">Variance</th><th class="n">%</th></tr></thead><tbody>` +
    (v.weeks ?? []).map(w => `<tr><td>${esc(w.week_start)}</td><td class="n">${usd(w.forecast)}</td><td class="n">${usd(w.actual)}</td><td class="n ${w.variance < 0 ? 'down' : 'up'}">${usd(w.variance)}</td><td class="n">${pct(w.pct)}</td></tr>`).join('') + '</tbody>';
}

function renderFx() {
  const fx = S.snap.fx ?? {};
  $('fx-head').innerHTML = [['VaR95', usd(fx.var95)], ['VaR99', usd(fx.var99)], ['Horizon', fx.horizon_days != null ? `${fx.horizon_days}d` : '—'],
    ...(fx.exposure ?? []).map(e => [`${e.ccy} vol`, pct(e.vol_ann)])]
    .map(([a, b]) => `<div class="stat"><span class="lbl">${esc(a)}</span><b>${esc(b)}</b></div>`).join('');
  Charts.fxBars('ch-fx', fx.exposure);
}

async function renderAudit() {
  const tbl = $('audit-table'), badge = $('chain');
  try {
    const [a, v] = await Promise.all([getJSON('/api/audit'), getJSON('/api/audit/verify')]);
    const rows = Array.isArray(a) ? a : a?.entries ?? a?.items ?? [];
    tbl.innerHTML = `<thead><tr><th>Seq</th><th>Time</th><th>Actor</th><th>Type</th><th>Payload</th><th>Hash</th></tr></thead><tbody>` +
      rows.slice(-200).reverse().map(e => `<tr><td>${esc(e.seq)}</td><td class="dim">${esc(e.ts?.slice(11, 19))}</td><td>${esc(e.actor)}</td><td class="gold">${esc(e.type)}</td>
        <td title="${esc(JSON.stringify(e.payload))}">${esc(JSON.stringify(e.payload ?? {}).slice(0, 80))}</td><td class="dim">${esc(e.hash?.slice(0, 10))}</td></tr>`).join('') + '</tbody>';
    const good = v?.ok ?? v?.verified;
    badge.className = `badge ${good ? 'ok' : 'bad'}`;
    badge.textContent = good ? `CHAIN VERIFIED · ${rows.length} entries` : `CHAIN BROKEN @ seq ${v?.first_bad_seq ?? '—'}`;
  } catch {
    badge.className = 'badge'; badge.textContent = 'CHAIN —';
    tbl.innerHTML = '<tbody><tr><td class="empty">Audit log unavailable (API offline)</td></tr></tbody>';
  }
}

/* ---------------- right rail ---------------- */
function addStep(cls, label, html) {
  const d = document.createElement('div');
  d.className = `step ${cls}`;
  d.innerHTML = `<div class="k">${label}</div>${html}`;
  $('trace').append(d); $('trace').scrollTop = 1e9;
}
function onStep(msg) {
  const rid = msg?.run_id, st = msg; // msg.step is the step number, not a nested object
  // We send our own run_id; if the server ignores it, adopt the first run id seen while our POST is pending.
  if (rid && rid === S.clientRun) S.runId = rid;
  else if (S.runPending && !S.runId && rid) S.runId = rid;
  if (rid && S.runId && rid !== S.runId) return;
  if (st?.thought) addStep('thought', 'THOUGHT', esc(st.thought));
  if (st?.tool) addStep('tool', 'TOOL CALL', `<code>${esc(st.tool)}</code> <span class="dim">${esc(st.args_json ?? JSON.stringify(st.args ?? {}))}</span>`);
  const res = st?.result_summary ?? st?.observation ?? st?.result;
  if (res?.proposal_id) addStep(res.status === 'BLOCKED' ? 'err' : 'result', 'PROPOSAL', `<b>${esc(res.proposal_id)} ${esc(res.status)}</b> ${usd(res.params?.total)}` +
    (res.failed_checks ?? []).map(c => `<br>✗ ${esc(c.name)}: ${esc(c.detail)}`).join(''));
  else if (res != null) addStep('result', 'TOOL RESULT', esc((typeof res === 'string' ? res : JSON.stringify(res)).slice(0, 160) + '…'));
  if (st?.answer) { addStep('answer', 'ANSWER', esc(st.answer)); S.answered = true; speak(st.answer); }
}

/* ---------------- voice: browser speech recognition + synthesis (EN / Mandarin), no server or key ---------------- */
const VOICE = { lang: 'en', tts: true, rec: null, listening: false };
try { VOICE.lang = localStorage.getItem('tt_lang') === 'zh' ? 'zh' : 'en'; VOICE.tts = localStorage.getItem('tt_tts') !== '0'; } catch { /* storage blocked */ }
const BCP47 = { en: 'en-US', zh: 'zh-CN' };
function speak(text) {
  if (!VOICE.tts || !('speechSynthesis' in window) || !text) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(String(text).replace(/\[template answer[^\]]*\]/, ''));
  u.lang = BCP47[VOICE.lang];
  const v = speechSynthesis.getVoices().find(v => v.lang?.toLowerCase().startsWith(VOICE.lang === 'zh' ? 'zh' : 'en'));
  if (v) u.voice = v;
  u.rate = VOICE.lang === 'zh' ? 1 : 1.05;
  speechSynthesis.speak(u);
}
function renderVoice() {
  $('lang-btn').textContent = VOICE.lang === 'zh' ? '中文' : 'EN';
  $('tts-btn').textContent = VOICE.tts ? '🔊' : '🔇';
  $('tts-btn').setAttribute('aria-pressed', String(VOICE.tts));
  $('mic-btn').textContent = VOICE.listening ? '● REC' : 'MIC';
  $('mic-btn').setAttribute('aria-pressed', String(VOICE.listening));
  $('agent-input').placeholder = VOICE.lang === 'zh' ? '问财资助手…（例如：我们周四付多少钱？）' : 'Ask the treasury agent…';
}
function toggleMic() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { addStep('err', 'VOICE', 'Speech recognition needs Chrome or Edge.'); return; }
  if (VOICE.listening) { VOICE.rec?.stop(); return; }
  const rec = new SR();
  Object.assign(rec, { lang: BCP47[VOICE.lang], interimResults: true, maxAlternatives: 1, continuous: false });
  rec.onresult = e => {
    const r = e.results[e.results.length - 1];
    $('agent-input').value = r[0].transcript;
    if (r.isFinal) { const q = r[0].transcript; $('agent-input').value = ''; askAgent(q); }
  };
  rec.onerror = e => addStep('err', 'VOICE', esc(e.error === 'not-allowed' ? 'Microphone permission denied.' : e.error));
  rec.onend = () => { VOICE.listening = false; renderVoice(); };
  VOICE.rec = rec; VOICE.listening = true; renderVoice();
  speechSynthesis?.cancel?.();
  rec.start();
}
function saveVoice() { try { localStorage.setItem('tt_lang', VOICE.lang); localStorage.setItem('tt_tts', VOICE.tts ? '1' : '0'); } catch { /* ignore */ } }
async function askAgent(message) {
  if (!message.trim()) return;
  $('trace').innerHTML = '';
  addStep('', 'YOU', esc(message));
  const clientRun = `ui-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  Object.assign(S, { runId: null, clientRun, runPending: true, answered: false });
  try {
    const r = await post('/api/agent', { message, run_id: clientRun, lang: VOICE.lang });
    S.runId = r?.run_id ?? S.runId;
    if (!S.answered && r?.answer) { addStep('answer', 'ANSWER', esc(r.answer)); speak(r.answer); }
    for (const p of r?.proposals ?? []) upsertProposal(p);
    if (r?.proposal_ids?.length) loadProposals();
  } catch (e) { addStep('err', 'ERROR', esc(e.message)); }
  S.runPending = false;
}

async function loadProposals() {
  try {
    const r = await getJSON('/api/proposals');
    (Array.isArray(r) ? r : r?.proposals ?? []).forEach(p => S.proposals.set(p.id, p));
  } catch { /* API offline: keep what we have */ }
  renderProposals();
}
function upsertProposal(p, flash) {
  if (!p?.id) return;
  S.proposals.set(p.id, p); renderProposals(flash ? p.id : null);
}
function propAmount(p) {
  const pr = p.params ?? {};
  return pr.total ?? pr.amount ?? (pr.legs ?? []).reduce((a, l) => a + (l.amount ?? 0), 0) ?? null;
}
function renderProposals(flashId) {
  const list = [...S.proposals.values()].sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
  if (!list.length) { $('proposals').innerHTML = '<div class="empty">No proposals yet. Ask the agent.</div>'; return; }
  $('proposals').innerHTML = list.map(p => {
    const pr = p.params ?? {}, pol = p.policy ?? {};
    const legs = (pr.legs ?? []).map(l => `${esc(l.tenor)} ${usd(l.amount)}`).join(' · ');
    const canAct = p.status === 'PENDING_APPROVAL' && !S.killed;
    return `<div class="card ${p.id === flashId ? 'flash' : ''}" data-id="${esc(p.id)}">
      <div class="card-h"><b>${esc(String(p.kind ?? '').replace(/_/g, ' ').toUpperCase())} ${usd(propAmount(p))}</b><span class="chip st-${esc(p.status)}">${esc(p.status)}</span></div>
      ${legs ? `<div class="dim">${legs}</div>` : ''}
      <div>${esc(p.rationale)}</div>
      <ul class="checks">${(pol.checks ?? []).map(c => `<li><span class="${c.ok ? 'ok' : 'no'}">${c.ok ? '✓' : '✗'}</span><span>${esc(c.name)} <span class="dim">${esc(c.detail ?? '')}</span></span></li>`).join('')}</ul>
      <div class="dim">approvals ${(p.approvals ?? []).length}/${esc(p.approvals_required)} ${(p.approvals ?? []).map(a => esc(a.approver)).join(', ')} · by ${esc(p.created_by)}</div>
      ${(p.evidence_refs ?? []).length ? `<div class="dim">evidence: ${p.evidence_refs.map(esc).join(', ')}</div>` : ''}
      ${pr.email ? `<details><summary>Drafted email</summary><pre class="email">${esc(pr.email)}</pre></details>` : ''}
      ${canAct ? `<div class="card-actions"><select aria-label="Approver">${['Treasurer', 'CFO'].filter(r => !(p.approvals ?? []).some(a => a.approver === r)).map(r => `<option>${r}</option>`).join('')}</select>
        <button class="btn ok" data-act="approve">APPROVE</button><button class="btn danger" data-act="reject">REJECT</button></div>` : ''}
      <div class="err"></div></div>`;
  }).join('');
}
async function actOnProposal(card, act) {
  const id = card.dataset.id, approver = card.querySelector('select')?.value;
  try { upsertProposal(await post(`/api/proposals/${encodeURIComponent(id)}/${act}`, { approver }, approver), true); }
  catch (e) { card.querySelector('.err').textContent = `${act} failed: ${e.message}`; }
}

const DELTA_USD = new Set(['operating_cash', 'buffer', 'idle_cash', 'investable', 'cash_at_risk', 'fx_var95']);
function fmtDelta(x, v) {
  if (x.kind === 'customer') return v == null ? '—' : `P(on-time) ${typeof v === 'number' ? prob(v) : v}`;
  if (typeof v !== 'number') return v ?? '—';
  if (x.kind === 'fx') return num(v, x.subject.endsWith('JPY') ? 2 : 4);
  return DELTA_USD.has(x.subject) ? usd(v) : num(v, 1);
}
function renderDelta() {
  const d = S.snap.delta ?? [];
  $('delta').innerHTML = d.length ? d.map(x => `<div class="delta"><span class="chip tag-${esc(x.tag)}">${esc(x.tag)}</span><div><b>${esc(String(x.subject ?? '').replace(/_/g, ' '))}</b> <span class="dim">${esc(x.kind)}</span><br>${esc(fmtDelta(x, x.from))} → ${esc(fmtDelta(x, x.to))}${x.detail ? `<br><span class="dim">${esc(x.detail)}</span>` : ''}</div></div>`).join('')
    : '<div class="empty">No changes since last run</div>';
}
function renderAlerts() {
  const order = { FLASH: 0, PRIORITY: 1, ROUTINE: 2 };
  const a = [...(S.snap.alerts ?? [])].sort((x, y) => (order[x.tier] ?? 3) - (order[y.tier] ?? 3));
  $('alerts').innerHTML = a.length ? a.map(x => `<div class="alert"><span class="chip t-${esc(x.tier)}">${esc(x.tier)}</span><div><b>${esc(x.title)}</b><br><span class="dim">${esc(x.detail)}</span></div></div>`).join('')
    : '<div class="empty">No alerts</div>';
}

/* ---------------- kill / reset / lite / stream ---------------- */
function onReset() {
  S.proposals.clear(); renderProposals(); setKilled(false);
  $('trace').innerHTML = '';
  if (S.tab === 'audit') renderAudit();
}
function setKilled(on) {
  S.killed = on; $('kill-banner').hidden = !on; $('kill').disabled = on; renderProposals();
}
function setLite(on) {
  document.body.classList.toggle('lite', on); $('lite').setAttribute('aria-pressed', String(on));
  try { localStorage.setItem('tt-lite', on ? '1' : '0'); } catch { /* storage blocked */ }
}

function connectStream() {
  if (!window.EventSource) return;
  const es = new EventSource('/api/stream');
  const on = (ev, fn) => es.addEventListener(ev, e => { try { fn(JSON.parse(e.data)); } catch (err) { console.warn(ev, err); } });
  on('snapshot', d => { S.live = true; setSnapshot(d); });
  on('agent_step', onStep);
  on('proposal', p => upsertProposal(p, true));
  on('audit', () => S.tab === 'audit' && renderAudit());
  on('tick', d => { if (d && S.snap) { S.snap.market = { ...S.snap.market, ...d }; renderTicker(); renderRates(); } });
  on('kill', () => setKilled(true));
  on('reset', onReset);
  es.onerror = () => { if (!S.live) es.close(); }; // fixture mode: no server, stop retrying
}

/* ---------------- wiring ---------------- */
document.querySelector('.tabs').addEventListener('click', e => {
  const b = e.target.closest('button[data-tab]'); if (!b) return;
  S.tab = b.dataset.tab;
  document.querySelectorAll('.tabs button').forEach(x => x.classList.toggle('on', x === b));
  document.querySelectorAll('.pane').forEach(p => p.classList.toggle('on', p.dataset.pane === S.tab));
  renderTab();
});
$('score-table').addEventListener('click', e => {
  const th = e.target.closest('th[data-k]');
  if (th) { const k = th.dataset.k; S.sort = { key: k, dir: S.sort.key === k ? -S.sort.dir : -1 }; return renderScores(); }
  const tr = e.target.closest('tr[data-c]'); if (tr) openDrawer(tr.dataset.c, tr.dataset.i);
});
$('drawer-close').onclick = () => { $('drawer').hidden = true; };
$('drawer').addEventListener('click', e => { if (e.target.id === 'drawer') $('drawer').hidden = true; });
addEventListener('keydown', e => { if (e.key === 'Escape') $('drawer').hidden = true; });
$('lang-btn').addEventListener('click', () => { VOICE.lang = VOICE.lang === 'en' ? 'zh' : 'en'; saveVoice(); renderVoice(); });
$('tts-btn').addEventListener('click', () => { VOICE.tts = !VOICE.tts; if (!VOICE.tts) speechSynthesis?.cancel?.(); saveVoice(); renderVoice(); });
$('mic-btn').addEventListener('click', toggleMic);
renderVoice();
$('agent-form').addEventListener('submit', e => { e.preventDefault(); const i = $('agent-input'); askAgent(i.value); i.value = ''; });
$('chips').innerHTML = ["Invest all our idle cash", "What are we paying Thursday?", "Should we take early-pay discounts?", "Which customers are slipping?", "Chase overdue invoices", "What's our FX risk?", "How good is our data?"]
  .map(q => `<button type="button">${esc(q)}</button>`).join('');
$('chips').addEventListener('click', e => { const b = e.target.closest('button'); if (b) askAgent(b.textContent); });
$('proposals').addEventListener('click', e => { const b = e.target.closest('button[data-act]'); if (b) actOnProposal(b.closest('.card'), b.dataset.act); });
$('audit-refresh').onclick = renderAudit;
$('lite').onclick = () => setLite(!document.body.classList.contains('lite'));
$('kill').onclick = async () => {
  if (!confirm('Engage kill switch? All proposals become read-only.')) return;
  try { await post('/api/kill', null, 'admin'); setKilled(true); } catch (e) { alert(`Kill failed: ${e.message}`); }
};
$('reset').onclick = async () => {
  const b = $('reset');
  if (!b.classList.contains('armed')) { // two-step confirm, no blocking dialog
    b.classList.add('armed'); b.textContent = 'CLICK AGAIN TO CONFIRM';
    S.resetTimer = setTimeout(() => { b.classList.remove('armed'); b.textContent = 'RESET DEMO'; }, 3000);
    return;
  }
  clearTimeout(S.resetTimer); b.classList.remove('armed'); b.disabled = true; b.textContent = 'RESETTING…';
  try { await post('/api/reset', null, 'admin'); onReset(); b.textContent = 'RESET DEMO'; }
  catch (e) { b.textContent = 'RESET FAILED'; console.warn(e); setTimeout(() => { b.textContent = 'RESET DEMO'; }, 3000); }
  b.disabled = false;
};
try { setLite(localStorage.getItem('tt-lite') === '1'); } catch { /* storage blocked */ }
tickClock(); setInterval(tickClock, 1000);
document.querySelector(`.tabs button[data-tab="${new URLSearchParams(location.search).get('tab')}"]`)?.click(); // deep link ?tab=payables
boot();
