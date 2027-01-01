window.GUIDE_PAGES = window.GUIDE_PAGES || {};

window.GUIDE_PAGES['tui-hubs'] = {
  title: 'Peta 6 Tombol Inti TUI - QA TUI Orchestrator',
  render: () => `
    <nav class="breadcrumb" aria-label="Breadcrumb">
      <a href="#/">Beranda</a>
      <span aria-hidden="true">/</span>
      <span>04. Peta 6 Tombol Inti TUI</span>
    </nav>

    <header class="page-head">
      <h1>Peta 6 Tombol Inti TUI</h1>
      <p>Halaman ini khusus memetakan fungsi setiap tombol pada sidebar kiri TUI dan urutan alur kerja QA dari awal hingga laporan.</p>
    </header>

    <section class="section-block">
      <h2>Daftar 6 Tombol Hub</h2>
      <p class="section-desc">
        Seluruh fitur dikelompokkan menjadi 6 hub agar sidebar TUI tetap ringkas dan bebas scroll panjang.
      </p>

      <div class="two-col">
        <article class="panel-card">
          <div class="step-top">
            <h3>01. Setup &amp; Auth Hub</h3>
            <code>#btn-hub-setup</code>
          </div>
          <ul class="clean-list">
            <li><strong>Auth (Login Manual Chrome)</strong>Login manual termasuk SSO/OTP; menyimpan <code>session.json</code>, <code>session_storage.json</code>, dan <code>post_auth_url</code>.</li>
            <li><strong>Setup Project &amp; Doc Acuan</strong>Atur Environment, Release Wave, QA PIC, serta link staging/doc acuan.</li>
            <li><strong>Clear Session (Switch Guest)</strong>Menghapus sesi tersimpan untuk uji akses tanpa login.</li>
          </ul>
        </article>

        <article class="panel-card">
          <div class="step-top">
            <h3>02. Recon Scan</h3>
            <code>#btn-recon</code>
          </div>
          <ul class="clean-list">
            <li><strong>Read-Only Crawl (1 Klik)</strong>Memetakan halaman, console error, network error (&gt;= 400), mobile overflow (375x812), dan form DOM.</li>
            <li><strong>Redirect Pasca-Login</strong>Jika start URL masih <code>/login</code> saat sesi aktif, otomatis dialihkan ke <code>post_auth_url</code> tersimpan.</li>
          </ul>
        </article>

        <article class="panel-card">
          <div class="step-top">
            <h3>03. Manual QA Hub</h3>
            <code>#btn-hub-manual</code>
          </div>
          <ul class="clean-list">
            <li><strong>Record Manual E2E</strong>Merekam alur lintas halaman, status <code>Auto</code>, tangkap error + response body + QA Evidence Banner.</li>
            <li><strong>Tambah Bug / Missed Req</strong>Form terstruktur lengkap dengan prioritas, platform, assignee, dan referensi Taiga.</li>
            <li><strong>Audit Formula / Log CRUD</strong>Verifikasi rumus analitik atau matriks hak akses RBAC langsung ke laporan.</li>
          </ul>
        </article>

        <article class="panel-card">
          <div class="step-top">
            <h3>04. Custom Test Hub</h3>
            <code>#btn-hub-custom</code>
          </div>
          <ul class="clean-list">
            <li><strong>Smart Automation (Inspect Path)</strong>Deteksi variabel form UI atau API endpoint otomatis tanpa wajib Recon dulu.</li>
            <li><strong>Custom API &amp; Custom UI</strong>Uji endpoint (5 HTTP method) dan UI headless/headed dari ad-hoc maupun JSON.</li>
            <li><strong>Buka Folder Scenario Data</strong>Buka <code>tests/data/</code> langsung di File Explorer.</li>
          </ul>
        </article>

        <article class="panel-card">
          <div class="step-top">
            <h3>05. Auto &amp; Perf Suite</h3>
            <code>#btn-hub-suite</code>
          </div>
          <ul class="clean-list">
            <li><strong>Auto Regression</strong>Eksekusi pytest + Playwright untuk skenario Pending, Fail, atau Semua.</li>
            <li><strong>Guarded Performance (k6)</strong>Uji beban GET read-only terukur dengan VUs dan durasi yang bisa diatur.</li>
            <li><strong>Full Suite Pipeline</strong>Jalankan Regression lalu otomatis lanjut ke Perf k6 dalam 1 klik.</li>
          </ul>
        </article>

        <article class="panel-card">
          <div class="step-top">
            <h3>06. Report &amp; Data Hub</h3>
            <code>#btn-hub-report</code>
          </div>
          <ul class="clean-list">
            <li><strong>AI Synthesis + Excel + HTML</strong>Perkaya test case via Gemini, bangun Excel, lalu buka <code>QA_Report.html</code>.</li>
            <li><strong>Export Direct &amp; Copy Issue MD</strong>Export tanpa AI, dan salin bug Markdown dari detail temuan (tekan <code>Enter</code>).</li>
            <li><strong>Archive &amp; Reset Findings</strong>Arsipkan sesi lama ke <code>output/archive/&lt;timestamp&gt;/</code> sebelum pindah target.</li>
          </ul>
        </article>
      </div>
    </section>

    <nav class="page-pager" aria-label="Navigasi Halaman">
      <a href="#/smart-inspect" class="pager-link">
        <span class="pager-dir">Sebelumnya</span>
        <span class="pager-title">03. Smart Path Inspector</span>
      </a>
      <a href="#/cli" class="pager-link pager-next">
        <span class="pager-dir">Selanjutnya</span>
        <span class="pager-title">05. CLI, Output &amp; Shortcuts</span>
      </a>
    </nav>
  `
};
