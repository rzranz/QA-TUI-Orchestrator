window.GUIDE_PAGES = window.GUIDE_PAGES || {};

window.GUIDE_PAGES['setup'] = {
  title: 'Setup & Instalasi - QA TUI Orchestrator',
  render: () => `
    <nav class="breadcrumb" aria-label="Breadcrumb">
      <a href="#/">Beranda</a>
      <span aria-hidden="true">/</span>
      <span>01. Setup &amp; Instalasi</span>
    </nav>

    <header class="page-head">
      <div class="page-head-row">
        <div>
          <h1>Setup &amp; Instalasi dari Nol</h1>
          <p>Halaman ini khusus membahas persiapan environment Python, Chromium Playwright, konfigurasi <code>.env</code>, dan verifikasi instalasi.</p>
        </div>
        <div class="progress-pill" id="setupProgressPill">0 / 4 Selesai</div>
      </div>
    </header>

    <section class="stack-list">
      <article class="panel-card">
        <div class="step-top">
          <div class="step-title-row">
            <span class="step-index">STEP 01</span>
            <h2>Buat &amp; Aktifkan Virtual Environment</h2>
          </div>
          <label class="check-label" for="chk-step-1">
            <input type="checkbox" id="chk-step-1" data-setup-step="1" />
            <span>Selesai</span>
          </label>
        </div>
        <p class="step-note">Pastikan Python 3.11+ sudah terpasang, lalu pilih sistem operasi kamu untuk menyalin perintah aktivasi virtualenv.</p>

        <div class="os-tabs" role="tablist" aria-label="Pilih OS">
          <button type="button" class="os-tab active" role="tab" aria-selected="true" data-os="win">Windows (PowerShell)</button>
          <button type="button" class="os-tab" role="tab" aria-selected="false" data-os="unix">macOS / Linux</button>
        </div>

        <div class="os-panel active" id="os-win">
          <div class="code-card">
            <div class="code-head">
              <span>PowerShell</span>
              <button type="button" class="copy-btn" data-copy="python -m venv .venv&#10;.venv\\Scripts\\Activate.ps1">Salin</button>
            </div>
            <pre>python -m venv .venv
.venv\\Scripts\\Activate.ps1</pre>
          </div>
        </div>

        <div class="os-panel" id="os-unix">
          <div class="code-card">
            <div class="code-head">
              <span>Bash / Zsh</span>
              <button type="button" class="copy-btn" data-copy="python3 -m venv .venv&#10;source .venv/bin/activate">Salin</button>
            </div>
            <pre>python3 -m venv .venv
source .venv/bin/activate</pre>
          </div>
        </div>
      </article>

      <article class="panel-card">
        <div class="step-top">
          <div class="step-title-row">
            <span class="step-index">STEP 02</span>
            <h2>Install Dependencies &amp; Browser Chromium</h2>
          </div>
          <label class="check-label" for="chk-step-2">
            <input type="checkbox" id="chk-step-2" data-setup-step="2" />
            <span>Selesai</span>
          </label>
        </div>
        <p class="step-note">Memasang paket inti dari <code>requirements.txt</code> (Textual, Playwright, Pydantic, OpenPyXL, Google GenAI, Pytest) beserta binary Chromium.</p>
        <div class="code-card">
          <div class="code-head">
            <span>Terminal</span>
            <button type="button" class="copy-btn" data-copy="pip install -r requirements.txt&#10;playwright install chromium">Salin</button>
          </div>
          <pre>pip install -r requirements.txt
playwright install chromium</pre>
        </div>
      </article>

      <article class="panel-card" id="step-env">
        <div class="step-top">
          <div class="step-title-row">
            <span class="step-index">STEP 03</span>
            <h2>Siapkan File <code>.env</code> (Opsional untuk AI Synthesis)</h2>
          </div>
          <label class="check-label" for="chk-step-3">
            <input type="checkbox" id="chk-step-3" data-setup-step="3" />
            <span>Selesai</span>
          </label>
        </div>
        <p class="step-note">Salin konfigurasi berikut ke file <code>.env</code> di root proyek. Tanpa API key pun, fitur Recon, Manual E2E, Smart Automation, dan Export Excel/HTML tetap berjalan penuh.</p>
        <div class="code-card">
          <div class="code-head">
            <span>Template .env (mengacu pada .env.example)</span>
            <button type="button" class="copy-btn" data-copy="AI_PROVIDER=auto&#10;GEMINI_API_KEY=isi_api_key_gemini_kamu&#10;GEMINI_MODEL=gemini-2.5-flash">Salin</button>
          </div>
          <pre># AI Provider: auto | claude | gemini
AI_PROVIDER=auto

# Opsi A: Gemini
GEMINI_API_KEY=isi_api_key_gemini_kamu
GEMINI_MODEL=gemini-2.5-flash

# Opsi B: Claude (hapus tanda # jika ingin memakai Claude)
# ANTHROPIC_BASE_URL=https://api.anthropic.com/v1
# ANTHROPIC_AUTH_TOKEN=isi_token_anthropic_kamu
# CLAUDE_MODEL=claude-sonnet-4-20250514</pre>
        </div>
      </article>

      <article class="panel-card">
        <div class="step-top">
          <div class="step-title-row">
            <span class="step-index">STEP 04</span>
            <h2>Verifikasi Unit Test &amp; Jalankan TUI</h2>
          </div>
          <label class="check-label" for="chk-step-4">
            <input type="checkbox" id="chk-step-4" data-setup-step="4" />
            <span>Selesai</span>
          </label>
        </div>
        <p class="step-note">Jalankan smoke unit test untuk memastikan seluruh modul siap, lalu buka aplikasi TUI utama.</p>
        <div class="code-card">
          <div class="code-head">
            <span>Verifikasi &amp; Mulai</span>
            <button type="button" class="copy-btn" data-copy="python -m pytest tests/test_smoke_unit.py -q&#10;python -m src.tui.app">Salin</button>
          </div>
          <pre>python -m pytest tests/test_smoke_unit.py -q
python -m src.tui.app</pre>
        </div>
      </article>
    </section>

    <nav class="page-pager" aria-label="Navigasi Halaman">
      <a href="#/" class="pager-link">
        <span class="pager-dir">Sebelumnya</span>
        <span class="pager-title">Beranda Panduan</span>
      </a>
      <a href="#/manual-e2e" class="pager-link pager-next">
        <span class="pager-dir">Selanjutnya</span>
        <span class="pager-title">02. Manual E2E &amp; Error Evidence</span>
      </a>
    </nav>
  `
};
