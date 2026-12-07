# StrDub

**YouTube videolarını kendi bilgisayarınızda, kendi dilinize seslendirin.**

StrDub, yerel bir yapay zekâ sunucusuyla çalışan bir Chrome eklentisidir. Bir YouTube videosu açın, **Evet,
dublajla**'ya basın; video sizin dilinizde devam eder. Her konuşmacı kendi klonlanmış sesiyle konuşur, müzik ve
ortam sesi dublajın altında korunur ve ses görüntüyle senkron kalır. Bulut tabanlı bir çeviri modeli seçmediğiniz
sürece hiçbir şey dışarı gitmez ve ödenecek bir ücret yoktur.

[English](README.md)

- **Her konuşmacı kendi sesiyle.** Konuşmacılar ses izinden ayırt edilir ve her birinin sesi, kendi temiz
  konuşmasından birkaç saniyeyle klonlanır. Klon hazır olana kadar konuşmacının cinsiyetine uygun hazır bir ses
  okur.
- **Arka plan korunur.** Konuşma müzikten ve ortam sesinden ayrılır; yalnızca konuşma değiştirilir.
- **Her zaman senkron.** Ses, video çalarken yakalanmaz. StrDub sesi önceden indirir ve oynatma noktasının
  ilerisini hazırlar. Her dublaj cümlesi, orijinal cümlenin başladığı ana sabitlenir. Çeviri uzun kalacaksa
  StrDub önce daha kısa bir çeviri ister, sonra sesi biraz hızlandırır; son çare olarak o cümle için videoyu
  hafifçe yavaşlatır. Hazır olmayan bir yere atlarsanız video bekler, ses geride kalmaz.
- **İstediğiniz dil, istediğiniz model.** Dublaj dilini eklentinin penceresinden seçersiniz; video oynarken
  değiştirirseniz yalnızca çeviri ve ses yeniden hazırlanır. Konuşma tanıma için herhangi bir
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper) modeli kullanılabilir. Çeviri,
  [Ollama](https://ollama.com)'daki herhangi bir modelle ya da OpenAI uyumlu herhangi bir sunucuyla çalışır:
  LM Studio, llama.cpp, vLLM, OpenRouter, OpenAI. Ses için XTTS v2 (klonlama, 17 dil) ya da
  [Piper](https://github.com/OHF-Voice/piper1-gpl) (dil başına tek ses, 50'den fazla dil, işlemcide çalışır)
  seçilebilir.
- **Yalnızca altyazı:** okumayı tercih ederseniz çeviri altyazı olarak görünür, orijinal ses kalır.
- **Tekrar izlenen video hemen oynar.** Hazırlanan dublaj bir gün önbellekte tutulur.
- **Ayak altında dolaşmaz.** Sunucu dublajlı bir video oynatınca başlar; 15 dakika boyunca dublajlı video
  oynatılmazsa kapanır ve ekran kartı belleğini geri verir.
- Eklentinin arayüzü İngilizce ve Türkçedir; tarayıcının diline uyar.

## Gereksinimler

- Windows 10 ya da 11 ve Chrome (ya da Chromium tabanlı başka bir tarayıcı).
- Varsayılan kurulum için 8 GB belleği olan bir NVIDIA ekran kartı (Whisper large-v3-turbo + TranslateGemma 4B +
  XTTS v2 + Demucs). Daha küçük modeller, Piper ya da uzak bir çeviri sunucusu daha az bellek ister; bkz.
  [Bellek](#bellek).
- [uv](https://docs.astral.sh/uv/), PATH'te [FFmpeg](https://ffmpeg.org), [Node.js](https://nodejs.org) (yt-dlp
  YouTube için kullanır) ve varsayılan yerel çeviri için [Ollama](https://ollama.com).

## Kurulum

1. Depoyu indirin (ya da `git clone https://github.com/sakirsek/strdub`).
2. **`setup.cmd`**'yi çalıştırın. Bu betik:
   - Python ortamını kurar (CUDA'lı PyTorch dahil; ilk seferde birkaç GB indirir);
   - `backend/config.toml` dosyasını oluşturup Not Defteri'nde açar: `target_lang` değerini (isterseniz modelleri
     de) ayarlayın, kaydedip kapatın;
   - ayarların gerektirdiği modelleri indirir. XTTS v2 için modelin lisansını gösterir ve kabul etmenizi ister;
   - eklentinin sunucuyu başlatmasını sağlayan küçük başlatıcıyı kaydeder (kullanıcınız için tek bir kayıt
     defteri anahtarı).
3. Chrome'da `chrome://extensions` sayfasını açın, **Geliştirici modu**'nu açın, **Paketlenmemiş öğe yükle**'yi
   seçin ve `extension` klasörünü gösterin.

Başlatıcı, eklentinin kimliğine göre kaydedilir. Chrome bu kimliği eklentinin yüklendiği klasörden türetir:
klasörü taşırsanız `setup.cmd`'yi yeniden çalıştırın.

## Kullanım

Bir YouTube videosu açın (Shorts da olur). StrDub dublaj yapıp yapmayacağını sorar: **Evet, dublajla**,
**Yalnızca altyazı** ya da **Hayır**. İlk seferde sunucu başlar ve modeller yüklenir (yaklaşık 40 sn; bilgisayar
yeni açıldıysa 2 dakikaya kadar). Sonrasında ilk cümleler yaklaşık 10 saniyede hazır olur ve video sizin dilinizde
devam eder.

Oynatıcının sağ altındaki düğme dublajı açıp kapatır ve ses ile altyazı arasında geçiş yapar. Araç çubuğundaki
pencerede ayarlar bulunur: dublaj dili, önce sor ya da otomatik dublajla, ses ya da yalnızca altyazı, dublaj
sırasında orijinal sesin seviyesi, altyazı boyutu ve önbellek. Sunucu da buradan durdurulabilir.

**`StrDub.cmd`** sunucuyu sistem tepsisinde kendiniz başlatmanızı sağlar (gri = yükleniyor, kehribar = hazır,
mercan = sorun var). Tepsi menüsünden ayar dosyasını, önbellek klasörünü ve günlüğü açabilir, **Windows ile
başlat**'ı açabilirsiniz. **`start-strdub.cmd`** sunucuyu günlüğüyle birlikte bir konsolda çalıştırır.

## Ayarlar

Tüm ayarlar `backend/config.toml` dosyasındadır; [`config.example.toml`](backend/config.example.toml) her ayarı
varsayılan değeriyle listeler. Değişiklikten sonra sunucuyu yeniden başlatın. Her anahtar `STRDUB_<ANAHTAR>`
ortam değişkeniyle de verilebilir (örneğin `STRDUB_TARGET_LANG=de`); ortam değişkeni dosyadaki değeri geçersiz
kılar.

| Anahtar | Varsayılan | |
|---|---|---|
| `target_lang` | `tr` | Varsayılan dublaj dili (ISO 639-1); pencereden başka bir dil seçilebilir. |
| `source_lang` | `auto` | Videoların dili; `auto` her videoda dili kendisi bulur. |
| `whisper_model` | `large-v3-turbo` | Herhangi bir faster-whisper modeli ya da yerel bir CTranslate2 klasörü. |
| `translator` | `ollama` | `ollama` ya da OpenAI uyumlu herhangi bir sunucu için `openai`. |
| `translate_url` | *(arka uca göre)* | Örneğin LM Studio için `http://127.0.0.1:1234/v1`. |
| `translate_model` | `translategemma:4b` | Örneğin `translategemma:12b`, `qwen3:8b`, `gpt-4o-mini`. |
| `translate_api_key` | | `openai` için; `STRDUB_TRANSLATE_API_KEY` ortam değişkeninde tutmak daha iyidir. |
| `tts` | `xtts` | `xtts` (ses klonlama, ekran kartı) ya da `piper` (tek ses, işlemci). |
| `piper_voice` | *(dil için ilk ses)* | Örneğin `de_DE-thorsten-medium`. |
| `separate` | `true` | Arka planı dublajın altında koru (Demucs). |
| `speaker_threshold` | `0.45` | Daha fazla konuşmacıyı ayırt etmek için yükseltin. |
| `port` | `7788` | Değiştirirseniz `extension/background.js` içindeki `PORT`'u ve `extension/manifest.json`'u da değiştirin. |
| `cache_hours`, `cache_mb` | `24`, `2048` | Hazırlanan dublajın ne kadar süre ve ne kadar boyutta tutulacağı. |
| `idle_minutes` | `15` | Dublajlı video oynatılmadan bu kadar süre geçince sunucu kapanır (0 = hiç kapanmaz). |

### Diller

Penceredeki **Dublaj dili** menüsü, ses modellerinin konuşabildiği dilleri listeler; başka bir dil seçene kadar
`target_lang` kullanılır. Dil; çeviri istemini, sesin dilini, seslendirmeden sonraki konuşma kontrolünü ve
seslendirmeden önceki metin temizliğini belirler. Açık bir videoda dili değiştirirseniz transkript ve
konuşmacıların sesleri korunur; çeviri ve ses, oynatma noktasından itibaren yeniden hazırlanır ve yeni dil hazır
olana kadar video bekler.

- **XTTS v2** İngilizce, İspanyolca, Fransızca, Almanca, İtalyanca, Portekizce, Lehçe, Türkçe, Rusça,
  Felemenkçe, Çekçe, Arapça, Çince, Macarca, Korece, Japonca ve Hintçe konuşur.
- **Piper** 50'den fazla dili, her biri için sabit bir sesle (klonlamasız) kapsar. XTTS'in konuşmadığı bir dili
  sunmak için `backend/` klasöründe o dilin Piper sesini indirin: `uv run python -m strdub.download --lang sw`
  (sesleri `--list-voices --lang sw` ile listeleyebilirsiniz). Sunucu yeniden başlayınca dil menüde görünür.
- Çeviri modellerinin dil kapsamı değişir; TranslateGemma 55 dili kapsar.

Modelleri değiştirdikten sonra, yeni ayarların gerektirdiklerini indirmek için `setup.cmd`'yi yeniden çalıştırın
(ya da `backend/` içinde `uv run python -m strdub.download`).

### Bellek

8 GB'lık ekran kartında varsayılan kurulum boştayken yaklaşık 7,0 GB, en yoğun anında 7,9 GB kullanır:
TranslateGemma 4B ~2,9 GB, PyTorch modelleri (XTTS, Demucs, ECAPA) ~2 GB, kalanı Whisper ve CUDA bağlamı. Daha
azı için: `tts = "piper"` (yaklaşık 2 GB daha az), daha küçük bir Whisper (`small`, `medium`), başka bir
makinede ya da serviste çalışan bir çeviri modeli veya `separate = false`.

## Nasıl çalışır

```
YouTube sesi (yt-dlp, arka planda önceden indirir)
  ├─► Silero VAD ─► konuşma pencereleri ─► Whisper ─► kelime zamanlı cümleler
  └─► Demucs ─► konuşma + arka plan (müzik, ortam sesi)
                  └─► ECAPA ses izleri ─► kim konuşuyor? (konuşmacı başına 6–12 sn referans)
cümle ─► çeviri modeli ─► (sığmayacaksa daha kısa bir dublaj çevirisi)
çeviri ─► konuşmacının sesiyle XTTS v2 / Piper ─► Whisper kontrolü ─► + arka plan ─► Opus klip
```

Eklenti, oynatma konumunu sunucuya düzenli aralıklarla bildirir. Sunucu o konumdan ileriye doğru adım adım
çalışır: konuşmaları bulur, bir pencereyi yazıya döker, bir cümleyi çevirip seslendirir. Her şeyin ne kadar
ilerisine kadar hazır olduğunu (*ufuk*) bildirir. Eklenti her klibi cümlesinin başında çalar, çevresinde orijinal
sesi kısar ve oynatma ufka ulaşınca videoyu bekletir.

Dosya haritası, genişletme (yeni ses motoru, çeviri arka ucu, dil kuralları, eklenti dili) ve geliştirme notları
için [İngilizce README](README.md#code-map)'ye bakın.

## Sınırlar

- Canlı yayınlar desteklenmiyor (geçmiş yayınların kayıtları destekleniyor).
- Çok az konuşan kişiler (toplamda 2 saniyenin altında) en benzer konuşmacının sesiyle okunur.
- İki kişinin aynı cümlede konuştuğu yerlerde ses ikisinden birine verilir.
- Şimdilik yalnızca Windows: tepsi uygulaması, başlatıcı ve CUDA kurulumu Windows'a özgü.

## Sorumlu kullanım

StrDub, videoları kendiniz, kendi dilinizde izlemeniz için yapıldı. Dublajladığınız videoların sesini
[yt-dlp](https://github.com/yt-dlp/yt-dlp) ile indirir; YouTube'un Hizmet Şartları buna izin vermez. XTTS ile
videodaki kişilerin seslerini taklit eder. Dublaj sesi yerel önbellekte kalır ve bir gün sonra silinir. Bu sesi
yayımlamayın ve StrDub'ı gerçek bir kişinin ağzına söz koymak için kullanmayın.

## Lisans

StrDub'ın kendi kodu [MIT Lisansı](LICENSE) altındadır. Modeller bu depoda yer almaz; kurulum sırasında indirilir
ve her birinin kendi lisansı vardır. Özellikle **XTTS v2, yalnızca ticari olmayan kullanıma izin veren Coqui
Public Model License altındadır**; TranslateGemma ise Gemma Kullanım Koşulları'na tabidir. Modeller, kütüphaneler
ve eklentiyle gelen IBM Plex yazı tipleri için [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) dosyasına bakın.
