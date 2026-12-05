/* In-browser counter engine for static hosting (GitHub Pages): same contract and arithmetic as engine/counter/*.py.
   State lives in this browser only (localStorage), seeded from fixtures/counter_state.json. */
(() => {
  const KEY = 'ctr_local_state_v1';
  const SALE = new Set(['sale', 'possible_sale']);
  const WD = { en: ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'],
               cmn: ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'] };
  WD.yue = WD.cmn;
  const AFFORD = ['afford', 'fit', 'enough', '夠唔夠', '够不够', '夠不夠', '夠唔', '够', '夠', '買得起', '买得起', '付得起', '負擔得起', '负担得起', '得起', '负担', '負擔'];
  const RENT = ['rent', '租', '房租', '舖租', '铺租'];
  const ORDER = ['order', 'deliver', 'supplier', 'tray', '訂', '订', '貨', '货', '送', '盤', '盘'];
  const WHY = ['why', 'reason', '點解', '为什么', '為什麼', '为啥'];
  const SALES = ['sale', 'sold', 'sell', 'today', '賣咗', '卖了', '賣', '卖', '生意', '今日', '今天', '幾多', '多少', '收'];
  const DIG = { 零: 0, 〇: 0, 一: 1, 二: 2, 两: 2, 兩: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 };
  const UNIT = { 十: 10, 百: 100, 千: 1000, 万: 10000, 萬: 10000 };
  let pristine = null;

  const clone = o => JSON.parse(JSON.stringify(o));
  const save = st => { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch { /* storage blocked: memory only */ } return st; };
  let mem = null;
  async function seed() {
    if (!pristine) pristine = await (await fetch('fixtures/counter_state.json')).json();
    return clone(pristine);
  }
  async function load() {
    if (mem) return mem;
    try { const s = localStorage.getItem(KEY); if (s) return (mem = JSON.parse(s)); } catch { /* ignore */ }
    return (mem = await seed());
  }

  function effective(st) {
    const latest = {};
    for (const e of st.events) if (e.type === 'correction' && e.corrects) latest[e.corrects] = e;
    return st.events.filter(e => e.type !== 'correction').map(e => latest[e.id] ? { ...e, amount: latest[e.id].amount, corrected_by: latest[e.id].id } : e);
  }
  function totals(st) {
    const evs = effective(st);
    const sales = evs.filter(e => SALE.has(e.type) && e.review_state === 'confirmed');
    const unres = evs.filter(e => SALE.has(e.type) && e.review_state === 'unresolved');
    const orders = evs.filter(e => e.type === 'supplier_order' && e.review_state !== 'rejected');
    return {
      confirmed_sales: sales.reduce((s, e) => s + (e.amount ?? 0), 0),
      confirmed_sale_ids: sales.map(e => e.id),
      confirmed_sales_missing_amount: sales.filter(e => e.amount == null).map(e => e.id),
      unresolved_count: unres.length, unresolved_ids: unres.map(e => e.id),
      possible_sales_amount_known: unres.reduce((s, e) => s + (e.amount ?? 0), 0),
      supplier_orders: orders.map(e => ({ id: e.id, item: e.item, quantity: e.quantity, unit: e.unit, due_date: e.due_date,
        supplier: e.supplier, confirmed: e.review_state === 'confirmed' ? true : null })),
    };
  }
  function affordability(st, amt) {
    const t = totals(st);
    const rent = st.obligations.find(o => /rent/i.test(o.label));
    const missing = [['opening_cash', st.opening_cash], ['order_amount', amt], ['rent', rent]].filter(([, v]) => v == null).map(([k]) => k);
    const out = { opening_cash: st.opening_cash, confirmed_sales: t.confirmed_sales, order_amount: amt, rent_due_date: rent?.due_date ?? null,
      excluded_unresolved_count: t.unresolved_count, excluded_ids: t.unresolved_ids, missing, projected: null, shortfall: null, obligations_due: null };
    if (rent) {
      const due = st.obligations.filter(o => o.due_date <= rent.due_date);
      out.obligations_due = due.reduce((s, o) => s + o.amount, 0); out.obligation_ids = due.map(o => o.id);
    }
    if (!missing.length) {
      const p = st.opening_cash + t.confirmed_sales - out.obligations_due - amt;
      out.projected = p; out.shortfall = p < 0 ? -p : 0;
    }
    return out;
  }

  function cnNumber(s) {
    let total = 0, section = 0, num = 0, lastUnit = 0, prevUnit = false;
    for (const ch of s) {
      if (ch in DIG) { prevUnit = !'零〇'.includes(ch) && prevUnit; num = DIG[ch]; }
      else { const u = UNIT[ch];
        if (u === 10000) { total += (section + num) * u; section = 0; } else section += (num || 1) * u;
        num = 0; lastUnit = u; prevUnit = true; }
    }
    if (num && prevUnit && lastUnit >= 100) num *= lastUnit / 10;
    return total + section + num;
  }
  function parseAmount(q) {
    const m = /\$?\s*(\d[\d,]*(?:\.\d+)?)/.exec(q || '');
    if (m) return parseFloat(m[1].replace(/,/g, ''));
    const vals = (q || '').match(/[零〇一二两兩三四五六七八九十百千万萬]+/g)?.map(cnNumber) ?? [];
    const best = Math.max(0, ...vals);
    return best > 1 ? best : null;
  }
  function intent(q) {
    const ql = (q || '').toLowerCase(), has = ws => ws.some(w => ql.includes(w));
    if (has(AFFORD) || (has(RENT) && parseAmount(q) != null)) return 'afford';
    if (has(WHY)) return 'why';
    if (has(ORDER)) return 'orders';
    if (has(SALES)) return 'sales';
    return 'unknown';
  }
  const usd = x => (x < 0 ? '-' : '') + '$' + Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 2 });
  const day = (d, l) => d ? `${WD[l][new Date(d + 'T12:00:00').getDay()]} ${d}` : '?';

  function answer(st, q) {
    const it = intent(q), t = totals(st);
    if (it === 'sales') {
      const n = t.confirmed_sale_ids.length, u = t.unresolved_count, a = usd(t.confirmed_sales);
      return [it, { en: `Confirmed sales: ${a} (${n} sale). ${u} possible sale is unresolved with no known amount, so it is not counted. Price inquiries are never counted as sales.`,
        cmn: `已确认的销售：${a}（${n}笔）。有${u}笔可能的交易还未确认，金额未知，所以没有计入。询价不算销售。`,
        yue: `確認咗嘅生意：${a}（${n}單）。有${u}單可能嘅交易未確認，唔知幾多錢，所以冇計入。問價唔當係生意。` },
        { confirmed_sales: t.confirmed_sales, confirmed_count: n, unresolved_count: u }, [...t.confirmed_sale_ids, ...t.unresolved_ids], []];
    }
    if (it === 'orders') {
      const rows = t.supplier_orders;
      if (!rows.length) return [it, { en: 'No supplier order has been recorded.', cmn: '没有记录到任何订货。', yue: '冇記錄到有訂貨。' }, { orders: [] }, [], ['supplier_order']];
      const p = { en: [], cmn: [], yue: [] };
      for (const o of rows) {
        const qty = o.quantity != null ? `${o.quantity} ${o.unit ?? ''}`.trim() : (o.item ?? '?'), ok = o.confirmed === true;
        p.en.push(`${qty} for ${day(o.due_date, 'en')}: requested, delivery ${ok ? 'confirmed' : 'NOT confirmed'}`);
        p.cmn.push(`${qty}，${day(o.due_date, 'cmn')}：已下单，送货${ok ? '已确认' : '未确认'}`);
        p.yue.push(`${qty}，${day(o.due_date, 'yue')}：已經叫咗貨，送貨${ok ? '確認咗' : '未確認'}`);
      }
      return [it, { en: 'Supplier orders: ' + p.en.join('; ') + '.', cmn: '订货：' + p.cmn.join('；') + '。', yue: '訂貨：' + p.yue.join('；') + '。' },
        { orders: rows }, rows.map(o => o.id), rows.filter(o => o.confirmed !== true).map(o => o.id + '.delivery_confirmation')];
    }
    if (it === 'afford') {
      const a = affordability(st, parseAmount(q)), ids = [...a.excluded_ids, ...t.confirmed_sale_ids, ...(a.obligation_ids ?? [])];
      if (a.missing.includes('opening_cash')) return [it, { en: 'How much cash did you start with today? I need the opening cash before I can answer, and I will not assume it is zero.',
        cmn: '今天开始时手上有多少现金？我需要知道开店现金才能回答，不会当作零。', yue: '今日開舖手上有幾多現金？要知道開舖現金先答到你，我唔會當佢係零。' }, a, ids, a.missing];
      if (a.missing.length) return [it, { en: 'Tell me the order amount (for example $150) and I can check it against rent.',
        cmn: '请告诉我订货金额（例如 $150），我再帮你对照房租计算。', yue: '話我知張單幾多錢（例如 $150），我幫你計下夠唔夠交租。' }, a, ids, a.missing];
      const p = a.projected, d = a.rent_due_date, u = a.excluded_unresolved_count;
      const calc = `${usd(a.opening_cash)} + ${usd(a.confirmed_sales)} − ${usd(a.obligations_due)} − ${usd(a.order_amount)} = ${usd(p)}`;
      const head = p < 0
        ? { en: `No. After rent and the ${usd(a.order_amount)} order you would be at ${usd(p)}, a ${usd(a.shortfall)} shortfall.`,
            cmn: `不够。交完房租和 ${usd(a.order_amount)} 的订货后，余额是 ${usd(p)}，差 ${usd(a.shortfall)}。`,
            yue: `唔夠。交埋租同 ${usd(a.order_amount)} 張單之後，得返 ${usd(p)}，差 ${usd(a.shortfall)}。` }
        : { en: `Yes. After rent and the ${usd(a.order_amount)} order you would have ${usd(p)} left.`,
            cmn: `够。交完房租和 ${usd(a.order_amount)} 的订货后，还剩 ${usd(p)}。`, yue: `夠。交埋租同 ${usd(a.order_amount)} 張單之後，仲有 ${usd(p)}。` };
      const tail = { en: ` Opening cash + confirmed sales − bills due by ${day(d, 'en')} − order: ${calc}. Excluded: ${u} unclear possible sale (not confirmed, amount unknown).`,
        cmn: ` 开店现金 + 已确认销售 − ${day(d, 'cmn')}前到期的账单 − 订货：${calc}。未计入：${u}笔未确认的可能交易（金额未知）。`,
        yue: ` 開舖現金 + 確認咗嘅生意 − ${day(d, 'yue')}或之前要交嘅數 − 張單：${calc}。冇計：${u}單未確認嘅交易（唔知幾多錢）。` };
      return [it, { en: head.en + tail.en, cmn: head.cmn + tail.cmn, yue: head.yue + tail.yue }, a, ids, []];
    }
    if (it === 'why') return [it, { en: 'No reason was recorded for that choice in the counter history.', cmn: '柜台记录里没有记下这个选择的原因。', yue: '櫃台記錄入面冇記低點解咁揀。' }, {}, [], ['recorded_reason']];
    return [it, { en: "I can answer: today's sales, what was ordered and whether delivery is confirmed, and whether an order fits before rent.",
      cmn: '我可以回答：今天的销售、订了什么货和是否确认送货、以及交房租前买不买得起一张订单。', yue: '我可以答：今日做咗幾多生意、訂咗乜貨同送貨確認咗未、同埋交租之前買唔買得起張單。' }, {}, [], []];
  }

  function withTotals(st) {
    const evs = st.events;
    return { ...st, totals: totals(st), coverage: { from: evs[0]?.observed_at ?? null, to: evs[evs.length - 1]?.observed_at ?? null, gaps: [] } };
  }

  async function handle(path, body) {
    const st = await load();
    const find = id => { const e = st.events.find(x => x.id === id); if (!e) throw new Error('404 unknown event'); return e; };
    const correct = (id, amount) => {
      find(id);
      const n = st.events.filter(e => e.corrects === id).length + 1;
      const c = { id: `cor_${id}_${n}`, observed_at: new Date().toISOString().slice(0, 19), type: 'correction', item: null, quantity: null, unit: null,
        amount: Number(amount), currency: 'USD', language: 'en', source: { kind: 'manual', ref: 'owner', label: 'LIVE' },
        transcript_original: '', transcript_en: '', review_state: 'confirmed', supplier: null, due_date: null, corrects: id, dedupe_key: `correction/${id}/${n}` };
      st.events.push(c); return c;
    };
    let m;
    if (path === '/state') return withTotals(st);
    if (path === '/reset') { mem = await seed(); save(mem); return withTotals(mem); }
    if (path === '/opening_cash') { st.opening_cash = body?.amount == null ? null : Number(body.amount); save(st); return withTotals(st); }
    if (path === '/events') {
      const key = body.dedupe_key || `${body.source?.ref}|${body.transcript_original ?? ''}`;
      const dup = st.events.find(e => e.dedupe_key === key);
      if (dup) return { event: dup, duplicate: true };
      const e = { ...body, id: body.id || 'ev_' + Math.random().toString(36).slice(2, 12), dedupe_key: key, observed_at: body.observed_at || new Date().toISOString().slice(0, 19) };
      st.events.push(e); save(st); return { event: e, duplicate: false };
    }
    if ((m = /^\/events\/([^/]+)\/review$/.exec(path))) {
      const id = decodeURIComponent(m[1]); find(id).review_state = body.state;
      if (body.amount != null) correct(id, body.amount);
      save(st); return { event: find(id) };
    }
    if ((m = /^\/events\/([^/]+)\/correct$/.exec(path))) { const c = correct(decodeURIComponent(m[1]), body.amount); save(st); return c; }
    if (path === '/ask') {
      const lang = ['en', 'cmn', 'yue'].includes(body.lang) ? body.lang : 'en';
      const [it, txt, figs, ids, missing] = answer(st, body.question);
      return { intent: it, answer: txt[lang], answer_en: txt.en, template: txt[lang], figures: figs,
        supporting_event_ids: [...new Set(ids)], missing, engine: 'browser' };
    }
    throw new Error('404 ' + path);
  }
  window.CounterLocal = { handle, cnNumber, parseAmount };
})();
