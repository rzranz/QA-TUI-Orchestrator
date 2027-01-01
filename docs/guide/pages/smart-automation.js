window.GUIDE_PAGES = window.GUIDE_PAGES || {};

window.GUIDE_PAGES['smart-inspect'] = {
  title: 'Smart Path & Endpoint Inspector - QA TUI Orchestrator',
  render: () => `
    <nav class="breadcrumb" aria-label="Breadcrumb">
      <a href="#/">Beranda</a>
      <span aria-hidden="true">/</span>
      <span>03. Smart Path &amp; Endpoint Inspector</span>
    </nav>

    <header class="page-head">
      <h1>Smart Path &amp; Endpoint Inspector</h1>
      <p>Halaman ini khusus membahas cara memasukkan path web atau endpoint API agar tools otomatis menampilkan variabel yang harus diisi, tanpa perlu Recon terlebih dahulu.</p>
    </header>

    <section class="section-block">
      <h2>Contoh Pengisian di Modal Smart Automation</h2>
      <p class="section-desc">
        Di TUI, buka <strong>Custom Test (API / UI) -&gt; Form / Endpoint Automation</strong>. Masukkan path target,
        klik <strong>Inspect Path</strong>, lalu isi variabel yang muncul otomatis.
      </p>

      <div class="two-col">
        <article class="panel-card">
          <h3>Contoh A: Mode Web Form (<code>/login</code>)</h3>
          <p class="step-note">Playwright membaca DOM halaman secara headless lalu memunculkan input field yang terlihat.</p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Field</th>
                  <th>Contoh Isian</th>
                  <th style="width: 80px;">Salin</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Target URL</td>
                  <td><code>https://staging.example.com</code></td>
                  <td><button type="button" class="inline-copy-btn" data-copy="https://staging.example.com">Salin</button></td>
                </tr>
                <tr>
                  <td>Path Target</td>
                  <td><code>/login</code></td>
                  <td><button type="button" class="inline-copy-btn" data-copy="/login">Salin</button></td>
                </tr>
                <tr>
                  <td>Mode Inspeksi</td>
                  <td><code>Auto</code> atau <code>Web UI Form</code></td>
                  <td><span class="meta-label">Pilih</span></td>
                </tr>
                <tr>
                  <td>Hasil Inspect</td>
                  <td>Otomatis muncul: <code>username *</code>, <code>password *</code></td>
                  <td><span class="meta-label">Auto</span></td>
                </tr>
                <tr>
                  <td>Expected URL</td>
                  <td><code>/dashboard</code></td>
                  <td><button type="button" class="inline-copy-btn" data-copy="/dashboard">Salin</button></td>
                </tr>
                <tr>
                  <td>Expected Text</td>
                  <td><code>Dashboard</code></td>
                  <td><button type="button" class="inline-copy-btn" data-copy="Dashboard">Salin</button></td>
                </tr>
              </tbody>
            </table>
          </div>
        </article>

        <article class="panel-card" id="contoh-api">
          <h3>Contoh B: Mode API Endpoint (<code>/api/v1/login</code>)</h3>
          <p class="step-note">Membaca schema OpenAPI/Swagger atau response validasi <code>422</code> (FastAPI, Laravel, Express, NestJS).</p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Field</th>
                  <th>Contoh Isian</th>
                  <th style="width: 80px;">Salin</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Path / Endpoint</td>
                  <td><code>/api/v1/login</code></td>
                  <td><button type="button" class="inline-copy-btn" data-copy="/api/v1/login">Salin</button></td>
                </tr>
                <tr>
                  <td>Mode Inspeksi</td>
                  <td><code>API Endpoint (OpenAPI / Probe)</code></td>
                  <td><span class="meta-label">Pilih</span></td>
                </tr>
                <tr>
                  <td>HTTP Method</td>
                  <td><code>POST</code> (GET/POST/PUT/PATCH/DELETE)</td>
                  <td><span class="meta-label">Auto</span></td>
                </tr>
                <tr>
                  <td>Hasil Inspect</td>
                  <td>Otomatis muncul: <code>email *</code>, <code>password *</code></td>
                  <td><span class="meta-label">Auto</span></td>
                </tr>
                <tr>
                  <td>Expected Status</td>
                  <td><code>200</code></td>
                  <td><button type="button" class="inline-copy-btn" data-copy="200">Salin</button></td>
                </tr>
                <tr>
                  <td>Expected JSON Key</td>
                  <td><code>data.token</code></td>
                  <td><button type="button" class="inline-copy-btn" data-copy="data.token">Salin</button></td>
                </tr>
              </tbody>
            </table>
          </div>
        </article>
      </div>
    </section>

    <section class="section-block" id="template-json">
      <h2>Template JSON Skenario Batch (<code>tests/data/</code>)</h2>
      <p class="section-desc">
        Untuk pengujian berulang, salin template berikut ke <code>tests/data/api_scenarios.json</code> atau
        <code>tests/data/ui_scenarios.json</code>.
      </p>

      <div class="code-card">
        <div class="code-head">
          <span>tests/data/api_scenarios.json</span>
          <button type="button" class="copy-btn" data-copy='[&#10;  {&#10;    "id": "API-001",&#10;    "name": "Login dengan kredensial valid",&#10;    "module": "Auth",&#10;    "method": "POST",&#10;    "endpoint": "/api/v1/login",&#10;    "payload": { "email": "admin@example.com", "password": "secret" },&#10;    "expected_status": 200,&#10;    "expected_json_key": "data.token"&#10;  },&#10;  {&#10;    "id": "API-002",&#10;    "name": "Ambil daftar user",&#10;    "module": "Users",&#10;    "method": "GET",&#10;    "endpoint": "/api/v1/users",&#10;    "expected_status": 200,&#10;    "expected_json_key": "data"&#10;  }&#10;]'>Salin JSON</button>
        </div>
        <pre>[
  {
    "id": "API-001",
    "name": "Login dengan kredensial valid",
    "module": "Auth",
    "method": "POST",
    "endpoint": "/api/v1/login",
    "payload": { "email": "admin@example.com", "password": "secret" },
    "expected_status": 200,
    "expected_json_key": "data.token"
  },
  {
    "id": "API-002",
    "name": "Ambil daftar user",
    "module": "Users",
    "method": "GET",
    "endpoint": "/api/v1/users",
    "expected_status": 200,
    "expected_json_key": "data"
  }
]</pre>
      </div>

      <div class="code-card">
        <div class="code-head">
          <span>tests/data/ui_scenarios.json</span>
          <button type="button" class="copy-btn" data-copy='[&#10;  {&#10;    "id": "UI-001",&#10;    "name": "Halaman login tampil dengan benar",&#10;    "module": "Auth",&#10;    "path": "/login",&#10;    "expected_text": "Masuk"&#10;  },&#10;  {&#10;    "id": "UI-002",&#10;    "name": "Halaman dashboard memuat ringkasan",&#10;    "module": "Dashboard",&#10;    "path": "/dashboard",&#10;    "expected_text": "Ringkasan"&#10;  }&#10;]'>Salin JSON</button>
        </div>
        <pre>[
  {
    "id": "UI-001",
    "name": "Halaman login tampil dengan benar",
    "module": "Auth",
    "path": "/login",
    "expected_text": "Masuk"
  },
  {
    "id": "UI-002",
    "name": "Halaman dashboard memuat ringkasan",
    "module": "Dashboard",
    "path": "/dashboard",
    "expected_text": "Ringkasan"
  }
]</pre>
      </div>
    </section>

    <section class="section-block">
      <h2>Inspect Path Langsung dari Terminal</h2>
      <div class="code-card">
        <div class="code-head">
          <span>Path Inspector CLI</span>
          <button type="button" class="copy-btn" data-copy="python -m src.workers.path_inspector --base-url https://example.com --path /login&#10;python -m src.workers.path_inspector --base-url https://example.com --path /api/v1/login --mode api">Salin</button>
        </div>
        <pre>python -m src.workers.path_inspector --base-url https://example.com --path /login
python -m src.workers.path_inspector --base-url https://example.com --path /api/v1/login --mode api</pre>
      </div>
    </section>

    <nav class="page-pager" aria-label="Navigasi Halaman">
      <a href="#/manual-e2e" class="pager-link">
        <span class="pager-dir">Sebelumnya</span>
        <span class="pager-title">02. Manual E2E &amp; Error Evidence</span>
      </a>
      <a href="#/tui-hubs" class="pager-link pager-next">
        <span class="pager-dir">Selanjutnya</span>
        <span class="pager-title">04. Peta 6 Tombol Inti TUI</span>
      </a>
    </nav>
  `
};
