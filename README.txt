GROQ TRANSLATOR v1.0.2
Penerjemah teks game di layar (OCR) dan caption suara (voice) memakai Groq API.

ISI PAKET
- GroqTranslator.exe     aplikasi utama (tanpa instalasi)
- _internal\             runtime Python, model OCR, DLL (jangan dihapus)
- run_gui.bat            membuka panel kontrol
- run_fivem.bat          mode overlay OCR dengan preset FiveM
- run_fivem_voice.bat    mode caption suara dengan preset FiveM
- config.json            konfigurasi default
- config.fivem.json      preset FiveM
- samples\               contoh input

KEBUTUHAN
- Windows 10/11 64-bit, koneksi internet.
- API key Groq milik sendiri (gratis di https://console.groq.com/keys).

CARA PAKAI
1. Ekstrak seluruh folder ke lokasi yang bisa ditulis (misalnya Documents atau
   Desktop). Jangan ke Program Files: config, cache, dan log ditulis di folder ini.
2. Jalankan GroqTranslator.exe (atau run_gui.bat) untuk membuka panel kontrol.
3. Buka halaman Pengaturan, tempel API key Groq, lalu klik Simpan Pengaturan.
4. Di halaman Dasbor, pilih profil Default (umum) atau FiveM, klik Pilih Area,
   lalu drag kotak pada area teks game yang ingin diterjemahkan.
5. Klik Mulai OCR untuk teks layar, atau Mulai Caption suara untuk audio.

CATATAN
- Paket ini tidak berisi API key. Setiap pengguna memakai key sendiri dan kuota
  mengikuti akun Groq masing-masing.
- API key juga bisa diberikan lewat environment variable GROQ_API_KEY.
- Windows SmartScreen akan memperingatkan karena exe belum ditandatangani digital.
  Pilih More info / Info selengkapnya, lalu Run anyway / Tetap jalankan.
- Mode caption suara mengunduh model Whisper (sekitar 145 MB) saat pertama kali
  dipakai, jadi butuh internet pada pemakaian pertama.
- Ukuran folder setelah diekstrak sekitar 463 MB. Jangan pindahkan sebagian file
  dari folder _internal.
- Cache terjemahan ada di cache\translations.db dan bisa dihapus kapan saja.
- Profil FiveM otomatis dipilih saat config.fivem.json ada di folder ini.
