// Paper invoice intake panel. Usage: IntakePanel.mount(document.getElementById('x'))
// Needs web/styles.css (.btn, .chip, .panel, CSS vars) and web/panels/intake.css.
(function () {
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const usd = (n) => (n == null ? '—' : '$' + Number(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  const ACTION = { NO_WAREHOUSE_SIGNATURE: 'HOLD', NO_DRIVER_SIGNATURE: 'HOLD', DUPLICATE: 'BLOCK', SHORT_SHIP: 'SHORT PAY', PRICE_VARIANCE: 'SHORT PAY', UNKNOWN_PO: 'HOLD', OCR_FLAG: 'HOLD', DATA_QUALITY: 'HOLD' };

  function mount(el) {
    el.classList.add('intake');
    el.innerHTML = `
      <div class="intake-top">
        <div class="intake-drop" tabindex="0" role="button" aria-label="Drop or choose an invoice photo">
          DROP A PAPER INVOICE PHOTO OR <u>CHOOSE FILE</u>
          <input type="file" accept="image/png,image/jpeg,image/webp" hidden>
        </div>
        <div class="intake-thumbs" aria-label="Bundled samples"></div>
        <button class="btn gold intake-go" disabled>EXTRACT WITH GEMMA 4 (LOCAL)</button>
        <span class="intake-status dim"></span>
      </div>
      <div class="intake-body">
        <div class="intake-img"><span class="dim">No image selected</span></div>
        <div class="intake-out"></div>
      </div>`;
    const $ = (s) => el.querySelector(s);
    const drop = $('.intake-drop'), input = $('input'), go = $('.intake-go'), status = $('.intake-status');
    let current = null; // {blob, name}

    function select(blob, name) {
      current = { blob, name };
      $('.intake-img').innerHTML = `<img alt="Invoice ${esc(name)}" src="${URL.createObjectURL(blob)}">`;
      $('.intake-out').innerHTML = '';
      el.querySelectorAll('.intake-thumbs img').forEach((t) => t.classList.toggle('on', t.dataset.name === name));
      go.disabled = false;
      status.textContent = name;
    }

    fetch('/api/intake/samples').then((r) => r.json()).then((list) => {
      $('.intake-thumbs').innerHTML = list.map((s) => `<img src="${esc(s.url)}" data-name="${esc(s.name)}" alt="${esc(s.name)}" title="${esc(s.name)}" tabindex="0">`).join('');
      el.querySelectorAll('.intake-thumbs img').forEach((img) => {
        const pick = () => fetch(img.src).then((r) => r.blob()).then((b) => select(b, img.dataset.name));
        img.onclick = pick;
        img.onkeydown = (e) => { if (e.key === 'Enter') pick(); };
      });
    }).catch(() => { $('.intake-thumbs').textContent = 'samples unavailable'; });

    drop.onclick = () => input.click();
    drop.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') input.click(); };
    input.onchange = () => input.files[0] && select(input.files[0], input.files[0].name);
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
    drop.ondragleave = () => drop.classList.remove('over');
    drop.ondrop = (e) => {
      e.preventDefault(); drop.classList.remove('over');
      const f = e.dataTransfer.files[0];
      if (f && f.type.startsWith('image/')) select(f, f.name);
    };

    go.onclick = async () => {
      if (!current) return;
      go.disabled = true;
      const t0 = performance.now();
      const tick = setInterval(() => { status.innerHTML = `<span class="intake-spin"></span> READING PAPER… ${((performance.now() - t0) / 1000).toFixed(0)}s`; }, 250);
      try {
        const r = await fetch('/api/intake/upload?name=' + encodeURIComponent(current.name), {
          method: 'POST', headers: { 'content-type': current.blob.type || 'application/octet-stream' }, body: current.blob });
        const body = await r.json();
        if (!r.ok) throw new Error(body.detail || r.statusText);
        render(body);
        const x = body.extraction;
        status.textContent = x.source === 'fallback' ? 'OLLAMA OFFLINE: SHOWING STORED SAMPLE DATA' : `${x.model} · ${x.latency_s}s · local`;
      } catch (err) {
        status.innerHTML = `<span class="down">${esc(err.message)}</span>`;
      } finally {
        clearInterval(tick);
        go.disabled = false;
      }
    };

    function render({ extraction: x, match, due_date, pay_date, assumptions, dq }) {
      const sig = (b) => (b ? '<span class="up">SIGNED</span>' : '<span class="down">EMPTY</span>');
      const rows = [
        ['Vendor', esc(x.vendor)], ['Invoice no', esc(x.invoice_no)], ['PO no', esc(x.po_no)],
        ['Invoice date', esc(x.invoice_date)], ['Terms', `${esc(x.terms)} (${x.terms_days ?? '?'} days)`],
        ['Due date', esc(due_date ?? '—')], ['Pay run (Tue/Thu)', esc(pay_date ?? '—')],
        ['Total', usd(x.total_usd)], ['Sum of lines', usd(x.lines_sum_usd)],
        ['Received by (warehouse)', sig(x.warehouse_signed)], ['Delivered by (driver)', sig(x.driver_signed)],
        ['Confidence', `${Math.round((x.confidence ?? 0) * 100)}%`],
      ];
      const lines = (x.lines || []).map((l) => `<tr><td>${esc(l.sku)}</td><td>${esc(l.desc)}</td><td class="r">${Number(l.qty_lb).toLocaleString()}</td><td class="r">${usd(l.unit_price)}</td><td class="r">${usd(l.amount_usd)}</td></tr>`).join('');
      const m = match || { status: 'UNAVAILABLE', exceptions: [] };
      const chipCls = m.status === 'MATCHED' ? 'up' : m.status === 'EXCEPTION' ? 'down' : 'warn';
      const exc = (m.exceptions || []).map((e) => `<li>${esc(e.code.replace(/_/g, ' '))} → ${ACTION[e.code] || 'REVIEW'} <span class="dim">${esc(e.detail)} · ${usd(e.amount_at_risk_usd)} at risk</span></li>`).join('');
      $('.intake-out').innerHTML = `
        <div class="intake-match"><span class="chip ${chipCls}">${esc(m.status)}</span>
          ${m.payable_amount_usd != null ? `<span class="dim">${m.status === 'MATCHED' ? 'payable' : 'payable once cleared'}</span> ${usd(m.payable_amount_usd)}` : ''}</div>
        ${exc ? `<ul class="intake-exc">${exc}</ul>` : ''}
        ${dq ? `<div class="intake-match"><span class="chip ${dq.critical ? 'down' : dq.dq_score < 0.8 ? 'warn' : 'up'}">DQ ${dq.dq_score == null ? '—' : Math.round(dq.dq_score * 100)}</span>
          <span class="dim">${(dq.failed || []).length ? (dq.failed || []).length + ' data-quality check(s) failed' : 'all AP data-quality checks pass'}</span></div>
          ${(dq.failed || []).length ? `<ul class="intake-exc ${dq.critical ? '' : 'warn'}">${dq.failed.map((f) => `<li>${esc(f.id)} <b>${esc(f.severity)}</b> ${esc(f.dimension)} <span class="dim">${esc(f.rule)}</span></li>`).join('')}</ul>` : ''}` : ''}
        ${(x.flags || []).length ? `<ul class="intake-exc warn">${x.flags.map((f) => `<li>${esc(f)}</li>`).join('')}</ul>` : ''}
        <table class="intake-fields">${rows.map(([k, v]) => `<tr><th>${k}</th><td>${v}</td></tr>`).join('')}</table>
        <table class="intake-lines"><tr><th>SKU</th><th>Item</th><th class="r">lb</th><th class="r">$/lb</th><th class="r">Amount</th></tr>${lines}</table>
        ${(assumptions || []).map((a) => `<div class="dim">* ${esc(a)}</div>`).join('')}
        <div class="dim">source: ${esc(x.source)}${x.model ? ' · ' + esc(x.model) : ''}</div>`;
    }
  }

  window.IntakePanel = { mount };
})();
