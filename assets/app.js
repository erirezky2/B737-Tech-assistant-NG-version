/* B737NG Manual Search — front-end (memanggil /api/search dan /api/doc) */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const S = {
    q: '',
    mode: 'all',
    manual: 'all',
    ata: 'all',
    hits: [],
    total: 0,
    view: 'manual',
    active: -1,
    pickedId: null,
    meta: { sections: 0, manuals: [], ata: [] },
    seq: 0,
  };

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));

  const pageLabel = (o) => {
    if (o.page === '' || o.page == null) return '';
    const from = String(o.page);
    const to = o.pageEnd != null && o.pageEnd !== '' ? String(o.pageEnd) : '';
    return to && to !== from ? `${from}\u2013${to}` : from;
  };

  function pageGallery(d) {
    if (!d.pdf || !Array.isArray(d.phys) || d.phys.length !== 2) return '';
    const from = Number(d.phys[0]), to = Number(d.phys[1]);
    if (!from || !to || to < from) return '';
    const nums = [];
    for (let n = from; n <= to && nums.length < 40; n++) nums.push(n);
    const doc = encodeURIComponent(d.pdf);
    return '<div class="pagegal">' + nums.map((n) =>
      `<figure class="pagefig">
        <a href="/api/page?doc=${doc}&p=${n}&w=2200" target="_blank" rel="noopener">
          <img loading="lazy" src="/api/page?doc=${doc}&p=${n}&w=1500" alt="Gambar halaman ${n}">
        </a>
        <figcaption>Halaman ${n} \u00b7 klik untuk memperbesar</figcaption>
      </figure>`).join('') + '</div>';
  }

  function mark(text, ranges) {
    if (!ranges || !ranges.length) return esc(text);
    let out = '', cur = 0;
    for (const [a, b] of ranges) {
      if (a > cur) out += esc(text.slice(cur, a));
      out += '<mark>' + esc(text.slice(a, b)) + '</mark>';
      cur = b;
    }
    out += esc(text.slice(cur));
    return out;
  }

  const api = (path, params) => {
    const qs = new URLSearchParams(params || {}).toString();
    return fetch(path + (qs ? '?' + qs : ''), { cache: 'no-store' })
      .then((r) => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
  };

  /* ---------------- meta & filter ---------------- */
  async function boot() {
    try {
      S.meta = await api('/api/meta');
    } catch (e) {
      $('resultCount').textContent = 'Server tidak merespons';
      $('resultsList').innerHTML =
        '<div class="no-hits"><strong>Indeks belum siap.</strong><br>' +
        'Jalankan <code>python3 server.py</code> lalu buka halamannya lagi.</div>';
      return;
    }
    $('meta').textContent =
      `${S.meta.sections.toLocaleString('id-ID')} bagian · ${S.meta.manuals.length} manual` +
      (S.meta.faults ? ` · ${S.meta.faults.toLocaleString('id-ID')} gejala FIM` : '');
    renderFilters();
  }

  function renderFilters() {
    const mc = $('manualChips');
    let html = `<button type="button" class="chip${S.manual === 'all' ? ' on' : ''}" data-k="manual" data-v="all">Semua <b>${S.meta.sections}</b></button>`;
    const ms = [...S.meta.manuals].sort((a, b) => b.count - a.count);
    for (const m of ms) {
      html += `<button type="button" class="chip${S.manual === m.id ? ' on' : ''}" data-k="manual" data-v="${esc(m.id)}">${esc(m.short)} <b>${m.count}</b></button>`;
    }
    mc.innerHTML = html;

    const ac = $('ataChips');
    let ahtml = `<button type="button" class="chip${S.ata === 'all' ? ' on' : ''}" data-k="ata" data-v="all">Semua</button>`;
    for (const a of S.meta.ata) {
      ahtml += `<button type="button" class="chip${S.ata === a.ata ? ' on' : ''}" data-k="ata" data-v="${esc(a.ata)}" title="${esc(a.chapter)}">${esc(a.ata)} <b>${a.count}</b></button>`;
    }
    ac.innerHTML = ahtml;
  }

  /* ---------------- pencarian ---------------- */
  let inflight = 0;
  async function runSearch() {
    const raw = S.q.trim();
    S.active = -1;
    if (!raw) {
      S.hits = [];
      $('resultCount').textContent = 'Belum ada pencarian';
      $('resultsList').innerHTML = '';
      resetReader();
      return;
    }
    const my = ++S.seq;
    $('resultCount').textContent = 'Mencari\u2026';
    let res;
    try {
      res = await api('/api/search', {
        q: raw, mode: S.mode, manual: S.manual, ata: S.ata, limit: 80,
      });
    } catch (e) {
      $('resultCount').textContent = 'Pencarian gagal';
      return;
    }
    if (my !== S.seq) return;              // hasil usang
    S.hits = res.hits;
    S.total = res.total;
    renderResults(raw, res);
    if (S.hits.length) pick(S.hits[0].id, false);
    else resetReader();
  }

  function renderResults(raw, res) {
    const list = $('resultsList');
    const total = res.total;
    $('resultCount').textContent = total
      ? `${total.toLocaleString('id-ID')} hasil untuk \u201c${raw}\u201d`
      : `Tidak ada hasil untuk \u201c${raw}\u201d`;

    if (!total) {
      list.innerHTML =
        `<div class="no-hits"><strong>Tidak ditemukan.</strong><br>` +
        `Coba kata yang lebih umum, kurangi jumlah kata, atau ganti mode ke <strong>SALAH SATU</strong>.<br>` +
        `Periksa juga filter manual / ATA yang aktif.</div>`;
      return;
    }

    const frag = document.createDocumentFragment();
    res.hits.forEach((h, i) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'hit' + (i === 0 ? ' active' : '');
      b.dataset.id = h.id;
      const pg = pageLabel(h);
      b.innerHTML =
        `<div class="hit-top">` +
          `<span class="tag manual">${esc(h.manualLabel)}</span>` +
          `<span class="tag ata">ATA ${esc(h.ata)}</span>` +
          (pg ? `<span class="tag page">hlm ${esc(pg)}</span>` : '') +
        `</div>` +
        `<div class="hit-title">${esc(h.title)}</div>` +
        `<div class="hit-snip">${mark(h.snip, h.ranges).replace(/\n+/g, ' ')}</div>`;
      frag.appendChild(b);
    });

    list.innerHTML = '';
    list.appendChild(frag);

    if (total > res.hits.length) {
      const more = document.createElement('div');
      more.className = 'more';
      more.style.cursor = 'default';
      more.textContent = `Menampilkan ${res.hits.length} dari ${total.toLocaleString('id-ID')} hasil — perjelas kata kunci untuk mempersempit`;
      list.appendChild(more);
    }
  }

  /* ---------------- mode troubleshooting (tabel gejala FIM) ---------------- */
  function troubleHint() {
    $('resultCount').textContent = 'Mode troubleshooting';
    $('resultsList').innerHTML =
      `<div class="no-hits"><strong>Ketik gejala atau pesan BITE yang muncul di pesawat.</strong><br>` +
      `Contoh: <code>gear disagree</code>, <code>PSEU light on</code>, <code>shimmy</code>, ` +
      `<code>park brake</code>, <code>ANTISKID VLV 1</code>, <code>320 040</code>.<br>` +
      `Hasilnya berupa task FIM (fault isolation) yang harus dikerjakan, beserta nomor halaman manualnya.</div>`;
  }

  async function runFaults() {
    const raw = S.q.trim();
    if (!raw) {
      S.hits = [];
      troubleHint();
      resetReader();
      return;
    }
    const my = ++S.seq;
    $('resultCount').textContent = 'Mencari gejala\u2026';
    let res;
    try {
      res = await api('/api/faults', { q: raw, limit: 80 });
    } catch (e) {
      $('resultCount').textContent = 'Pencarian gagal';
      return;
    }
    if (my !== S.seq) return;
    S.hits = res.hits;
    S.total = res.total;
    renderFaults(raw, res);
    const first = res.hits.find((h) => h.id);
    if (first) pick(first.id, false);
    else resetReader();
  }

  function renderFaults(raw, res) {
    const list = $('resultsList');
    $('resultCount').textContent = res.total
      ? `${res.total.toLocaleString('id-ID')} gejala cocok dengan \u201c${raw}\u201d`
      : `Tidak ada gejala cocok untuk \u201c${raw}\u201d`;

    if (!res.total) {
      list.innerHTML =
        `<div class="no-hits"><strong>Tidak ada di daftar gejala FIM.</strong><br>` +
        `Coba kata yang lebih umum (<code>brake</code>, <code>fuel</code>, <code>bleed</code>) ` +
        `atau pindah ke tab <strong>Cari manual</strong> untuk mencari teks lengkap.</div>`;
      return;
    }

    const frag = document.createDocumentFragment();
    res.hits.forEach((h) => {
      const el = document.createElement('button');
      el.type = 'button';
      el.className = 'hit fault' + (h.id ? '' : ' nosrc');
      if (h.id) el.dataset.id = h.id;
      const pg = h.page !== '' && h.page != null ? `hlm ${h.page}` : '';
      el.innerHTML =
        `<div class="hit-top">` +
          `<span class="tag manual">FIM</span>` +
          `<span class="tag ata">ATA ${esc(h.ata)}</span>` +
          `<span class="tag task">${esc(h.chapter)} TASK ${esc(h.task)}</span>` +
          (pg ? `<span class="tag page">${esc(pg)}</span>` : '') +
        `</div>` +
        `<div class="hit-title">${esc(h.desc)}</div>` +
        (h.code ? `<div class="hit-snip">kode ${esc(h.code)}${h.id ? ' \u00b7 klik untuk buka prosedur' : ''}</div>`
                : (h.id ? '' : '<div class="hit-snip">prosedur tidak ada di set manual ini</div>'));
      frag.appendChild(el);
    });
    list.innerHTML = '';
    list.appendChild(frag);

    if (res.total > res.hits.length) {
      const more = document.createElement('div');
      more.className = 'more';
      more.style.cursor = 'default';
      more.textContent = `Menampilkan ${res.hits.length} dari ${res.total.toLocaleString('id-ID')} gejala — tambah kata untuk mempersempit`;
      more.style.cursor = 'default';
      list.appendChild(more);
    }
  }

  function setView(view) {
    S.view = view;
    document.querySelectorAll('.vtab').forEach((b) => {
      b.classList.toggle('on', b.dataset.view === view);
    });
    $('q').placeholder = view === 'trouble'
      ? 'Gejala atau pesan BITE\u2026 contoh: gear disagree, shimmy, PSEU light on'
      : 'Cari manual\u2026 contoh: hydraulic reservoir pressurization';
    document.body.classList.toggle('trouble', view === 'trouble');
    if (view === 'trouble') {
      if (S.q.trim()) runFaults();
      else { troubleHint(); resetReader(); }
    } else if (S.q.trim()) {
      runSearch();
    } else {
      $('resultCount').textContent = 'Belum ada pencarian';
      $('resultsList').innerHTML = '';
      resetReader();
    }
  }

  /* ---------------- reader ---------------- */
  function resetReader() {
    S.pickedId = null;
    document.body.classList.remove('reading');
    $('reader').innerHTML =
      `<div class="empty-state">
        <div class="empty-mark">737</div>
        <h1>B737NG Tech Assistant</h1>
        <p>Ketik kata kunci apa pun — nama sistem, bagian pesawat, nomor ATA, atau potongan kalimat dari manual.</p>
        <div class="examples">
          <button type="button" class="ex" data-ex="hydraulic reservoir pressurization">hydraulic reservoir</button>
          <button type="button" class="ex" data-ex="landing gear">landing gear</button>
          <button type="button" class="ex" data-ex="thrust reverser">thrust reverser</button>
          <button type="button" class="ex" data-ex="29-09-00">29-09-00</button>
          <button type="button" class="ex" data-ex="window heat">window heat</button>
          <button type="button" class="ex" data-ex="engine fire">engine fire</button>
        </div>
      </div>`;
  }

  async function pick(id, scroll = true) {
    if (!id) return;
    S.pickedId = id;
    document.querySelectorAll('.hit').forEach((el) => {
      el.classList.toggle('active', el.dataset.id === id);
    });
    document.body.classList.add('reading');

    const reader = $('reader');
    reader.innerHTML = '<div class="empty-state"><p>Memuat bagian\u2026</p></div>';
    let d;
    try {
      d = await api('/api/doc', { id, q: S.q });
    } catch (e) {
      reader.innerHTML = '<div class="no-hits">Bagian tidak bisa dimuat. Coba lagi.</div>';
      return;
    }
    if (S.pickedId !== id) return;

    const pg = pageLabel(d);
    reader.innerHTML =
      `<div class="reader-head">
        <button type="button" class="back" id="backBtn">\u2190 Kembali ke hasil</button>
        <div class="hit-top">
          <span class="tag manual">${esc(d.manualLabel)}</span>
          <span class="tag ata">ATA ${esc(d.ata)}</span>
          ${d.chapter ? `<span class="tag">${esc(d.chapter)}</span>` : ''}
        </div>
        <h1>${esc(d.title)}</h1>
        <div class="reader-meta">
          <span>${esc(d.manualName)}</span>
          ${pg ? `<span>· Halaman ${esc(pg)}</span>` : ''}
          ${d.source ? `<span>· ${esc(d.source)}</span>` : ''}
        </div>
        <div class="actions">
          <button type="button" id="copyBtn">Salin teks</button>
          <button type="button" id="printBtn">Cetak / PDF</button>
        </div>
      </div>
      ${pageGallery(d)}
      ${d.pdf ? '<h2 class="docsub">Teks hasil ekstraksi</h2>' : ''}
      <pre class="doc">${mark(d.text, d.ranges)}${d.truncated ? esc('\n\n\u2014 teks dipotong \u2014') : ''}</pre>`;

    if (scroll) reader.scrollTop = 0;

    $('backBtn')?.addEventListener('click', () => {
      document.body.classList.remove('reading');
      document.querySelector('.hit.active')?.focus();
    });
    $('copyBtn')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      try {
        await navigator.clipboard.writeText(d.title + '\n\n' + d.text);
        btn.textContent = 'Tersalin \u2713';
      } catch {
        btn.textContent = 'Gagal menyalin';
      }
      setTimeout(() => { btn.textContent = 'Salin teks'; }, 1600);
    });
    $('printBtn')?.addEventListener('click', () => window.print());
  }

  /* ---------------- events ---------------- */
  const dispatchSearch = () => (S.view === 'trouble' ? runFaults() : runSearch());

  $('searchForm').addEventListener('submit', (e) => {
    e.preventDefault();
    S.q = $('q').value;
    dispatchSearch();
  });

  document.querySelectorAll('.vtab').forEach((b) => {
    b.addEventListener('click', () => setView(b.dataset.view));
  });

  let typing;
  $('q').addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(() => {
      const v = $('q').value;
      if (v !== S.q) { S.q = v; dispatchSearch(); }
    }, 230);
  });

  $('modeBtn').addEventListener('click', () => {
    S.mode = S.mode === 'all' ? 'any' : 'all';
    const btn = $('modeBtn');
    btn.textContent = S.mode === 'all' ? 'SEMUA KATA' : 'SALAH SATU';
    btn.classList.toggle('any', S.mode === 'any');
    if (S.q.trim()) runSearch();
  });

  $('filters').addEventListener('click', (e) => {
    const chip = e.target.closest('.chip');
    if (!chip) return;
    S[chip.dataset.k] = chip.dataset.v;
    renderFilters();
    if (S.q.trim()) runSearch();
  });

  $('resetFilters').addEventListener('click', () => {
    S.manual = 'all';
    S.ata = 'all';
    renderFilters();
    if (S.q.trim()) runSearch();
  });

  $('resultsList').addEventListener('click', (e) => {
    const hit = e.target.closest('.hit');
    if (hit && hit.dataset.id) pick(hit.dataset.id);
  });

  $('reader').addEventListener('click', (e) => {
    const ex = e.target.closest('.ex');
    if (ex) {
      $('q').value = ex.dataset.ex;
      S.q = ex.dataset.ex;
      dispatchSearch();
      $('q').focus();
    }
  });

  document.addEventListener('keydown', (e) => {
    const inField = /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);
    if (e.key === '/' && !inField) {
      e.preventDefault();
      $('q').focus();
      $('q').select();
      return;
    }
    if (e.key === 'Escape' && document.activeElement === $('q')) {
      if ($('q').value === '') {
        S.q = '';
        runSearch();
      }
      return;
    }
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && !inField && S.hits.length) {
      e.preventDefault();
      const items = [...document.querySelectorAll('.hit')];
      if (!items.length) return;
      let idx = items.findIndex((el) => el.classList.contains('active'));
      idx = e.key === 'ArrowDown' ? Math.min(items.length - 1, idx + 1) : Math.max(0, idx - 1);
      items.forEach((el, i) => el.classList.toggle('active', i === idx));
      items[idx].scrollIntoView({ block: 'nearest' });
      pick(items[idx].dataset.id, false);
    }
  });

  boot();
})();
