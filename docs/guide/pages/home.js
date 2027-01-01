window.GUIDE_PAGES = window.GUIDE_PAGES || {};

window.GUIDE_PAGES['home'] = {
  title: 'QA TUI Orchestrator - Panduan Operasional',
  render: () => `
    <section class="hero-block">
      <h1 class="hero-title">QA TUI ORCHESTRATOR</h1>
      <p class="hero-sub-serif">Panduan operasional modular untuk setup, Manual E2E, dan Smart Automation.</p>
      <p class="hero-lead">
        Setiap topik dipisahkan ke modul halamannya sendiri agar fokus dibaca dan langsung bisa dipraktikkan. Pilih
        bagian yang kamu butuhkan di bawah, lengkap dengan contoh pengisian dan perintah siap salin.
      </p>

      <div class="hero-ctas">
        <a href="#/setup" class="btn-primary">Mulai dari Setup (4 Langkah)</a>
        <a href="#/manual-e2e" class="btn-secondary">Pelajari Manual E2E</a>
      </div>

      <div class="meta-strip">
        <div>
          <div class="meta-label">Stack Inti</div>
          <div class="meta-value">Python 3.11+ · Textual · Playwright</div>
        </div>
        <div>
          <div class="meta-label">Manual E2E</div>
          <div class="meta-value">Console + 4xx/5xx + Error Banner</div>
        </div>
        <div>
          <div class="meta-label">Smart Automation</div>
          <div class="meta-value">Inspect Path -> Variabel Otomatis</div>
        </div>
        <div>
          <div class="meta-label">Output Laporan</div>
          <div class="meta-value">Excel 4+ Sheet &amp; HTML 6 Slide</div>
        </div>
      </div>
    </section>

    <section class="section-block">
      <h2>Pilih Halaman Panduan</h2>
      <p class="section-desc">
        Setiap halaman fokus membahas satu area secara tuntas tanpa mencampur topik lain.
      </p>

      <div class="topic-grid">
        <a href="#/setup" class="topic-card">
          <div>
            <div class="topic-num">01 / INSTALASI</div>
            <h3>Setup &amp; Konfigurasi Awal</h3>
            <p class="topic-desc">Virtualenv Windows/macOS, install dependencies &amp; Chromium, template <code>.env</code> siap salin, serta checklist progres.</p>
          </div>
          <span class="topic-link-label">Buka halaman Setup</span>
        </a>

        <a href="#/manual-e2e" class="topic-card">
          <div>
            <div class="topic-num">02 / PENGUJIAN MANUAL</div>
            <h3>Manual E2E &amp; Error Evidence</h3>
            <p class="topic-desc">Contoh pengisian form siap salin, status <code>Auto</code>, tangkapan console + HTTP 4xx/5xx + response body, dan screenshot ber-banner.</p>
          </div>
          <span class="topic-link-label">Buka halaman Manual E2E</span>
        </a>

        <a href="#/smart-inspect" class="topic-card">
          <div>
            <div class="topic-num">03 / OTOMASI CERDAS</div>
            <h3>Smart Path &amp; Endpoint Inspector</h3>
            <p class="topic-desc">Cara inspect <code>/login</code> maupun <code>/api/v1/login</code> agar variabel muncul otomatis, plus template JSON siap salin.</p>
          </div>
          <span class="topic-link-label">Buka halaman Smart Inspect</span>
        </a>

        <a href="#/tui-hubs" class="topic-card">
          <div>
            <div class="topic-num">04 / ANTARMUKA TUI</div>
            <h3>Peta 6 Tombol Inti TUI</h3>
            <p class="topic-desc">Fungsi detail 6 tombol sidebar (Setup, Recon, Manual, Custom, Suite, Report) dan urutan alur kerja end-to-end.</p>
          </div>
          <span class="topic-link-label">Buka halaman 6 Tombol TUI</span>
        </a>

        <a href="#/cli" class="topic-card">
          <div>
            <div class="topic-num">05 / REFERENSI TEKNIS</div>
            <h3>CLI Mandiri, Output &amp; Shortcuts</h3>
            <p class="topic-desc">Daftar perintah terminal mandiri siap salin, lokasi file artefak di <code>output/</code>, dan keyboard shortcuts TUI.</p>
          </div>
          <span class="topic-link-label">Buka halaman CLI &amp; Output</span>
        </a>
      </div>
    </section>
  `
};
