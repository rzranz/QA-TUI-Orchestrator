# QA TUI Orchestrator

Terminal-based QA automation orchestrator dibangun dengan **Python 3.11+**, **Textual**, **Playwright**, **Pydantic v2**, **Google GenAI (`google-genai`)**, dan **OpenPyXL**.

Seluruh worker (auth, recon crawl, manual recording, AI test case synthesis, automated regression, custom API/UI runner, guarded k6 load test, dan Excel report builder) dijalankan secara non-blocking melalui subprocess dari TUI maupun sebagai perintah CLI mandiri.

---

## Arsitektur Hub-and-Spoke

Sistem menggunakan pola **file-backed hub-and-spoke** dengan `output/raw_findings.json` (skema Pydantic `ReconReport` di `src/models.py`) sebagai *single source of truth*:

```text
                         [1. Auth: recon_worker --auth]
                                       │
                                       ▼
          output/session.json + output/session_storage.json + chrome_auth_profile/
                                       │
   ┌───────────────────────────────────┼───────────────────────────────────┐
   ▼                                   ▼                                   ▼
recon_worker (--scan)          record_worker (--record)            custom_api / custom_ui
auto_runner (pytest)           ai_synthesizer (Gemini)             perf_runner (k6 GET)
   └───────────────────────────────────┼───────────────────────────────────┘
                                       ▼
                           output/raw_findings.json
                          (Single Source of Truth)
                                       │
                        ┌──────────────┴──────────────┐
                        ▼                             ▼
           reporting/report_builder.py             tui/app.py
        (output/Manual_Testing_Report.xlsx)   (KPI Strip, DataTable,
                                               Live Log, Archive/Reset)
```

Setiap modul melakukan *non-destructive merge* ke `output/raw_findings.json` agar temuan `guest` vs `authenticated`, sumber test case (`Recon`, `Manual`, `AI Draft`, `Custom API`, `Custom UI`), serta hasil metrik performa k6 tetap terjaga.

---

## Prasyarat

- **Python 3.11+**
- **Chromium untuk Playwright**: diinstal via `playwright install chromium`
- **`GEMINI_API_KEY`**: diperlukan untuk fitur **AI Synthesis** (`src/ai/ai_synthesizer.py`)
- **`k6` (Opsional)**: binary eksternal [k6](https://k6.io/) di `PATH`, hanya dibutuhkan jika menjalankan **Guarded Performance Test** (`src/workers/perf_runner.py`)

---

## Instalasi & Konfigurasi

1. **Buat dan aktifkan virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   *(Linux/macOS: `source .venv/bin/activate`)*

2. **Install dependensi Python dan browser Playwright:**
   ```powershell
   pip install -r requirements.txt
   playwright install chromium
   ```

3. **Konfigurasi environment `.env`:**
   Salin `.env.example` menjadi `.env`, lalu isi API key Gemini Anda:
   ```powershell
   Copy-Item .env.example .env
   ```
   ```env
   GEMINI_API_KEY=your_api_key_here
   # Opsional: override model default (gemini-3.5-flash-lite)
   # GEMINI_MODEL=gemini-2.5-flash
   ```

---

## Menjalankan TUI Orkestrator

```powershell
python -m src.tui.app
```

### Keybinding & Komponen TUI

| Kontrol / Area | Fungsi |
| :--- | :--- |
| `q` | Keluar dari aplikasi TUI |
| `r` | Refresh ringkasan KPI & tabel temuan dari `output/raw_findings.json` |
| **KPI Strip (Atas)** | Menampilkan metrik real-time: `PAGES`, `TEST CASES`, `BUGS`, `SESSION` (`Guest`/`Authenticated`), dan status `WORKER` |
| **Panel Kiri** | Input konfigurasi (`Target URL`, `Max Depth`, `Record Module`, `Record Title`, `Record Status`, `Perf VUs`, `Perf Duration (s)`) dan 12 tombol aksi orkestrasi |
| **Tab Findings** | `Ringkasan Temuan & Test Cases` (`DataTable`) menampilkan halaman, test case, dan bug terkini |
| **Tab Logs** | `Live Execution Log` (`RichLog`) menampilkan stdout/stderr worker secara real-time |

### Daftar 12 Tombol Aksi & Urutan Alur Kerja QA

Urutan kerja yang disarankan dari TUI:

1. **Auth (`1. Auth (Login Manual)`)** — Membuka browser headed untuk login manual dan menyimpan `session.json` + `session_storage.json` saat browser ditutup.
2. **Recon (`2. Recon (Read-Only Crawl)`)** — Melakukan crawl headless read-only hingga `Max Depth`, mendeteksi error console/network, mobile overflow, dan mengekstrak form DOM.
3. **Manual Record (`3. Record (Rekam Aksi)`)** — Merekam interaksi manual browser (click/input/select) menjadi `TestCaseItem` (`source: "Manual"`) lengkap dengan screenshot bukti.
4. **AI Synthesis (`5. AI Synthesis + Excel`)** — Mengirim ringkasan recon ke Gemini untuk menghasilkan draf test case Negative/BVA/Edge (`source: "AI Draft"`), memperjelas langkah reproduksi bug, dan membangun ulang laporan Excel.
5. **Auto & Custom Runners:**
   - **`7. Run Auto Regression (pytest)`** — Meng-generate dan menjalankan suite `pytest`+Playwright untuk test case berstatus `Pending`.
   - **`10. Run Custom API (JSON)`** — Menjalankan skenario API data-driven dari `tests/data/api_scenarios.json`.
   - **`11. Run Custom UI (JSON)`** — Menjalankan skenario UI data-driven dari `tests/data/ui_scenarios.json` (mendukung injeksi `session.json` dan `session_storage.json`).
   - **`12. Open Scenario Data (JSON)`** — Membuka folder `tests/data/` untuk mengedit file skenario JSON.
6. **Performance (`8. Run Guarded Perf (k6)`)** — Menjalankan load test GET read-only terproteksi menggunakan `k6` dengan parameter `Perf VUs` dan `Perf Duration (s)`.
7. **Export & Maintenance:**
   - **`4. Export Excel Direct`** — Membangun `output/Manual_Testing_Report.xlsx` langsung dari `raw_findings.json` tanpa memanggil Gemini.
   - **`6. Buka Laporan Excel`** — Membuka file `output/Manual_Testing_Report.xlsx`.
   - **`9. Archive & Reset Findings`** — Mengarsipkan seluruh artefak sesi saat ini ke `output/archive/<timestamp>/` dan mereset state aktif.

---

## Penggunaan CLI Mandiri

Setiap modul dapat dijalankan langsung tanpa TUI menggunakan `python -m <modul>`:

### 1. Auth & Recon (`src.workers.recon_worker`)
```powershell
# Login manual (headed browser) -> simpan session.json & session_storage.json
python -m src.workers.recon_worker --auth https://example.com

# Headless read-only crawl
python -m src.workers.recon_worker --scan https://example.com --max-depth 2 --session output/session.json --session-storage output/session_storage.json --output output/raw_findings.json
```

### 2. Manual Action Recorder (`src.workers.record_worker`)
```powershell
python -m src.workers.record_worker --record https://example.com/login --module "Auth" --title "Login dengan kredensial valid" --status Pass --actual "Berhasil masuk dashboard" --session output/session.json --session-storage output/session_storage.json --output output/raw_findings.json
```
- `--status`: `Pass` | `Fail` | `Blocked` (default: `Pass`)

### 3. AI Test Case Synthesizer (`src.ai.ai_synthesizer`)
```powershell
python -m src.ai.ai_synthesizer --input output/raw_findings.json --output output/Manual_Testing_Report.xlsx --model gemini-3.5-flash-lite
```

### 4. Automated Regression Runner (`src.workers.auto_runner`)
```powershell
python -m src.workers.auto_runner --input output/raw_findings.json --output-excel output/Manual_Testing_Report.xlsx --test-file tests/test_auto_regression.py --session output/session.json --session-storage output/session_storage.json
```

### 5. Custom API Runner (`src.workers.custom_api_runner`)
```powershell
python -m src.workers.custom_api_runner --scenarios tests/data/api_scenarios.json --input output/raw_findings.json --output-excel output/Manual_Testing_Report.xlsx --session output/session.json
```

### 6. Custom UI Runner (`src.workers.custom_ui_runner`)
```powershell
python -m src.workers.custom_ui_runner --scenarios tests/data/ui_scenarios.json --input output/raw_findings.json --output-excel output/Manual_Testing_Report.xlsx --session output/session.json --session-storage output/session_storage.json --evidence-dir output/evidence
```

### 7. Guarded Performance Runner (`src.workers.perf_runner`)
```powershell
python -m src.workers.perf_runner --input output/raw_findings.json --output-excel output/Manual_Testing_Report.xlsx --vus 10 --duration 10 --script-path output/k6_guarded_perf.js --summary-path output/k6_summary.json
```

### 8. Excel Report Builder (`src.reporting.report_builder`)
```powershell
# Bangun laporan Excel dari raw_findings.json
python -m src.reporting.report_builder --input output/raw_findings.json --output output/Manual_Testing_Report.xlsx

# Mode mock data untuk uji tampilan laporan
python -m src.reporting.report_builder --mock --output output/Manual_Testing_Report.xlsx
```

---

## Struktur Output

Seluruh artefak runtime disimpan di dalam folder `output/` (diabaikan oleh Git):

| Path | Deskripsi |
| :--- | :--- |
| `output/raw_findings.json` | Hub state utama (`ReconReport`) berisi daftar halaman, test case, bug, dan metrik performa |
| `output/Manual_Testing_Report.xlsx` | Laporan QA Excel 4-sheet (*Summary*, *Test Cases*, *Bug Reports*, *Performance*) lengkap dengan grafik dan hyperlink bukti |
| `output/evidence/` | Screenshot bukti otomatis dari recon, rekaman manual, auto regression, dan kegagalan custom UI |
| `output/session.json` & `output/session_storage.json` | Snapshot cookies, `localStorage`, dan `sessionStorage` hasil sesi autentikasi manual |
| `output/chrome_auth_profile/` | Profil persisten Chromium untuk proses login manual |
| `output/k6_guarded_perf.js` & `output/k6_summary.json` | Script k6 yang di-generate otomatis dan ringkasan metrik load test |
| `output/archive/<timestamp>/` | Arsip snapshot artefak sesi sebelumnya hasil aksi **Archive & Reset Findings** |
