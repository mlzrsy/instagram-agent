# Instagram İçerik Agent'ı

Mobil uygulama / ASO / growth konusunda her gün bir Instagram carousel'i üreten ve @mel.techgirl hesabında kendi kendine paylaşan agent.

## Nasıl çalışır
Her gün GitHub Actions `src/run.py`'yi çalıştırır:
1. **Konu seç:** `config.yaml` → `topics` listesinden daha önce paylaşılmamış ilk konu (`data/history.json`). Liste bitince model geçmişe bakıp yeni konu önerir. Konuya `facts` eklenirse metin yalnızca o bilgilere dayanır ve paylaşmadan önce onlarla karşılaştırılır.
2. **Yaz:** Gemini, `prompts/writer.md` kurallarıyla slaytları, caption'ı ve hashtag'leri yapılandırılmış JSON olarak üretir.
3. **Kontrol et:** slayt sayısı, uzunluklar, hashtag biçimi, yasaklı ifadeler. Geçmezse hatalarla birlikte yeniden yazdırılır (en fazla 2 deneme). Yine geçmezse o gün **paylaşılmaz**.
4. **Çiz:** Jinja şablonu + Playwright → 1080x1350 PNG.
5. **Paylaş:** Cloudinary'ye yükle → Instagram carousel (`is_ai_generated=true`).
6. **Hafızaya yaz:** `data/history.json` (aynı gün iki kez paylaşmaz, konu tekrarlamaz).

## Video (Reels) formatı
`config.yaml` → `format: video`. Adımlar: Gemini senaryo yazar → Gemini TTS tek istekte seslendirir → faster-whisper kelime zamanlarını bulur → `video/` klasöründeki Three.js sahne kiti kare kare çizer → ffmpeg birleştirir → Reels olarak paylaşılır. Görüntü kodla çizildiği için video üretim modeline ücret ödenmez.
- **Eski formata dönmek:** `format: carousel`
- **Dil:** `video.language: tr` / `en` · **Ses:** `video.voice`, `video.voice_style`
- **Senaryo kuralları:** `prompts/video.md` · **Yeni nesne/mekân:** `video/kit.js` + `src/video.py` içindeki listeler
- Video gün boyu üretilemezse son denemede carousel paylaşılır.

## Video analizi
Agent her videonun yaklaşık bir gün sonraki izlenme, beğeni, yorum ve paylaşım sayısını `data/history.json`'a yazar; en az 4 ipucu videosu ölçülünce yeni konuları ilgi görenlere yakın seçer. Kapatmak için `config.yaml` → `analysis.enabled: false`

## Haber videoları ve story
Günün ipucuna ek olarak, önemli bir teknoloji haberi varsa günde 1 haber videosu paylaşılır (`config.yaml` → `news`). Haber resmi bir kaynaktan ya da en az iki siteden gelmeli; metin kaynakla karşılaştırılır, uyuşmazsa **paylaşılmaz**.
- **Elle haber eklemek:** `news.queue` · **Kapatmak:** `news.enabled: false`
- **Story:** her video story'ye de konur · kapatmak için `video.share_to_story: false`

## LinkedIn
Her Instagram paylaşımından sonra aynı konuda İngilizce, yazı ağırlıklı bir LinkedIn postu (tek görselle) paylaşılır. Video LinkedIn'e yüklenmez.
- **Yazım kuralları:** `prompts/linkedin.md` · **Uzunluk, imza, görsel etiketi, kapatma:** `config.yaml` → `linkedin`
- **Token:** GitHub Secret `LINKEDIN_ACCESS_TOKEN` (izinler: `openid`, `profile`, `w_member_social`). 60 gün geçerli; süresi dolunca GitHub'da bildirim açılır ve yenisi gerekir. Token yoksa yalnızca Instagram paylaşılır
- **Denemek:** Actions → Run workflow → `linkedin-ornek` (örnek yazı, paylaşmaz) ya da `linkedin-kontrol` (token'ı dener, paylaşmaz)

## Kontrol (kod bilmeden)
- **Durdurmak:** GitHub → Actions → "Gunluk Instagram paylasimi" → `...` → **Disable workflow** (telefondan da olur). Ya da `config.yaml` → `paused: true`
- **Paylaşmadan denemek:** Actions → Run workflow → mode: `dry-run` (slaytlar çalışmanın "Artifacts" bölümüne düşer)
- **Konu/ton/model:** `config.yaml`; yazım kuralları `prompts/writer.md`
- **Paylaşım saatleri:** `config.yaml` → `posting_hours` (Türkiye saati). GitHub geç başlatsa da bu saatlerin dışında paylaşılmaz; elle çalıştırma (`live`) da buna uyar
- **Deneme saatleri:** `.github/workflows/daily.yml` → `cron` satırları (UTC; Türkiye = UTC+3)
- **Yanlış gönderi:** Instagram uygulamasından elle sil

## Gizli bilgiler
GitHub → Settings → Secrets and variables → Actions: `GEMINI_API_KEY`, `IG_ACCESS_TOKEN`, `CLOUDINARY_URL`, `LINKEDIN_ACCESS_TOKEN`. Lokalde `.env` (asla commit edilmez).

## Kurulum (Mac)
```bash
cd ~/Documents/instagram-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env      # sonra .env'i ac ve anahtarlari yaz
python src/run.py --dry-run
```
