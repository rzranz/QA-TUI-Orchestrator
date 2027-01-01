(() => {
  const stage = document.getElementById('mainStage');
  const routeLinks = Array.from(document.querySelectorAll('.mode-link[data-route]'));

  // 1. Theme Toggle (Synced with <html>.dark for zero initial flash)
  const themeBtn = document.getElementById('themeToggleBtn');
  function applyTheme(theme) {
    const isDark = theme === 'dark';
    document.documentElement.classList.toggle('dark', isDark);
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
      const next = document.documentElement.classList.contains('dark') ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('qa_tui_guide_theme_v2', next); } catch (_) {}
    });
  }

  // 2. Copy Helper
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

  function bindStageControls() {
    // Copy buttons
    stage.querySelectorAll('[data-copy]').forEach((btn) => {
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

    // OS Switcher (Setup page)
    const osTabs = Array.from(stage.querySelectorAll('.os-tab'));
    const osPanels = Array.from(stage.querySelectorAll('.os-panel'));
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

    // Setup Checklist Progress
    const setupChecks = Array.from(stage.querySelectorAll('input[data-setup-step]'));
    const progressPill = stage.querySelector('#setupProgressPill');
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
  }

  // 3. Smooth Zero-Flash Hash Router
  function parseHash() {
    const raw = (location.hash || '#/').replace(/^#\/?/, '');
    const [routePart, anchorPart] = raw.split('#');
    const cleanRoute = (routePart || 'home').replace(/\/+$/, '') || 'home';
    return {
      route: window.GUIDE_PAGES && window.GUIDE_PAGES[cleanRoute] ? cleanRoute : 'home',
      anchor: anchorPart || ''
    };
  }

  function renderCurrentRoute() {
    const { route, anchor } = parseHash();
    const pageDef = (window.GUIDE_PAGES && window.GUIDE_PAGES[route]) || window.GUIDE_PAGES['home'];
    if (!pageDef) return;

    document.title = pageDef.title;
    stage.innerHTML = `<div class="stage-enter">${pageDef.render()}</div>`;

    routeLinks.forEach((link) => {
      const isActive = link.dataset.route === route;
      link.classList.toggle('active', isActive);
      if (isActive) {
        link.setAttribute('aria-current', 'page');
      } else {
        link.removeAttribute('aria-current');
      }
    });

    bindStageControls();

    if (anchor) {
      const targetEl = document.getElementById(anchor);
      if (targetEl) {
        targetEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
        return;
      }
    }
    window.scrollTo({ top: 0, behavior: 'auto' });
  }

  window.addEventListener('hashchange', renderCurrentRoute);
  renderCurrentRoute();

  // 4. Cross-Page Spotlight Search (Ctrl+K)
  const searchIndex = [
    { title: 'Beranda Panduan QA TUI Orchestrator', meta: 'Ringkasan sistem & peta 5 halaman panduan', href: '#/' },
    { title: 'Setup & Instalasi dari Nol', meta: 'Virtualenv Windows/macOS, pip install, playwright install chromium', href: '#/setup' },
    { title: 'Template File .env (Gemini & Claude)', meta: 'Setup · AI_PROVIDER, GEMINI_API_KEY, GEMINI_MODEL', href: '#/setup#step-env' },
    { title: 'Manual E2E Recorder & Contoh Pengisian', meta: 'Status Auto, Console + HTTP 4xx/5xx + Response Body, QA Evidence Banner', href: '#/manual-e2e' },
    { title: 'Screenshot Error Unik per Bug (TC-xxx_err_01.png)', meta: 'Manual E2E · Highlight elemen error + banner detail halaman', href: '#/manual-e2e#cara-kerja-evidence' },
    { title: 'Smart Automation: Inspect Path Web Form (/login)', meta: 'Inspect Path DOM -> username, password otomatis tanpa Recon', href: '#/smart-inspect' },
    { title: 'Smart Automation: Inspect API Endpoint (/api/v1/login)', meta: 'OpenAPI/Swagger & Probe 422 -> email, password, 5 HTTP method', href: '#/smart-inspect#contoh-api' },
    { title: 'Template JSON api_scenarios.json & ui_scenarios.json', meta: 'Smart Automation · Siap copy-paste ke tests/data/', href: '#/smart-inspect#template-json' },
    { title: 'Peta 6 Tombol Inti TUI', meta: 'Setup & Auth, Recon Scan, Manual QA, Custom Test, Auto Suite, Report Hub', href: '#/tui-hubs' },
    { title: 'Perintah CLI Mandiri', meta: 'recon_worker, record_worker, path_inspector, custom_api_runner, report_builder', href: '#/cli' },
    { title: 'Output, Artefak & Keyboard Shortcuts', meta: 'raw_findings.json, Manual_Testing_Report.xlsx, QA_Report.html, Ctrl+K', href: '#/cli#output-shortcuts' }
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
      a.addEventListener('click', () => closeSearch());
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
