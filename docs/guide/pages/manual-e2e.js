window.GUIDE_PAGES = window.GUIDE_PAGES || {};

window.GUIDE_PAGES['manual-e2e'] = {
  title: 'Manual E2E & Error Evidence - QA TUI Orchestrator',
  render: () => `
    <nav class="breadcrumb" aria-label="Breadcrumb">
      <a href="#/">Beranda</a>
      <span aria-hidden="true">/</span>
      <span>02. Manual E2E &amp; Error Evidence</span>
    </nav>

    <header class="page-head">
      <h1>Manual E2E &amp; Error Evidence</h1>
      <p>Halaman ini khusus membahas cara merekam alur manual lintas halaman (E2E), menangkap error konsol dan response HTTP 4xx/5xx, serta menghasilkan screenshot bukti yang jelas.</p>
    </header>

    <section class="section-block">
      <h2>Contoh Pengisian Modal Record Manual E2E</h2>
      <p class="section-desc">
        Di TUI, buka <strong>Manual QA -&gt; Record Browser Flow</strong>. Gunakan contoh di bawah sebagai acuan dan
        klik <strong>Salin</strong> pada nilai yang ingin kamu tempel ke form.
      </p>

      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th style="width: 220px;">Field di Modal</th>
              <th>Contoh Isian Siap Pakai</th>
              <th style="width: 100px;">Aksi</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>Tipe Pengujian</strong></td>
              <td><code>E2E (Alur Lintas Halaman)</code> (ganti ke <code>Negative</code> bila sengaja menguji validasi 4xx)</td>
              <td><span class="meta-label">Pilih</span></td>
            </tr>
            <tr>
              <td><strong>Tangkap HTTP 4xx</strong></td>
              <td><code>Centang (ON)</code> agar HTTP 400/401/403/404/422 + response body ikut direkam jadi bug</td>
              <td><span class="meta-label">Toggle</span></td>
            </tr>
            <tr>
              <td><strong>Status Eksekusi</strong></td>
              <td><code>Auto (Otomatis Fail jika ada error)</code></td>
              <td><span class="meta-label">Pilih</span></td>
            </tr>
            <tr>
              <td><strong>User Story</strong></td>
              <td><code>AUTH-001 - As an Admin, I want to login and create a new user</code></td>
              <td><button type="button" class="inline-copy-btn" data-copy="AUTH-001 - As an Admin, I want to login and create a new user">Salin</button></td>
            </tr>
            <tr>
              <td><strong>Feature / Module</strong></td>
              <td><code>User Management</code></td>
              <td><button type="button" class="inline-copy-btn" data-copy="User Management">Salin</button></td>
            </tr>
            <tr>
              <td><strong>Test Title</strong></td>
              <td><code>Login admin hingga tambah user baru berhasil tampil di tabel</code></td>
              <td><button type="button" class="inline-copy-btn" data-copy="Login admin hingga tambah user baru berhasil tampil di tabel">Salin</button></td>
            </tr>
            <tr>
              <td><strong>Pre Conditions</strong></td>
              <td><code>Akun Admin aktif dan server staging dapat diakses</code></td>
              <td><button type="button" class="inline-copy-btn" data-copy="Akun Admin aktif dan server staging dapat diakses">Salin</button></td>
            </tr>
            <tr>
              <td><strong>Expected Result</strong></td>
              <td><code>1. Login berhasil masuk ke /dashboard 2. User baru tersimpan tanpa error console maupun HTTP 4xx/5xx</code></td>
              <td><button type="button" class="inline-copy-btn" data-copy="1. Login berhasil masuk ke /dashboard&#10;2. User baru tersimpan tanpa error console maupun HTTP 4xx/5xx">Salin</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="section-block" id="cara-kerja-evidence">
      <h2>Cara Kerja Tangkapan Error &amp; Evidence Screenshot</h2>
      <p class="section-desc">
        Berbeda dari screenshot halaman terakhir biasa, setiap error yang terjadi selama alur E2E langsung dibekukan
        menjadi bukti terpisah yang informatif.
      </p>

      <div class="two-col">
        <article class="panel-card">
          <h3>Apa Saja yang Ditangkap Otomatis?</h3>
          <ul class="clean-list">
            <li>
              <strong>Console Error &amp; Page Crash</strong>
              Menangkap seluruh <code>console.error</code> dan uncaught JS exception (<code>pageerror</code>).
            </li>
            <li>
              <strong>HTTP 4xx &amp; 5xx + Response Body</strong>
              Membaca isi response JSON (field <code>message</code>, <code>error</code>, <code>errors</code>, <code>detail</code>) atau teks HTML sambil menyaring noise seperti <code>favicon.ico</code> 404.
            </li>
            <li>
              <strong>Request Failed</strong>
              Menangkap koneksi terputus, timeout, atau server tidak merespons (<code>requestfailed</code>).
            </li>
          </ul>
        </article>

        <article class="panel-card">
          <h3>Isi QA Evidence Banner pada Screenshot</h3>
          <ul class="clean-list">
            <li>
              <strong>File Terpisah per Error</strong>
              Tersimpan di <code>output/evidence/TC-xxx_err_01.png</code>, <code>_err_02.png</code>, dan tidak tertimpa saat kamu pindah halaman.
            </li>
            <li>
              <strong>Konteks Lengkap di Gambar</strong>
              Menampilkan badge error (mis. <code>HTTP 422</code> / <code>HTTP 500</code>), URL halaman persis, step pemicu, timestamp, dan potongan response body.
            </li>
            <li>
              <strong>Highlight Elemen &amp; Non-Destruktif</strong>
              Elemen alert/error yang tampak di layar diberi outline merah saat jepretan diambil, lalu banner dan outline langsung dibersihkan otomatis.
            </li>
          </ul>
        </article>
      </div>
    </section>

    <section class="section-block">
      <h2>Jalankan Langsung via CLI</h2>
      <div class="code-card">
        <div class="code-head">
          <span>Record Manual E2E CLI</span>
          <button type="button" class="copy-btn" data-copy='python -m src.workers.record_worker --record https://example.com --module "User Management" --title "Login hingga tambah user" --status Auto --test-type E2E --capture-4xx'>Salin</button>
        </div>
        <pre>python -m src.workers.record_worker --record https://example.com --module "User Management" --title "Login hingga tambah user" --status Auto --test-type E2E --capture-4xx</pre>
      </div>
    </section>

    <nav class="page-pager" aria-label="Navigasi Halaman">
      <a href="#/setup" class="pager-link">
        <span class="pager-dir">Sebelumnya</span>
        <span class="pager-title">01. Setup &amp; Instalasi</span>
      </a>
      <a href="#/smart-inspect" class="pager-link pager-next">
        <span class="pager-dir">Selanjutnya</span>
        <span class="pager-title">03. Smart Path Inspector</span>
      </a>
    </nav>
  `
};
