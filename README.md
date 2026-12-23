# Translator in-game dengan Groq

Overlay penerjemah game: menangkap area layar, membaca teksnya dengan OCR lokal
(offline, tanpa biaya), menerjemahkannya lewat API Groq, lalu menggambar hasilnya kembali
di atas game. Mode kedua (bagian 12) menerjemahkan **suara** orang lain di voice chat FiveM:
audio speaker ditangkap loopback, ditranskrip Whisper lokal, lalu diterjemahkan dan
ditampilkan sebagai caption gaya chat. Tidak menyentuh proses game, tidak meng-inject DLL, tidak membaca memori —
sehingga tetap jalan di game yang memakai anti-cheat kernel (EAC, BattlEye, Vanguard).

```
python main.py                 # jalankan overlay (OCR -> Groq -> overlay)
python main.py --pick          # pilih area teks game, tersimpan ke config.json
python main.py --probe         # debug: screenshot + hasil OCR + box
python main.py --models        # cek API key + daftar model Groq
python main.py --file in.txt --out out.txt --target Indonesian
python main.py --mock          # uji seluruh pipeline tanpa API key
python main.py --voice         # caption suara: loopback -> Whisper lokal -> Groq -> overlay
python main.py --voice --pick  # pilih area caption suara sebelum mulai (Ctrl+Alt+R saat jalan)
python main.py --audio-devices # daftar perangkat loopback (speaker)
python main.py --stt in.wav    # transkrip satu file WAV dengan Whisper lokal
python main.py --gui           # buka panel kontrol GUI (Dasbor, Pengaturan, Log, Bantuan)
python main.py --pick-caption  # tandai posisi caption suara saja (lebar min. 160 px)
python selftest.py             # 21 pemeriksaan end-to-end
build_exe.bat                  # bungkus jadi dist\GroqTranslator\GroqTranslator.exe
run_gui.bat                    # buka panel kontrol GUI (exe atau pythonw)
run_fivem.bat                  # jalankan dengan preset FiveM (config.fivem.json)
run_fivem_voice.bat            # caption suara dengan preset FiveM
run_fivem_voice.bat --pick     # caption suara + tandai area caption dulu
```

Sudah bisa dipakai tanpa Python: `dist\GroqTranslator\GroqTranslator.exe`
(paket zip: `dist\GroqTranslator-1.0.0-win64.zip`, ~200 MB) — lihat bagian 10.
Transkrip suara memakai model Whisper yang diunduh sekali saat pertama dipakai (bagian 12).

---

## 1. Tiga cara membuat translator in-game

| Pendekatan | Akurasi teks | Butuh inject | Aman anti-cheat | Cocok untuk |
|---|---|---|---|---|
| **A. OCR overlay** (dibangun di sini) | ~95–99% (tidak baca teks yang terpotong/blur) | tidak | ya | semua game, termasuk EAC/BattlEye |
| **B. Hook `set_text`** (BepInEx, `unity-hook/`) | 100% (string asli dari engine) | ya | tidak — plugin terdeteksi | Unity IL2CPP tanpa anti-cheat |
| **C. Batch asset** (`--file`) | 100% untuk teks statis | tidak | ya | menerjemahkan string table/asset permanen |

A adalah default karena paling universal dan paling aman. B dipakai kalau game-nya Unity
dan tidak ada anti-cheat — hasilnya instan dan tanpa salah baca. C dipakai kalau ingin
lokalisasi permanen ke dalam file game (menu, item, dialog) alih-alih overlay.

---

## 2. Arsitektur (mode A)

```
  region game (mss / GDI BitBlt)
        │  ~2.5 fps, dilewati kalau frame identik
        ▼
  RapidOCR (ONNX, PP-OCRv6 det + rec)         ← offline, 0 token
        │  deteksi kotak → merge fragmen satu baris → filter noise
        ▼
  LineState (dict per baris)                  ← fuzzy match (rasio ≥ 0.9) untuk jitter OCR
        │  baris harus stabil 2 frame (stability_hits) sebelum dikirim
        ▼
  cache SQLite  ─── hit ──► langsung tampil (0 request)
        │  miss
        ▼
  Groq  POST /openai/v1/chat/completions      ← batch 8 baris, JSON mode
        │  {"translations":[{"i":0,"t":"..."}]}
        ▼
  overlay Win32 layered (UpdateLayeredWindow) ← click-through, always-on-top, alpha per pixel
```

Kenapa begini:

- **OCR lokal, bukan vision model.** Mengirim screenshot ke model vision memakan token jauh
  lebih besar dan kena limit request; OCR lokal gratis dan ~200–400 ms per frame.
- **Batching.** Satu request untuk 8 baris = pemakaian RPM 8x lebih hemat. Ini wajib di
  free tier Groq.
- **Cache.** Menu, HUD, tooltip, nama item berulang terus. Setelah beberapa menit bermain,
  mayoritas baris sudah ada di cache dan tidak lagi memakai kuota.
- **Stabilitas.** Teks animasi/typing effect tidak dikirim ke API setiap frame; hanya yang
  bertahan ≥ 2 frame.
- **Overlay layered.** `WS_EX_TRANSPARENT | WS_EX_NOACTIVATE` → klik dan keyboard tetap
  masuk ke game, overlay cuma menggambar.

---

## 3. Setup

### 3.1 Dependency

```powershell
python -m pip install -r requirements.txt
```

Isi: `mss` (capture), `numpy`, `pillow` (render teks overlay), `rapidocr` + `onnxruntime`
(OCR), `opencv-python-headless`, `requests`.

### 3.2 API key Groq

1. Buka `https://console.groq.com/keys`, buat key (`gsk_...`).
2. Simpan sebagai environment variable (disarankan, tidak ikut tersimpan di file):

```powershell
setx GROQ_API_KEY "gsk_xxxxxxxxxxxxxxxx"
```

…atau isi `api.api_key` di `config.json`. Environment variable menang atas file.

3. Verifikasi:

```powershell
python main.py --models
```

Kalau key salah → `[models] Groq rejected the API key (401)`.

### 3.3 Pilih area teks

```powershell
python main.py --pick
```

Drag kotak di sekitar area dialog/subtitle/quest. Koordinat disimpan ke `config.json`
(`capture.region`) dalam piksel fisik. Kalau dilewati, `main.py` akan memintanya saat start.

Kalau digabung dengan `--voice` (`python main.py --voice --pick`), yang ditandai adalah
**area caption suara** dan tersimpan ke `voice.caption_box` — lihat bagian 12.

Tips: **kecil lebih baik**. Kotak 800×200 jauh lebih cepat dan akurat daripada satu layar
penuh (1080p penuh ~1.5–2 s/frame, kotak subtitle ~200 ms/frame).

### 3.4 Jalankan

```powershell
python main.py
```

Atau `run.bat`. Game harus **borderless windowed** (bukan exclusive fullscreen) supaya
capture dan overlay bekerja.

Hotkey global (bekerja walau game fokus):

| Hotkey | Fungsi |
|---|---|
| `Ctrl+Alt+T` | pause / resume terjemahan |
| `Ctrl+Alt+R` | pilih ulang area teks (di mode `--voice`: tandai area caption) |
| `Ctrl+Alt+O` | sembunyikan / tampilkan overlay |
| `Ctrl+Alt+Q` | keluar |

Semua hotkey bisa diganti di `config.json` → `hotkeys.*` (`toggle`, `region`, `overlay`, `quit`).

---

## 4. Integrasi Groq — detail yang menentukan

### 4.1 Endpoint

Groq kompatibel dengan OpenAI, jadi tidak butuh SDK khusus:

```
POST https://api.groq.com/openai/v1/chat/completions
Authorization: Bearer $GROQ_API_KEY
Content-Type: application/json

{
  "model": "openai/gpt-oss-20b",
  "messages": [
    {"role": "system", "content": "<prompt lokalisasi>"},
    {"role": "user",   "content": "{\"lines\": [\"Defeat the enemy commander\"]}"}
  ],
  "temperature": 0.1,
  "max_tokens": 1216,
  "response_format": {"type": "json_object"},
  "reasoning_effort": "low"
}
```

### 4.2 Model (per Desember 2026)

| Model ID | Karakter | Catatan |
|---|---|---|
| `openai/gpt-oss-20b` | default di config | ~1000 tok/s, paling murah, cukup untuk UI game |
| `openai/gpt-oss-120b` | kualitas lebih baik | ~500 tok/s, 2x harga |
| `qwen/qwen3.8-27b` | alternatif | 131k konteks |
| `llama-3.3-70b-versatile` | enterprise | minta akses dulu |

`python main.py --models` menampilkan daftar yang aktif untuk key kamu.

### 4.3 Batas free tier (yang paling sering bikin frustrasi)

Untuk `openai/gpt-oss-20b`: **10 RPM, 100 RPD, 8K TPM, 200K TPD**.

Artinya:
- batch 8 baris + `translate.rpm: 8` ≈ 8 request/menit → masih di bawah 10 RPM.
- 100 request/hari habis dalam ~12 menit kalau tidak pakai cache → **cache wajib**.
- `max_tokens` dijaga kecil; tiap request tipikal ~400–900 token.

Naik ke Developer plan → limit jauh lebih tinggi; set `translate.rpm` ke `600` atau lebih
dan `translate.batch_size` sesuai selera.

### 4.4 Prompt (ada di `translator/groq_client.py`)

Kuncinya:

- Output **JSON saja** dengan indeks, jadi hasil dipetakan balik ke baris yang benar.
- Aturan preservasi: angka, placeholder (`{0}`, `%s`), markup (`<color=...>`), key hint (`[E]`),
  nama item/NPC, emoji — tidak diterjemahkan.
- Gaya: UI tetap imperatif & pendek; dialog tetap natural.
- Glossary opsional (`language.glossary`) → paksa istilah konsisten:

```json
"glossary": { "Gold": "Emas", "Guild": "Guild", "Stamina": "Stamina" }
```

Parser toleran: JSON polos, JSON di dalam code fence, array, atau objek `{i,t}`.

### 4.5 Penanganan error

| Kondisi | Perilaku |
|---|---|
| `429` | pakai header `retry-after`, baris dikembalikan ke antrean, tidak crash |
| `401/403` | dicatat sebagai `ERR`, request ditunda 120 s (cek key/model permission) |
| `5xx` / timeout | retry dengan backoff (4 percobaan), lalu tandai gagal sementara |
| balasan bukan JSON | baris tertentu ditandai `None` dan dicoba ulang nanti; tidak merusak antrean |

---

## 5. Mode batch file (lokalisasi asset)

```powershell
python main.py --file samples\strings.txt --out out\strings.id.txt --target Indonesian
```

- Baris kosong dipertahankan, urutan & jumlah baris tidak berubah.
- Duplikat di-dedupe (5 baris, 4 unik → 1 request).
- Hasil masuk cache, jadi run kedua 0 request.
- Baris yang gagal tetap memakai teks asli (tidak ada baris hilang).

Cocok untuk string table hasil dump asset, CSV, atau file dialog subtitle.

---

## 6. Mode hook Unity IL2CPP (opsional, paling akurat)

Kalau game-nya Unity dan tanpa anti-cheat, hook `set_text` memberi hasil sempurna: string
asli dari engine, tanpa OCR, tanpa delay layout.

```
game (TMP_Text.set_text)  →  Harmony prefix  →  cache lokal
                                     │ miss
                                     ▼
                        POST http://127.0.0.1:8765/translate
                                     ▼
                        translate_bridge.py (Groq + cache SQLite)
```

Jalankan bridge:

```powershell
python translate_bridge.py --port 8765 --target Indonesian
# uji tanpa key:
python translate_bridge.py --port 8765 --mock
```

`translate_bridge.py` memegang API key, batching, pacing, dan cache; plugin hanya bicara
HTTP ke localhost sehingga thread render game tidak pernah menunggu request jaringan.

Plugin: `unity-hook/TranslationHook.cs` (BepInEx 6 / IL2CPP). Cara pakai:

1. `dotnet new bepinex6-il2cpp -o GroqTranslate` (template BepInEx 6).
2. Ganti `Plugin.cs` dengan `unity-hook/TranslationHook.cs`, tambahkan reference ke
   `TMPro`/`UnityEngine.UI` dari interop assembly game.
3. Build, salin ke `BepInEx/plugins/`, jalankan game bersama `translate_bridge.py`.
4. Config plugin muncul di `BepInEx/config/com.operator.groqtranslate.cfg`
   (Enabled, Endpoint, TargetLanguage, MaxInFlight, MinCharacters).

Mekanisme dua tahap: pertama kali sebuah string muncul → dikirim ke bridge dan teks asli
tetap ditampilkan; begitu terjemahan tersedia, `set_text` berikutnya untuk string yang sama
langsung memakai versi terjemahan. Game umumnya me-refresh teks tiap frame/perubahan state,
jadi terjemahan muncul dalam 1–2 frame setelah respons Groq.

**Peringatan:** file ini tidak dikompilasi di repo ini (tidak ada reference assembly
BepInEx/Il2CppInterop di mesin ini) — bridge Python-nya sudah diuji. Plugin yang di-inject
terlihat oleh anti-cheat kernel. Untuk ROB RUN (EAC/EOS) pakai mode overlay (`main.py`).

---

## 7. Konfigurasi penting (`config.json`)

| Key | Default | Efek |
|---|---|---|
| `api.model` | `openai/gpt-oss-20b` | model Groq |
| `api.reasoning_effort` | `low` | latensi vs kualitas (gpt-oss) |
| `language.target` | `Indonesian` | bahasa tujuan (`--target` menimpa) |
| `language.glossary` | `{}` | istilah yang dipaksa konsisten |
| `capture.region` | `null` | kotak OCR; `null` = monitor penuh |
| `capture.fps` | `2.5` | laju OCR (CPU vs responsivitas) |
| `ocr.det_limit_side_len` | `1280` | resolusi detektor; turunkan → lebih cepat |
| `ocr.merge_gap` | `14` | jarak px untuk menggabung fragmen satu baris |
| `ocr.min_score` | `0.45` | buang hasil OCR tidak yakin |
| `translate.batch_size` | `8` | baris per request Groq |
| `translate.stability_hits` | `2` | jumlah frame sebelum baris diterjemahkan |
| `translate.ttl` | `45` | detik terjemahan bertahan setelah baris hilang |
| `translate.rpm` | `8` | pacing request/menit (sesuaikan tier) |
| `overlay.mode` | `below` | `below` (kotak di bawah teks asli) atau `replace` |
| `overlay.font_size` | `19` | ukuran font overlay |
| `overlay.max_width` | `760` | lebar maksimum kotak terjemahan |

---

## 8. Troubleshooting

**Frame hitam / OCR kosong.** Game berjalan exclusive fullscreen. Ganti ke borderless
windowed di setting game. Cek dengan `python main.py --probe --save shot.png`.

**Overlay tidak terlihat di atas game.** Pastikan game borderless. Beberapa game dengan
overlay sendiri (Steam/Discord) butuh overlay kita dijalankan setelah game fokus.

**Teks melompat / kotak ganda.** Naikkan `translate.stability_hits` ke 3, kecilkan
`ocr.merge_gap`, atau pakai `overlay.mode: "replace"`.

**`429` terus.** Turunkan `translate.rpm` ke 5–6, naikkan `batch_size` ke 10–12, pastikan
cache aktif (`cache/translations.db` bertambah).

**OCR lambat (>1 s).** Kecilkan `capture.region`, turunkan `capture.fps`, turunkan
`ocr.det_limit_side_len` (1280 → 960). Detector PP-OCR default justru memperbesar gambar
sampai sisi pendek 736 px; project ini memaksa `limit_type=max` sehingga strip subtitle
960×320 hanya ~200 ms, bukan ~630 ms.

**Console error encoding.** Sudah ditangani: stdout dipaksa UTF-8 (`errors="replace"`).

---

## 9. Verifikasi yang sudah dijalankan

`python selftest.py` — hasil aktual di mesin ini:

```
[PASS] config deep-merge keeps defaults
[PASS] hotkey combo parsing
[PASS] OCR reads synthetic game frame            | 400 ms, 3 baris benar
[PASS] OCR boxes are ordered top-to-bottom
[PASS] response parser (plain + fenced)
[PASS] Groq request contract (auth/model/JSON mode/glossary)
[PASS] HTTP 429 honours retry-after
[PASS] translation cache (normalize + persist)
[PASS] live pipeline (capture->OCR->batch Groq->state) | 3 baris, 1 request
[PASS] FiveM preset (ttl 4s, replace overlay, 3 fps)  |  ttl=4.0 mode=replace fps=3.0
[PASS] FiveM chat frame read at 14 px                  |  480 ms, 4/4 baris
[PASS] FiveM chat translated in one batch              |  lines=4 requests=1
[PASS] voice VAD splits two utterances                 |  2 segments, [1.56, 0.96]
[PASS] voice VAD ignores silence                       |  0 segments
[PASS] voice VAD caps long audio                       |  3 segments, 4.98s
[PASS] voice caption area from picked region           |  box=(100, 200, 800, 200) clamped=(1220, 1020, 1920, 1020) tiny=None
[PASS] voice pipeline (WAV -> VAD -> STT -> Groq -> captions) |  captions=2 calls=2 requests=1 voice_prompt=True
[PASS] voice STT (faster-whisper base, 6.8s sample)    |  WER=0.000 858 ms lang=en
[PASS] overlay window render (screen pixels changed)   |  diff=23.73 renders=1
[PASS] overlay stacks voice captions                   |  2 tile(s) in 72 rows
== 20/20 checks passed ==
```

Tambahan yang diuji manual:

- `python main.py --mock --seconds 16` → overlay benar-benar menggambar kotak terjemahan
  di desktop (screenshot diverifikasi), statistik request/pacing/cache jalan.
- `translate_bridge.py --mock` → `/health` OK, `/translate` mengembalikan 3 baris (duplikat
  di-dedupe jadi 1), panggilan kedua dilayani cache, body kosong → `400`.
- `main.py --file ... --mock` → 5 baris / 4 unik / 1 request; run kedua 0 request.
- `main.py --probe` → membaca teks layar nyata (termasuk CJK) dengan box & skor.
- `python selftest.py` pada build final → 20/20, termasuk preset FiveM, frame chat 14 px
  (4 baris, 1 request, TTL 4 s, mode overlay `replace`), VAD, area caption dari hasil drag, pipeline voice, dan STT nyata.
- `GroqTranslator.exe --config config.fivem.json --mock --seconds 8` → jalan dari folder exe;
  `--file samples\strings.txt` dengan preset yang sama → 4 baris, 1 request.
- `python main.py --voice --voice-wav samples\voice_sample.wav --mock --seconds 18` →
  2 ucapan (3.3 s dan 2.4 s), Whisper `base` 614/572 ms, 2 caption diterjemahkan 2 request,
  `dropped 0`; tanpa API key caption tetap tampil berisi transkrip Inggris.
- `python main.py --voice --mock` sementara `samples\voice_sample.wav` diputar ke speaker →
  loopback `Headphones (Realtek(R) Audio)` menangkap 2 ucapan yang sama, caption terjemahan
  tergambar di layar (perubahan piksel di area caption terverifikasi).
- Exe frozen: `--audio-devices`, `--stt samples\voice_sample.wav` (WER 0, ~0.7–0.85 s),
  `--voice --voice-wav … --mock`, dan `--voice --mock` loopback semuanya exit 0.
- Penanda area caption (`Ctrl+Alt+R` saat `--voice --mock` jalan): picker muncul (layar meredup),
  drag (350,620)→(1100,720) tercatat picker `press=(333,614) release=(1100,720)`, tersimpan
  `voice.caption_box={'left': 333, 'top': 614, 'width': 767}` = persis hasil picker, log
  `[voice] caption area x=333 y=614 width=767`.
- `--voice --voice-wav samples\voice_sample.wav --mock --pick --seconds 22`: picker muncul di awal,
  drag (420,300)→(1220,420) → `{'left': 418, 'top': 301, 'width': 802}`, log
  `[voice] captions x=418 y=301 width=802`, 2 caption diterjemahkan, `captions 2/2`.
- OCR `Ctrl+Alt+R` (mode `--mock`): picker muncul, drag (500,420)→(900,620) →
  `capture.region={'left': 500, 'top': 420, 'width': 400, 'height': 200}` persis, log `[region] {...}`.
- Unduhan model pertama kali: `--stt-model tiny` dengan `HF_HOME` kosong mengunduh model
  dari Hugging Face dan bertranskrip benar (jaringan + cache HF berfungsi di exe frozen).

Belum diverifikasi di sini: `unity-hook/TranslationHook.cs` (butuh reference assembly
BepInEx 6 + interop game), panggilan Groq asli (tidak ada API key di mesin ini), dan
penangkapan suara voice chat FiveM asli (tidak bisa join server dari sini; loopback + STT
diuji dengan audio yang diputar ke speaker mesin ini).

### 9.1 Verifikasi build `.exe` (frozen)

Build PyInstaller diuji langsung dari `dist\GroqTranslator\`:

- `GroqTranslator.exe --mock --seconds 12` → model ONNX dimuat dari `_internal\rapidocr\models`,
  capture + OCR + batch Groq + overlay jalan; `[run] stopped` tercetak normal.
- `GroqTranslator.exe --file samples\strings.txt --out out.id.txt --mock` → 5 baris, 4 unik,
  1 request, output sama persis dengan versi Python.
- `GroqTranslator.exe --file nope.txt ...` → `[file] input not found: nope.txt`, exit 2
  (tidak crash).
- `GroqTranslator.exe --models` tanpa key → pesan jelas, exit 2.
- `GroqTranslator.exe --pick` → jendela pemilih region Tkinter muncul di layar (screenshot
  diverifikasi; Tcl/Tk ikut ter-bundle).
- `GroqTranslator.exe --voice --pick` (build 22 Des) → picker muncul sebelum mode voice mulai,
  drag (420,300)→(1220,420) tersimpan `{'left': 420, 'top': 300, 'width': 800}`, log
  `[voice] caption area saved x=420 y=300 width=800`, lalu 2 caption diterjemahkan
  (`captions 2/2`), tanpa Traceback.
- `GroqTranslator.exe --config config.fivem.json --models` dengan `GROQ_API_KEY` dikosongkan →
  11 model terdaftar, artinya key dari `config.fivem.json` di sebelah exe yang dipakai.
- `config.json` dan `cache\` dibuat otomatis **di sebelah exe** pada run pertama.
- Zip `dist\GroqTranslator-1.0.0-win64.zip` (1143 file, 199.94 MB): ketiga `config*.json`
  di dalam arsip ber-`api.api_key` kosong (termasuk `_internal\config.json` yang di-sanitize
  saat build), audit tidak menemukan key asli di entri mana pun. Exe hasil ekstrak zip jalan
  (`--voice --voice-wav … --mock` → `captions 2/2`).

### 9.2 Verifikasi build GUI (23 Des)

Build ulang `GroqTranslator.spec` (1143 file, 463,3 MB di `dist\GroqTranslator`, exe 13,7 MB,
`_internal\assets\app.ico` ikut terbundle, `run_gui.bat` disalin ke dist). Zip
`dist\GroqTranslator-1.0.0-win64.zip`: 1145 file, 485,8 MB mentah → 200,07 MB, tiga
`config*.json` keyless, `AUDIT: PASS (no key in zip)`. Ekstrak zip ke folder bersih:

- `GroqTranslator.exe --gui --config config.json` → jendela `Groq Translator — Panel Kontrol`
  muncul 1,8 dtk, exit 0 saat ditutup (WM_CLOSE).
- `GroqTranslator.exe` tanpa argumen (double-click) → jendela GUI yang sama muncul 0,5 dtk,
  `config.json` keyless dibuat otomatis di sebelah exe, exit 0.
- `GroqTranslator.exe --voice --mock --stop-on-eof --voice-wav samples\voice_sample.wav` →
  `captions 2/2`, `stop` lewat stdin → `[voice] stopped`, exit 0.
- `GroqTranslator.exe --models` (config keyless, `GROQ_API_KEY` env terisi) → 11 model, exit 0.
- Versi source: `python main.py --gui` → jendela muncul < 1 dtk, exit 0. Uji fungsional
  in-process 70/70 PASS (rincian di bagian 13).

---

## 10. Build `.exe` (PyInstaller)

```powershell
build_exe.bat
```

atau manual:

```powershell
python -m pip install pyinstaller
python tools\make_icon.py                       # generate assets\app.ico
python -m PyInstaller --noconfirm --clean GroqTranslator.spec
```

Output:

```
dist\GroqTranslator\GroqTranslator.exe     13,7 MB  (icon + version resource 1.0.0.0)
dist\GroqTranslator\_internal\             463 MB   Python 3.12, onnxruntime, OpenCV,
                                                    Pillow, Tcl/Tk, model PP-OCRv6,
                                                    ctranslate2 + PyAV + tokenizers
                                                    (Whisper STT), soundcard
dist\GroqTranslator\config.json            default config (diedit bebas)
dist\GroqTranslator\config.fivem.json      preset FiveM
dist\GroqTranslator\samples\strings.txt    input contoh --file
dist\GroqTranslator\samples\voice_sample.wav  contoh audio untuk --stt / --voice-wav
dist\GroqTranslator\run_fivem.bat, run_fivem_voice.bat, run_gui.bat
dist\GroqTranslator\_internal\assets\app.ico   icon jendela GUI + overlay
dist\GroqTranslator-1.0.0-win64.zip        paket siap salin (~200 MB)
```

`GroqTranslator.exe` tanpa argumen (double-click / shortcut) langsung membuka panel kontrol GUI.
`run_gui.bat` di folder yang sama juga membuka GUI; console window disembunyikan bila proses
itu satu-satunya pemakai console tersebut.

Model Whisper **tidak** ikut di dalam zip. Saat mode voice pertama kali dijalankan, model
`base` (~145 MB) diunduh otomatis dari Hugging Face ke cache pengguna
(`%USERPROFILE%\.cache\huggingface\hub`) dan dipakai offline setelahnya. Mesin tanpa
internet: salin folder cache HF dari mesin lain, atau isi `voice.stt_model` dengan path
model CTranslate2 lokal.

Keputusan build:

- **Onedir, bukan onefile.** Onefile mengekstrak ~463 MB ke `%TEMP%` setiap kali jalan
  (start 5–10 s + disk churn). Onedir start ~1–3 s dan model tetap di disk.
- **Exclude `torch`, `numba`, `llvmlite`, `scipy`, `sklearn`, `matplotlib`, `pandas`.**
  rapidocr punya backend PyTorch/numba opsional yang ter-resolve PyInstaller; build pertama
  823 MB tanpa exclude, 288 MB sesudahnya — aplikasinya hanya memakai backend onnxruntime.
- **`rapidocr` di-redirect saat frozen.** `translator/ocr_engine.py` mendeteksi `sys.frozen`
  lalu memberi `config_path` + `Global.model_root_dir` ke `_MEIPASS/rapidocr`, jadi model
  dimuat dari bundle, bukan dari site-packages (yang tidak ada di mesin target).
- **`config.json` dicari di folder exe dulu**, fallback ke salinan bundled; `cache/` juga
  di folder exe. Jadi folder `dist\GroqTranslator` bisa dipindah ke mana saja.

Catatan distribusi:

- Exe **tidak ditandatangani** (tidak ada code-signing cert). Windows SmartScreen akan
  menampilkan "Windows protected your PC" → *More info* → *Run anyway*. Untuk hilang
  permanen perlu sertifikat Authenticode (OV/EV).
- Beberapa antivirus bisa memberi false positive pada exe PyInstaller (satu-file terutama;
  onedir lebih jarang). Kalau terjadi, tambahkan folder ke exclusion atau build ulang
  dengan `--upx-dir` dimatikan (sudah `upx=False`).
- Target mesin: Windows 10/11 x64, tanpa perlu Python terpasang. `GROQ_API_KEY` tetap
  dibaca dari environment atau `config.json` di folder exe.
- Pertama dijalankan, Windows Firewall akan bertanya karena `--mock` / bridge membuka
  socket localhost; untuk pemakaian normal (`main.py` overlay) tidak ada listener yang
  dibuat — hanya koneksi keluar ke `api.groq.com`.

Kalau ingin installer: Inno Setup / NSIS membungkus folder `dist\GroqTranslator` (tanpa
perlu mengubah spec).

---

## 11. FiveM (GTA V / cfx.re)

Bisa, dan ini salah satu target yang paling cocok: chat FiveM berbahasa Inggris, teksnya
tajam, dan posisinya tetap di **kiri-atas** (CSS default FiveM: `.chat-window { top: 1.5%;
left: 0.8% }`). Karena chat di kiri-atas, caption suara (bagian 12) ditaruh di bawah-tengah
supaya tidak menutupi chat.

```powershell
run_fivem.bat                    # = main.py --config config.fivem.json (atau exe-nya)
run_fivem_voice.bat              # caption suara (loopback -> Whisper -> Groq -> overlay)
python main.py --config config.fivem.json --pick   # sekali saja: pilih kotak chat
```

**Setting GTA V yang wajib:**

| Setting | Nilai | Alasan |
|---|---|---|
| Display mode | **Borderless Windowed** | Fullscreen exclusive → capture hitam, overlay tidak terlihat |
| Pause Game On Focus Loss | **Off** | saat `--pick` mengambil fokus, game tidak pause/alt-tab |
| VSync | bebas | tidak memengaruhi capture |

**Kenapa bisa:** chat, notifikasi, `/me` `/do`, dan HUD server (qb/ESX) dirender lewat CEF
(NUI) — tapi di layar hasilnya piksel biasa. `mss`/BitBlt mengambil desktop yang sudah
dikomposisi DWM, jadi NUI ikut terbaca; overlay kita window layered terpisah di atas game,
sama seperti overlay Discord/OBS.

**Preset `config.fivem.json`** — angkanya bukan tebakan, tiap nilai punya alasan:

| Key | Nilai | Alasan |
|---|---|---|
| `capture.region` | `null` → pilih sekali | chat ada di kiri-atas; crop sempit = OCR ~200 ms |
| `capture.fps` | `3.0` | chat bisa masuk beberapa baris per detik |
| `ocr.min_score` | `0.6` | chat memudar (fade) sebelum hilang; teks pudar dibuang |
| `ocr.merge_gap` | `10` | jarak antar fragmen chat lebih rapat dari subtitle |
| `ocr.min_length` | `3` | buang nama 2 huruf / potongan noise |
| `translate.ttl` | `4.0` | chat hilang setelah ~8 s; tanpa ini overlay menggantung di ruang kosong |
| `overlay.mode` | `replace` | chat bergeser ke atas tiap pesan baru; terjemahan menimpa baris aslinya |
| `overlay.font_size` | `16` | muat di baris chat, tidak menutupi baris sebelah |
| `overlay.max_width` | `620` | lebar kotak chat kiri |
| `language.glossary` | PD/EMS/SSRP/OOC/LEO, `/me`, `/do` | istilah RP jangan diterjemahkan |

**Hasil uji OCR pada teks bergaya chat FiveM** (Segoe UI 12–16 px, panel hitam transparan,
latar gelap/terang, tanpa upscale):

| Font | Baris terbaca | Exact match | Waktu |
|---|---|---|---|
| 12 px | 5/5 | 5/5 | ~250 ms |
| 14 px | 5/5 | 5/5 | ~250 ms |
| 16 px | 5/5 | 5/5 | ~230–420 ms |

Upscale 2× tidak menambah akurasi (hanya +50–100 ms), jadi tidak dipakai.

**Batasan yang perlu tahu:**

- Yang bisa diterjemahkan hanya teks yang **terlihat**. Menu inventory fullscreen, chat
  yang sudah di-scroll ke atas, atau panel yang tertutup tidak terbaca.
- Dua baris **identik** di posisi berbeda berbagi satu kotak (state di-key per teks).
  Untuk chat jarang terjadi; kalau mengganggu, kecilkan region.
- Font dekoratif / < 10 px bisa salah baca. Naikkan `ocr.min_score` untuk membuang yang ragu.
- Chat yang di-render server dengan `SetTextChatEnabled` custom font tetap terbaca selama
  kontrasnya cukup.

**Anti-cheat FiveM:** mode ini tidak inject DLL, tidak membaca memori, tidak mengirim input
— hanya membaca piksel layar dan menggambar window terpisah. Itu pola yang sama dengan
overlay Discord/OBS yang sudah lazim. Tapi jujur: FiveM punya AC client-side (cfx) plus AC
server-side (FiveGuard dan sejenisnya) yang bisa memindai proses/window di sisi klien, dan
aturan tiap server berbeda. Risikonya jauh lebih rendah daripada inject/hook, tapi bukan nol.
Kalau server melarang tool pihak ketiga, jangan dipakai di server itu.
Install kamu (`C:\FIVEM`) sudah memuat ReShade sebagai addon — ReShade sendiri adalah
overlay yang meng-hook DirectX, jadi overlay OCR eksternal secara teknis lebih ringan.

---

## 12. Mode caption suara (voice) untuk FiveM

Orang lain ngomong lewat voice chat FiveM → suaranya ikut keluar ke speaker Windows →
ditangkap WASAPI loopback → dipotong per ucapan oleh VAD → ditranskrip Whisper lokal →
diterjemahkan Groq → muncul sebagai caption gaya subtitle di bawah-tengah layar. Tidak ada
DLL yang di-inject, tidak ada memori game yang dibaca, tidak ada input yang dikirim, dan
tidak ada teks yang diketik ke chat FiveM — persis batas eksternal yang sama dengan mode OCR.

```powershell
run_fivem_voice.bat                                   # loopback speaker default, preset FiveM
python main.py --voice --config config.fivem.json     # sama, versi source
python main.py --voice --mock --voice-wav samples\voice_sample.wav --seconds 14   # uji tanpa key
python main.py --voice --pick                          # tandai area caption dulu, lalu jalan
python main.py --audio-devices                        # daftar perangkat loopback
python main.py --stt samples\voice_sample.wav         # tes transkrip satu file WAV
python main.py --voice --voice-device "Headphones"     # pilih perangkat loopback lain
python main.py --voice --stt-model tiny                # model STT lebih kecil/cepat
```

Alurnya:

| Tahap | Komponen | Detail |
|---|---|---|
| Audio | `soundcard` WASAPI loopback (`translator/voice.py`) | 16 kHz mono, chunk 100 ms, auto-retry kalau perangkat berubah |
| VAD | `Segmenter` (energi adaptif) | frame 30 ms, pre-roll 240 ms, hening 650 ms memutus ucapan, min 350 ms, maks 12 s |
| STT | `faster-whisper` `base` int8 di CPU (`translator/stt.py`) | lokal, offline setelah model diunduh, filter Silero VAD, bahasa tetap `en` |
| Terjemahan | Groq `translate_batch(context="voice")` | prompt diberi catatan bahwa input adalah hasil speech-to-text; cache SQLite yang sama dengan OCR |
| Tampilan | overlay layered click-through | caption bawah-tengah (634–1286 px di layar 1920×1080), tumpuk maks 4 baris, TTL 12 s; teks Inggris muncul dulu lalu diganti terjemahan saat Groq menjawab |

Model STT: `tiny` (~75 MB, tercepat), `base` (~145 MB, default; 0.6–0.9 s per ucapan di
mesin ini), `small` (~480 MB, lebih tahan noise berat tapi ~3× lebih lambat dari base).
Ganti lewat `voice.stt_model` atau `--stt-model`. Hasil bench noise di mesin ini (6.8 s,
WER): `base` 0.000 di noise coklat 0–10 dB dan tone mesin 0 dB, 0.053 di white noise 5 dB —
lebih baik dari `tiny` (0.105) dan jauh lebih cepat dari `small`.

Hotkey sama seperti mode OCR: `Ctrl+Alt+T` pause/resume (VAD berhenti mengirim ke STT),
`Ctrl+Alt+R` **tandai area caption** (drag kotak di posisi yang diinginkan, berlaku saat itu
juga dan tersimpan ke `voice.caption_box`), `Ctrl+Alt+O` sembunyikan/tampilkan caption,
`Ctrl+Alt+Q` keluar. Tanpa API key, caption tetap muncul berisi transkrip Inggrisnya saja.

**Menandai tempat caption** (`Ctrl+Alt+R`, atau `--pick` saat start):

```powershell
run_fivem_voice.bat --pick     # pemilih area muncul dulu, lalu caption jalan di area itu
python main.py --voice --pick  # sama, versi source
```

- Saat mode voice jalan, tekan `Ctrl+Alt+R` → layar meredup, drag kotak di mana caption mau
  ditaruh (mis. bawah-tengah layar) → lepas mouse → posisi langsung dipakai dan disimpan.
  `Esc` atau klik kanan = batal, posisi lama tidak berubah.
- Yang dipakai dari kotak itu hanya **left, top, width** — caption satu baris per item dan
  menumpuk ke bawah dari tepi atas kotak. Lebar < 160 px ditolak (terlalu sempit).
- Koordinat di-clamp ke ukuran layar utama: `left` dan `width` ke lebar layar, `top` ke
  `tinggi layar − 60`.
- Tanpa penandaan, caption otomatis di bawah-tengah (`voice.caption_box: null`). Selama
  pemilih terbuka, VAD/terjemahan di-pause supaya tidak ada caption baru yang menimpa kotak.
- Kursor diambil lewat `GetCursorPos` (Win32) di dalam picker, bukan `event.x_root` Tk, supaya
  koordinat kotak persis sama dengan piksel fisik yang dipakai `mss` dan overlay.

**Supaya suara orang lain tertangkap dan jelas:**

- FiveM → Settings → Voice Chat: pakai **Output Device** yang sama dengan speaker default
  Windows (loopback mengikuti speaker default; atau isi `voice.device` dengan potongan nama
  dari `--audio-devices`).
- Naikkan **Voice Chat Volume**, dan saat banyak yang ngomong kecilkan SFX/Music. Loopback
  menangkap semua yang keluar dari speaker: musik game, engine, dan video yang diputar ikut
  masuk ke VAD. Filter Silero di Whisper membuang sebagian besar non-suara, tapi suara
  manusia dari video/musik tetap bisa ikut tertranskrip — jangan putar video bersuara saat
  mode voice dipakai (saat diuji di sini, video YouTube yang sedang berjalan di Chrome ikut
  tertangkap dan membuat satu segmen 12 s).
- Voice chat lewat radio, phone, atau proximity tetap tertangkap selama audionya keluar dari
  speaker yang sama.

**Kalibrasi VAD dan caption** (`config.json` → `voice.*`):

| Key | Default | Fungsi |
|---|---|---|
| `voice.device` | `""` | substring nama loopback; kosong = speaker default |
| `voice.silence_ms` | `650` | jeda hening yang memutus satu ucapan |
| `voice.min_speech_ms` | `350` | buang bunyi pendek (klik, ketukan) |
| `voice.margin_db` | `10.0` | seberapa di atas noise floor dianggap bicara |
| `voice.floor_db` | `-55.0` | batas bawah absolut; speaker pelan: turunkan ke `-60` |
| `voice.max_segment_s` | `12.0` | potong paksa ucapan/radio yang panjang |
| `voice.caption_ttl` | `12.0` | lama caption bertahan setelah update terakhir |
| `voice.max_captions` | `4` | jumlah baris caption bertumpuk |
| `voice.caption_box` | `null` | auto bawah-tengah; bisa `{"left": 600, "top": 740, "width": 700}`, atau tekan `Ctrl+Alt+R` saat mode voice jalan / pakai `--pick` |
| `voice.stt_model` | `base` | `tiny` / `base` / `small` atau path model lokal |
| `voice.language` | `en` | bahasa yang ditranskrip; `auto` untuk deteksi otomatis |
| `voice.rpm` | `20` (FiveM) / `15` | batas request terjemahan voice per menit |
| `voice.batch_size` | `3` | beberapa ucapan yang belum diterjemah digabung dalam 1 request |

**Batasan yang perlu tahu:**

- Caption muncul setelah ucapan selesai, bukan realtime per kata: VAD menunggu hening
  650 ms, Whisper 0.6–0.9 s, lalu Groq ~0.3–1.5 s (tergantung jaringan) — total ~1.5–3 s.
- Kalau dua orang ngomong bersamaan, audionya bercampur dalam satu caption (loopback tidak
  memisahkan pembicara).
- Hanya ucapan Inggris yang ditranskrip benar dengan `voice.language: "en"`; ucapan bahasa
  lain bisa salah transkrip. Set `auto` untuk deteksi bahasa.
- Yang ditangkap hanya suara yang keluar dari speaker yang di-loopback. Kalau output voice
  chat FiveM diarahkan ke perangkat lain, suaranya tidak terdengar oleh mode ini.
- Privasi: audio ucapan diproses Whisper lokal di mesin ini; hanya teks transkrip yang
  dikirim ke Groq.

---

## 13. Panel kontrol GUI (Tkinter)

GUI murni Tkinter (tanpa dependency baru) untuk mengendalikan kedua mode tanpa command line:

```powershell
python main.py --gui          # dari source
run_gui.bat                   # atau double-click GroqTranslator.exe di dist\GroqTranslator
```

Proses GUI **tidak** menjalankan capture/OCR/audio di dalam dirinya sendiri. Setiap mode atau
aksi dijalankan sebagai proses anak (`main.py` / `GroqTranslator.exe`) dan stdout-nya dialirkan
ke halaman Log serta metrik Dasbor. Argumen `--stop-on-eof` dipakai agar mode berhenti rapi saat
GUI menutup stdin proses anak atau mengirim `stop`.

**Isi jendela:**

| Halaman | Fungsi |
|---|---|
| **Dasbor** | Tombol status + pill status (Siap / OCR berjalan / Caption suara berjalan / Menghentikan…), timer durasi, 6 tile metrik langsung dari baris `[stat]` (OCR: OCR FPS, Waktu OCR, Baris, Cache, Request Groq, Token; Voice: Audio, Segmen, STT, Caption, Cache, Request Groq), dua kartu mode dengan tombol `Pilih Area`/`Mulai OCR` dan `Tandai Posisi`/`Mulai Suara` (berubah jadi `Hentikan` saat aktif), Aksi Cepat (Pindai layar, Daftar model, Perangkat audio, Muat ulang config), dan daftar Hotkey Global. |
| **Pengaturan** | Form lengkap per profil: API key (disamarkan, tombol Lihat/Sembunyikan), model, bahasa target/sumber, overlay, OCR (fps, stability_hits, ttl, rpm), Caption Suara (model STT, bahasa, perangkat loopback, max_captions, caption_ttl, VAD), dan Hotkey Global. Validasi angka/rentang + hotkey sebelum simpan, indikator perubahan belum disimpan, tombol `Batalkan` dan `Simpan Pengaturan`, serta `Uji koneksi` ke Groq yang menampilkan `● Terhubung — N model tersedia` atau pesan gagal. |
| **Log** | Keluaran langsung proses anak, diwarnai per jenis baris (stat, error, warning, ok, STT, info, sistem). Auto-scroll, hitung baris, `Salin`, `Simpan…` (default `logs\translator-YYYYMMDD-HHMMSS.log`), `Bersihkan`. Maksimal 2500 baris terakhir disimpan di tampilan. |
| **Bantuan** | Langkah cepat, tabel hotkey sesuai config aktif, batasan yang perlu diketahui (OCR hanya Latin/Chinese/Japanese; fullscreen exclusive hitam → borderless; loopback menangkap semua audio speaker; Whisper lokal CPU; kegagalan Groq menampilkan teks asli; tanpa inject/baca memori), dan daftar baris perintah CLI. |

**Profil konfigurasi** (sidebar kiri bawah): `Default` = `config.json`, `FiveM` = `config.fivem.json`.
Berpindah profil memuat ulang config, label Dasbor, form Pengaturan, dan hotkey Bantuan. Bila ada
perubahan belum disimpan, GUI menawarkan Simpan / Buang / Batal. Berpindah profil atau memuat ulang
config diblokir saat mode/aksi sedang berjalan.

**Aturan mulai/berhenti:**

- Hanya satu proses pada satu waktu (satu mode atau satu aksi cepat). Tombol lain dinonaktifkan.
- `Mulai` otomatis menyimpan perubahan Pengaturan yang belum disimpan terlebih dahulu.
- OCR tanpa `capture.region`: GUI menawarkan memilih area sekarang; setelah drag berhasil, mode OCR
  langsung mulai. Area caption voice yang terlalu sempit (< 160 px) ditolak dan posisi lama dipertahankan.
- API key kosong: konfirmasi dulu, lalu translator tetap jalan tanpa terjemahan (hanya OCR/transkrip).
- `Hentikan` mengirim `stop` lalu menutup stdin; jika 5 detik belum selesai, proses dihentikan paksa
  (`terminate` → `kill` → `taskkill /F /T`). Menutup jendela saat mode berjalan meminta konfirmasi
  dan menghentikan proses anak dengan rapi.

**Hal yang perlu diketahui tentang API key:** `GROQ_API_KEY` di environment menang timpa nilai di
`config.json`; kolom API key di Pengaturan hanya dipakai bila environment kosong. Nilai di config
tersimpan sebagai teks biasa, tidak pernah ditulis ke Log.

Verifikasi GUI yang dijalankan di mesin ini: uji fungsional in-process (70/70 PASS) mencakup
mulai/hentikan mode voice & OCR dengan backend mock, pengisian tile dari baris `[stat]`, siklus
simpan/batal/validasi Pengaturan, pindah profil Default↔FiveM, uji koneksi Groq nyata
(`● Terhubung — 11 model tersedia`), `Tandai Posisi` lewat drag mouse sintetis (tersimpan 600 px;
drag 50 px ditolak; klik kanan membatalkan), salin/bersihkan Log, dan penutupan jendela.
`selftest.py` berisi pemeriksaan `GUI control panel builds + saves settings` (21/21 PASS).
Peluncuran proses nyata `python main.py --gui` jendela muncul < 1 dtk dan exit code 0 saat ditutup.

---

## 14. Struktur file

```
main.py                     CLI: overlay, pick, pick-caption, probe, file, models, mock, voice, stt, audio-devices, gui
translate_bridge.py         HTTP bridge localhost untuk plugin Unity
selftest.py                 self-test end-to-end (mock Groq), 21 pemeriksaan
config.json                 konfigurasi default (termasuk blok voice)
config.fivem.json           preset FiveM (ttl 4 s, overlay replace, 3 fps, voice rpm 20)
requirements.txt
run.bat                     python main.py %*
run_fivem.bat               main.py/exe dengan config.fivem.json
run_fivem_voice.bat         main.py/exe dengan config.fivem.json --voice
run_gui.bat                 buka panel kontrol GUI (exe --gui atau pythonw main.py --gui)
build_exe.bat               pip install pyinstaller + build spec
GroqTranslator.spec         definisi build PyInstaller (onedir + exclude)
version_info.txt            version resource exe (1.0.0.0)
tools/make_icon.py          generator assets/app.ico
assets/app.ico              icon aplikasi
translator/
  config.py                 defaults + deep merge + dotted access + runtime_root()
  capture.py                mss wrapper (per-thread instance)
  ocr_engine.py             RapidOCR + merge baris + filter + path frozen
  groq_client.py            chat completions, pacing, retry, parser JSON
  cache.py                  SQLite cache terjemahan
  pipeline.py               AppState + Engine (thread capture/OCR & thread translate)
  overlay.py                Win32 layered window (UpdateLayeredWindow, premultiplied alpha)
  region_picker.py          drag-select area (Tkinter, kursor via GetCursorPos, prompt bebas)
  hotkeys.py                global hotkey polling (GetAsyncKeyState)
  stt.py                    faster-whisper lazy wrapper + pembersih halusinasi
  voice.py                  loopback audio, VAD segmenter, state caption, VoiceEngine
  mock_groq.py              endpoint Groq palsu untuk uji tanpa key
  gui/
    __init__.py             launch_gui(config_path)
    app.py                  TranslatorApp: shell, state, parsing [stat], tasks, profil, tombol
    theme.py                palet warna, font, scaling DPI (px)
    widgets.py              RoundButton, Toggle, Card, Pill, StatTile, NavButton, ScrollFrame, keycap
    runner.py               Runner: spawn proses anak, baca stdout UTF-8, stop rapi/fallback kill
    dashboard_page.py       halaman Dasbor (hero, tile statistik, kartu mode, aksi cepat, hotkey)
    settings_page.py        halaman Pengaturan (form, validasi, simpan/batal, uji koneksi)
    pages.py                halaman Log (tag warna, simpan/salin/bersihkan) dan Bantuan
unity-hook/
  TranslationHook.cs        plugin BepInEx 6 (TMP_Text / UI.Text prefix hook)
samples/
  strings.txt               contoh input untuk mode --file
  voice_sample.wav          contoh ucapan Inggris 6.8 s (16 kHz mono) untuk --stt/--voice-wav
```

Catatan privasi: hanya teks yang terbaca OCR (atau transkrip suara di mode voice) yang
dikirim ke Groq. Jangan arahkan region ke jendela berisi data pribadi (chat, email) kalau
tidak ingin teks itu keluar ke API, dan jangan aktifkan mode voice saat ada pembicaraan
pribadi yang keluar dari speaker.
