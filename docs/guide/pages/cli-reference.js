window.GUIDE_PAGES = window.GUIDE_PAGES || {};

window.GUIDE_PAGES['cli'] = {
  title: 'CLI, Output & Shortcuts - QA TUI Orchestrator',
  render: () => `
    <nav class="breadcrumb" aria-label="Breadcrumb">
      <a href="#/">Beranda</a>
      <span aria-hidden="true">/</span>
      <span>05. CLI, Output &amp; Shortcuts</span>
    </nav>

    <header class="page-head">
      <h1>CLI Mandiri, Output &amp; Shortcuts</h1>
      <p>Halaman ini khusus berisi perintah terminal mandiri siap copy-paste, peta file output, serta daftar keyboard shortcuts TUI.</p>
    </header>

    <section class="section-block">
      <h2>Perintah CLI Mandiri</h2>
      <p class="section-desc">Setiap worker dapat dipanggil langsung tanpa membuka TUI untuk kebutuhan CI atau debugging cepat.</p>

      <div class="code-card">
        <div class="code-head">
          <span>Auth &amp; Recon Scan</span>
          <button type="button" class="copy-btn" data-copy="python -m src.workers.recon_worker --auth https://example.com&#10;python -m src.workers.recon_worker --scan https://example.com --max-depth 2">Salin</button>
        </div>
        <pre>python -m src.workers.recon_worker --auth https://example.com
python -m src.workers.recon_worker --scan https://example.com --max-depth 2</pre>
      </div>

      <div class="code-card">
        <div class="code-head">
          <span>Manual E2E Recorder &amp; Smart Path Inspector</span>
          <button type="button" class="copy-btn" data-copy='python -m src.workers.record_worker --record https://example.com --module Auth --title "Login E2E" --status Auto --test-type E2E --capture-4xx&#10;python -m src.workers.path_inspector --base-url https://example.com --path /login&#10;python -m src.workers.path_inspector --base-url https://example.com --path /api/login --mode api'>Salin</button>
        </div>
        <pre>python -m src.workers.record_worker --record https://example.com --module Auth --title "Login E2E" --status Auto --test-type E2E --capture-4xx
python -m src.workers.path_inspector --base-url https://example.com --path /login
python -m src.workers.path_inspector --base-url https://example.com --path /api/login --mode api</pre>
      </div>

      <div class="code-card">
        <div class="code-head">
          <span>Custom API / UI, Auto Regression &amp; Generate Laporan</span>
          <button type="button" class="copy-btn" data-copy="python -m src.workers.custom_api_runner --url https://example.com&#10;python -m src.workers.custom_ui_runner --url https://example.com --headed&#10;python -m src.workers.auto_runner --mode pending&#10;python -m src.reporting.report_builder&#10;python -m src.reporting.html_report_builder">Salin</button>
        </div>
        <pre>python -m src.workers.custom_api_runner --url https://example.com
python -m src.workers.custom_ui_runner --url https://example.com --headed
python -m src.workers.auto_runner --mode pending
python -m src.reporting.report_builder
python -m src.reporting.html_report_builder</pre>
      </div>
    </section>

    <section class="section-block" id="output-shortcuts">
      <div class="two-col">
        <div>
          <h2>Output &amp; Artefak Proyek</h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Lokasi File</th>
                  <th>Fungsi</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><code>output/raw_findings.json</code></td>
                  <td>Single source of truth seluruh temuan, test case, bug, dan performa.</td>
                </tr>
                <tr>
                  <td><code>output/Manual_Testing_Report.xlsx</code></td>
                  <td>Laporan Excel 4+ sheet lengkap dengan chart dan hyperlink evidence.</td>
                </tr>
                <tr>
                  <td><code>output/QA_Report.html</code></td>
                  <td>Presentasi HTML 6 slide + lampiran detail QA Lead &amp; Dev.</td>
                </tr>
                <tr>
                  <td><code>output/evidence/TC-xxx_err_01.png</code></td>
                  <td>Screenshot khusus momen error lengkap dengan QA Evidence Banner.</td>
                </tr>
                <tr>
                  <td><code>output/session*.json</code></td>
                  <td>Cookies, sessionStorage, dan <code>post_auth_url</code> pasca-login.</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div>
          <h2>Keyboard Shortcuts</h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th style="width: 145px;">Tombol</th>
                  <th>Fungsi</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><kbd>Ctrl+K</kbd></td>
                  <td>Buka pencarian cepat lintas halaman di panduan ini.</td>
                </tr>
                <tr>
                  <td><kbd>Tab</kbd> / <kbd>Shift+Tab</kbd></td>
                  <td>Berpindah fokus antar kontrol di TUI dan modal.</td>
                </tr>
                <tr>
                  <td><kbd>Enter</kbd></td>
                  <td>Buka detail baris temuan, evidence, dan tombol Copy Issue (MD).</td>
                </tr>
                <tr>
                  <td><kbd>r</kbd> / <kbd>x</kbd> / <kbd>q</kbd></td>
                  <td>Refresh tabel (<code>r</code>), Stop worker (<code>x</code>), Keluar TUI (<code>q</code>).</td>
                </tr>
                <tr>
                  <td><kbd>Esc</kbd></td>
                  <td>Tutup modal atau dialog aktif tanpa menjalankan aksi.</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </section>

    <nav class="page-pager" aria-label="Navigasi Halaman">
      <a href="#/tui-hubs" class="pager-link">
        <span class="pager-dir">Sebelumnya</span>
        <span class="pager-title">04. Peta 6 Tombol Inti TUI</span>
      </a>
      <a href="#/" class="pager-link pager-next">
        <span class="pager-dir">Kembali</span>
        <span class="pager-title">Beranda Panduan</span>
      </a>
    </nav>
  `
};
