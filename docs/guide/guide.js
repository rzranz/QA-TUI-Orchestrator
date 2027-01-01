(() => {
  const isSubpage = document.body.dataset.guideRoot === '..';
  const rootPrefix = isSubpage ? '../' : '';
  const subPrefix = isSubpage ? '' : 'guide/';

  // 1. Theme Toggle (Light default + Calm Dark Mode)
  const themeBtn = document.getElementById('themeToggleBtn');
  function applyTheme(theme) {
    const isDark = theme === 'dark';
    document.body.classList.toggle('dark', isDark);
    if (themeBtn) {
      themeBtn.textContent = isDark ? 'Mode Terang' : 'Mode Gelap';
      themeBtn.setAttribute('aria-pressed', isDark ? 'true' : 'false');
    }
  }
  let initialTheme = 'light';
  try {
    const saved = localStorage.getItem('qa_tui_guide_theme_v2');
    if (saved === 'dark' || saved === 'light') initialTheme = saved;
  } catch (_) {}
  applyTheme(initialTheme);

  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      const next = document.body.classList.contains('dark') ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('qa_tui_guide_theme_v2', next); } catch (_) {}
    });
  }

  // 2. Copy Buttons (https:// and file:// fallback)
  function fallbackCopy(text) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  }

  document.querySelectorAll('[data-copy]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const text = btn.getAttribute('data-copy') || '';
      const original = btn.textContent;
      let copied = false;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext && location.protocol !== 'file:') {
          await navigator.clipboard.writeText(text);
          copied = true;
        }
      } catch (_) {
        copied = false;
      }
      if (!copied) {
        try { copied = fallbackCopy(text); } catch (_) { copied = false; }
      }
      btn.textContent = copied ? 'Tersalin' : 'Gagal';
      setTimeout(() => { btn.textContent = original; }, 1500);
    });
  });

  // 3. OS Switcher (Setup page)
  const osTabs = Array.from(document.querySelectorAll('.os-tab'));
  const osPanels = Array.from(document.querySelectorAll('.os-panel'));
  osTabs.forEach((btn) => {
    btn.addEventListener('click', () => {
      const key = btn.dataset.os;
      osTabs.forEach((t) => {
        const active = t.dataset.os === key;
        t.classList.toggle('active', active);
        t.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      osPanels.forEach((p) => p.classList.toggle('active', p.id === 'os-' + key));
    });
  });

  // 4. Persistent Setup Checklist (Setup page)
  const setupChecks = Array.from(document.querySelectorAll('input[data-setup-step]'));
  const progressPill = document.getElementById('setupProgressPill');
  if (setupChecks.length && progressPill) {
    function updateSetupProgress() {
      const done = setupChecks.filter((c) => c.checked).length;
      progressPill.textContent = `${done} / ${setupChecks.length} Selesai`;
      progressPill.classList.toggle('done', done === setupChecks.length);
      try {
        localStorage.setItem('qa_tui_setup_progress', JSON.stringify(setupChecks.map((c) => c.checked)));
      } catch (_) {}
    }
    try {
      const saved = JSON.parse(localStorage.getItem('qa_tui_setup_progress') || '[]');
      if (Array.isArray(saved)) {
        setupChecks.forEach((c, i) => { c.checked = Boolean(saved[i]); });
      }
    } catch (_) {}
    updateSetupProgress();
    setupChecks.forEach((c) => c.addEventListener('change', updateSetupProgress));
  }

  // 5. Cross-Page Spotlight Search (Ctrl+K)
  const searchIndex = [
    { title: 'Beranda Panduan QA TUI Orchestrator', meta: 'Ringkasan sistem & peta 5 halaman panduan', href: `${rootPrefix}qa-tui-guide.html` },
    { title: 'Setup & Instalasi dari Nol', meta: 'Virtualenv Windows/macOS, pip install, playwright install chromium', href: `${subPrefix}setup.html` },
    { title: 'Template File .env (Gemini & Claude)', meta: 'Setup · AI_PROVIDER, GEMINI_API_KEY, GEMINI_MODEL', href: `${subPrefix}setup.html#step-env` },
    { title: 'Manual E2E Recorder & Contoh Pengisian', meta: 'Status Auto, Console + HTTP 4xx/5xx + Response Body, QA Evidence Banner', href: `${subPrefix}manual-e2e.html` },
    { title: 'Screenshot Error Unik per Bug (TC-xxx_err_01.png)', meta: 'Manual E2E · Highlight elemen error + banner detail halaman', href: `${subPrefix}manual-e2e.html#cara-kerja-evidence` },
    { title: 'Smart Automation: Inspect Path Web Form (/login)', meta: 'Inspect Path DOM -> username, password otomatis tanpa Recon', href: `${subPrefix}smart-automation.html` },
    { title: 'Smart Automation: Inspect API Endpoint (/api/v1/login)', meta: 'OpenAPI/Swagger & Probe 422 -> email, password, 5 HTTP method', href: `${subPrefix}smart-automation.html#contoh-api` },
    { title: 'Template JSON api_scenarios.json & ui_scenarios.json', meta: 'Smart Automation · Siap copy-paste ke tests/data/', href: `${subPrefix}smart-automation.html#template-json` },
    { title: 'Peta 6 Tombol Inti TUI', meta: 'Setup & Auth, Recon Scan, Manual QA, Custom Test, Auto Suite, Report Hub', href: `${subPrefix}tui-hubs.html` },
    { title: 'Perintah CLI Mandiri', meta: 'recon_worker, record_worker, path_inspector, custom_api_runner, report_builder', href: `${subPrefix}cli-reference.html` },
    { title: 'Output, Artefak & Keyboard Shortcuts', meta: 'raw_findings.json, Manual_Testing_Report.xlsx, QA_Report.html, Ctrl+K', href: `${subPrefix}cli-reference.html#output-shortcuts` }
  ];

  const backdrop = document.getElementById('searchBackdrop');
  const triggerBtn = document.getElementById('searchTriggerBtn');
  const closeBtn = document.getElementById('searchCloseBtn');
  const input = document.getElementById('searchInput');
  const results = document.getElementById('searchResults');

  function renderSearch(query) {
    if (!results) return;
    const q = (query || '').trim().toLowerCase();
    const matched = q
      ? searchIndex.filter((item) => (item.title + ' ' + item.meta).toLowerCase().includes(q))
      : searchIndex;
    results.innerHTML = '';
    if (!matched.length) {
      const empty = document.createElement('div');
      empty.className = 'search-empty';
      empty.textContent = 'Tidak ditemukan topik yang cocok. Coba: setup, .env, E2E, login, API, CLI.';
      results.appendChild(empty);
      return;
    }
    matched.forEach((item) => {
      const a = document.createElement('a');
      a.className = 'search-item';
      a.href = item.href;
      a.innerHTML = `<span class="search-item-title">${item.title}</span><span class="search-item-meta">${item.meta}</span>`;
      results.appendChild(a);
    });
  }

  function openSearch() {
    if (!backdrop || !input) return;
    backdrop.classList.add('open');
    input.value = '';
    renderSearch('');
    input.focus();
  }

  function closeSearch() {
    if (!backdrop) return;
    backdrop.classList.remove('open');
    if (triggerBtn) triggerBtn.focus();
  }

  if (triggerBtn) triggerBtn.addEventListener('click', openSearch);
  if (closeBtn) closeBtn.addEventListener('click', closeSearch);
  if (backdrop) {
    backdrop.addEventListener('click', (e) => {
      if (e.target === backdrop) closeSearch();
    });
  }
  if (input) input.addEventListener('input', () => renderSearch(input.value));

  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      openSearch();
    } else if (e.key === 'Escape' && backdrop && backdrop.classList.contains('open')) {
      closeSearch();
    }
  });
})();
