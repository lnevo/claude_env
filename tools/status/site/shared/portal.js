/* Shared by every portal page (Home, Projects, a project), served from <portal>/shared/. Pages read helpers from
   window.Portal and keep no local copies. Built by tools/status/build.py. */
(function () {
  'use strict';
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const $ = s => document.querySelector(s);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const blank = v => v == null || v === '';

  // ---- dates: local "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM[:SS]" strings; '' for a missing value ----
  const short = d => (d ? `${+d.slice(8, 10)} ${MON[+d.slice(5, 7) - 1]}` : '');
  const dayLabel = d => {
    if (!d) return '';
    const [y, m, dd] = d.slice(0, 10).split('-');
    return new Date(+y, m - 1, +dd).toLocaleDateString('en-US', { weekday: 'short' }) + ' ' + short(d);
  };
  const hm = t => (t && t.length > 10 ? t.slice(11, 16) : '');
  const ms = t => new Date(t.length == 10 ? t + 'T00:00' : t).getTime();
  const when = t => (t ? `${dayLabel(t)} ${hm(t)}`.trim() : '');

  // ---- numbers ----
  const f1 = v => (blank(v) ? '—' : (+v).toFixed(+v >= 100 ? 0 : 1));
  const niceTop = v => { const step = v > 1000 ? 500 : v > 200 ? 100 : v > 50 ? 25 : 10; return Math.max(step, Math.ceil(v / step) * step); };
  const pct = (vals, p) => { const s = vals.slice().sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor(s.length * p))]; };

  // ---- where the portal lives, and how old its data is ----
  // portal.js is served from <portal>/shared/, so the portal's root is one folder up from this script.
  const ROOT = new URL('..', document.currentScript.src).href;
  const STALE_MIN = 15;  // the data is rebuilt every minute; past this the build has stopped
  /** Minutes since `ts`. */
  const ageMin = ts => (Date.now() - ms(ts)) / 60000;
  const ageText = m => (m < 90 ? `${Math.round(m)} min` : m < 48 * 60 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} days`);
  /** Is the sample at `ts` too old to show live status colors? */
  const stale = ts => ageMin(ts) > STALE_MIN;
  /** A status class, or "idle" when the data is stale: an old green must not read as healthy now. */
  const live = (status, ts) => (stale(ts) ? 'idle' : status || 'idle');
  /** Fill `el` with the age line; add a warning band when the data is old. */
  function freshness(el, ts, what) {
    const m = ageMin(ts), line = `${esc(what)} from <b class="mono">${esc(when(ts))}</b> (${ageText(m)} ago). The page reloads its data every minute.`;
    el.innerHTML = m > STALE_MIN
      ? `<div class="stale" role="status"><b>Old data: ${ageText(m)}.</b> ${line} Status colors are greyed out. The machine that builds it may be asleep, or its cron job stopped.</div>`
      : line;
  }

  // ---- links between portal pages ----
  /** The portal's own pages; the repo's name and link come with the data (work.json's `repo`, from the git remote). */
  const PAGES = [['home', 'Home', ''], ['work', 'Projects', 'work/']];
  const page = id => ROOT + (PAGES.find(p => p[0] === id) || ['', '', ''])[2];
  const META = { name: '', url: '' };
  /** target/rel for a link that leaves the page. */
  const out = h => (String(h).startsWith('http') && !String(h).startsWith(ROOT) ? ' target="_blank" rel="noopener"' : '');

  /** Draw the portal bar into `el`; `current` is 'home' or 'work'. */
  let BAR = null;
  function bar(el, current) {
    BAR = [el, current];
    el.innerHTML = (META.name ? `<b>${esc(META.name)}</b>` : '') + PAGES.map(([id, title]) => id === current ? `<a href="#" aria-current="page">${esc(title)}</a>`
      : `<a href="${esc(page(id))}">${esc(title)}</a>`).join('') +
      (META.url ? `<a href="${esc(META.url)}"${out(META.url)} class="ext">Repo</a>` : '');
  }
  /** Take the repo's name and link from work.json's `repo`; redraw the bar and the tab title when they changed. */
  function use(D) {
    const r = (D && D.repo) || {};
    if (r.name === META.name && r.url === META.url) return;
    META.name = r.name || ''; META.url = r.url || '';
    if (BAR) bar(...BAR);
    if (META.name && !document.title.startsWith(META.name)) document.title = `${META.name} ${document.title}`;
  }

  // ---- data and errors ----
  /** Fetch <portal>/data/<name>.json, never from a cache. */
  async function data(name) {
    const r = await fetch(`${ROOT}data/${name}.json`, { cache: 'no-store' });
    if (!r.ok) throw new Error(`data/${name}.json: ${r.status} ${r.statusText}`);
    return r.json();
  }
  /** Call `draw` now and every minute; a failed load keeps the last drawing and reports through `onError`. */
  function every(draw, onError, minutes = 1) {
    const run = () => draw().catch(onError);
    run();
    setInterval(run, minutes * 60000);
  }

  /** Replace `el` with a visible error: what failed, why, and what to do. */
  function fail(el, what, err) {
    if (!el) return;
    const why = err && err.message ? err.message : String(err);
    el.innerHTML = `<div class="fail" role="alert"><b>${esc(what)} could not be shown.</b><span class="note">${esc(why)}. ` +
      'The page tries again in a minute.</span></div>';
    console.error(what, err);
  }

  /**
   * Render each section on its own: one that throws shows its error box and the rest still draw.
   * sections: [{id, title, render(data)}]; nav: element to fill with jump links, in the same order.
   */
  function sections(list, D, nav) {
    if (nav) nav.innerHTML = list.filter(s => s.title).map(s => `<a href="#${esc(s.id)}">${esc(s.title)}</a>`).join('');
    list.forEach(s => {
      try { s.render(D); } catch (e) { fail(document.getElementById(s.id), s.title || s.id, e); }
    });
  }

  /**
   * One time-series chart, drawn at the element's real pixel width (so labels stay legible on a phone) and redrawn
   * on resize. opts: {rows, x0, x1, height, unit, series:[{key, color, label}], kind:'line'|'bars', loss, tip, empty}
   *  - line: one series as an area + line, the y scale capped near the 98th percentile; capped hours get a ▲ mark.
   *  - bars: series stacked per hour (first at the bottom).
   *  - loss: row key whose value > 0 marks the hour with a red tick on the axis (100 % = solid).
   *  - tip(row): HTML for the hover box.
   */
  function chart(el, opts) {
    const draw = () => {
      const W = Math.max(280, el.clientWidth || 600), H = opts.height || 150, narrow = W < 560;
      const pad = { l: narrow ? 34 : 44, r: 8, t: 14, b: 22 };
      const rows = opts.rows.filter(r => ms(r.t) >= opts.x0 && ms(r.t) <= opts.x1);
      const span = Math.max(3600e3, opts.x1 - opts.x0), X = t => pad.l + (ms(t) - opts.x0) / span * (W - pad.l - pad.r);
      const keys = opts.series.map(s => s.key);
      const tot = r => keys.reduce((a, k) => a + (r[k] || 0), 0);
      const vals = rows.map(r => (opts.kind === 'bars' ? tot(r) : r[keys[0]])).filter(v => v != null);
      if (!vals.length) { el.innerHTML = `<p class="note">${esc(opts.empty || 'No data yet.')}</p>`; return; }
      const max = Math.max(...vals), p98 = pct(vals, 0.98);
      const top = niceTop(opts.kind === 'line' && max > 1.6 * p98 ? p98 * 1.15 : max), Y = v => pad.t + (1 - Math.min(v, top) / top) * (H - pad.t - pad.b);
      let g = '';
      [0, top / 2, top].forEach(v => {
        g += `<line class="grid" x1="${pad.l}" x2="${W - pad.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${pad.l - 5}" y="${Y(v) + 4}" text-anchor="end">${v}</text>`;
      });
      g += `<text x="${pad.l - 5}" y="${pad.t - 4}" text-anchor="end" class="unit">${esc(opts.unit)}</text>`;
      const xAt = t => pad.l + (t - opts.x0) / span * (W - pad.l - pad.r);
      if (span <= 2 * 864e5) {  // a short span (a project page): hour ticks, every 1 to 12 hours to fit
        const hs = [1, 2, 3, 6, 12].find(h => span / (h * 3600e3) <= W / 70) || 12;
        const d = new Date(opts.x0); d.setMinutes(0, 0, 0);
        for (; d.getTime() <= opts.x1; d.setHours(d.getHours() + 1)) {
          const t = d.getTime(); if (t < opts.x0 || d.getHours() % hs) continue;
          g += `<line class="grid" x1="${xAt(t)}" x2="${xAt(t)}" y1="${pad.t}" y2="${H - pad.b}" stroke-dasharray="2 4"/>`;
          g += `<text x="${xAt(t)}" y="${H - 6}" text-anchor="middle">${String(d.getHours()).padStart(2, '0')}:00</text>`;
        }
      } else {
        const dayStep = Math.max(1, Math.ceil(span / 864e5 / (W / 70)));
        for (let d = new Date(opts.x0), i = 0; d.getTime() <= opts.x1; d.setDate(d.getDate() + 1)) {
          d.setHours(0, 0, 0, 0); const t = d.getTime(); if (t < opts.x0) continue;
          g += `<line class="grid" x1="${xAt(t)}" x2="${xAt(t)}" y1="${pad.t}" y2="${H - pad.b}" stroke-dasharray="2 4"/>`;
          if (i++ % dayStep === 0) g += `<text x="${xAt(t)}" y="${H - 6}" text-anchor="middle">${MON[d.getMonth()]} ${d.getDate()}</text>`;
        }
      }
      const slot = (W - pad.l - pad.r) / (span / 3600e3), bw = Math.max(1.5, slot - 1);
      if (opts.kind === 'bars') {
        rows.forEach(r => {
          let base = 0;
          opts.series.forEach((s, i) => {
            const v = r[s.key] || 0; if (v <= 0) return;
            const y = Y(base + v), h = Y(base) - y;
            g += `<rect x="${X(r.t)}" y="${y + (i && h > 3 ? 1 : 0)}" width="${bw}" height="${Math.max(1, h - (i && h > 3 ? 1 : 0))}" rx="1" fill="${s.color}"/>`;
            base += v;
          });
        });
      } else {
        const k = keys[0], col = opts.series[0].color;
        let path = '', up = false, area = '';
        rows.forEach(r => { if (r[k] == null) { up = false; return; } path += (up ? 'L' : 'M') + X(r.t).toFixed(1) + ',' + Y(r[k]).toFixed(1); up = true; });
        const pts = rows.filter(r => r[k] != null);
        area = `M${X(pts[0].t)},${Y(0)} ` + pts.map(r => `L${X(r.t).toFixed(1)},${Y(r[k]).toFixed(1)}`).join('') + ` L${X(pts[pts.length - 1].t)},${Y(0)} Z`;
        g += `<path d="${area}" fill="${col}" opacity=".14"/><path d="${path}" fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round"/>`;
        pts.filter(r => r[k] > top).forEach(r => { g += `<text x="${X(r.t)}" y="${pad.t + 2}" text-anchor="middle" class="clip">▲</text>`; });
        const last = pts[pts.length - 1];
        g += `<circle cx="${X(last.t)}" cy="${Y(last[k])}" r="4" fill="${col}" stroke="var(--panel)" stroke-width="2"/>`;
      }
      if (opts.loss) rows.forEach(r => { if (r[opts.loss] > 0) g += `<rect x="${X(r.t) - 1}" y="${H - pad.b - 6}" width="2.5" height="6" fill="var(--bad)" opacity="${r[opts.loss] >= 100 ? 1 : 0.6}"/>`; });
      g += `<line class="cross" x1="0" x2="0" y1="${pad.t}" y2="${H - pad.b}" stroke="var(--mute)" stroke-width="1" visibility="hidden"/>`;
      el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${esc(opts.label || '')}">${g}</svg><div class="tip" hidden></div>`;
      const svg = el.querySelector('svg'), tip = el.querySelector('.tip'), cross = svg.querySelector('.cross');
      svg.addEventListener('pointermove', e => {
        const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) / r.width * W, t = opts.x0 + (x - pad.l) / (W - pad.l - pad.r) * span;
        let best = null, bd = 1e18; rows.forEach(row => { const d = Math.abs(ms(row.t) + (opts.kind === 'bars' ? 1800e3 : 0) - t); if (d < bd) { bd = d; best = row; } });
        if (!best || bd > 3600e3) { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); return; }
        const px = X(best.t) + (opts.kind === 'bars' ? bw / 2 : 0);
        cross.setAttribute('x1', px); cross.setAttribute('x2', px); cross.setAttribute('visibility', 'visible');
        tip.hidden = false; tip.innerHTML = opts.tip(best);
        tip.style.left = Math.max(100, Math.min(r.width - 100, px / W * r.width)) + 'px'; tip.style.top = '6px';
      });
      svg.addEventListener('pointerleave', () => { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); });
    };
    draw();
    if (window.ResizeObserver) { let w = el.clientWidth; new ResizeObserver(() => { if (Math.abs(el.clientWidth - w) > 8) { w = el.clientWidth; draw(); } }).observe(el); }
  }

  window.Portal = { $, esc, short, dayLabel, hm, ms, when, ageText, f1, ROOT, page, get REPO() { return META.url; }, get NAME() { return META.name; },
    stale, live, freshness, out, bar, use, data, every, fail, sections, chart };
})();
