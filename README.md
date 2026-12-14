# ÇevirKazan Web – Render Free

Android APK'dan uyarlanan, Türkçe mobil uyumlu bir web kontrol panelidir. **APK'nın birebir kopyası değildir.** Üçüncü taraf Shell API uç noktaları, yüklenen APK'nın decompile edilmiş `ShellApiClient.java` dosyasından alınmıştır; **canlı API'de test edilmedi ve resmî destek doğrulanmadı.** Sağlayıcının izinleri, kimlik doğrulama politikaları ve API değişiklikleri nedeniyle işlem başarısız olabilir.

## İşlevler

- Yönetici şifresi ile korunan web paneli, mobil görünüm ve PWA manifesti
- SMS OTP isteği ve doğrulaması (API açılırsa)
- Hesap kasasında Fernet ile şifrelenmiş oturum verileri
- Oyun ve ödül durumunu manuel sorgulama
- Açıkça kullanıcı onayıyla tek bir ödül talebi; paralel/seri otomatik ödül alma yok
- Hesap başına hedef ödül seçimi (ör. 500), hedef dışındaki ödülleri gizleme, hedef kazanıldığında salt-okunur takibi durdurma
- 10 saniyeye kadar kısa aralıkla bir salt-okunur takip, loglar, hesap silme; otomatik çark çevirme veya otomatik ödül talebi yok
- Ücretsiz Render web service için `render.yaml` ve `/health` endpoint'i

## Render kurulumu

1. Bu dalı kendi GitHub depona al ya da bu dalı Render'da kaynak dal olarak seç.
2. Render → **New** → **Blueprint** → bu GitHub deposunu/dalı seç (veya New Web Service ile `render.yaml` komutlarını gir).
3. `ADMIN_PASSWORD` için **en az 12 karakterli güçlü bir şifre** ayarla. `APP_SECRET` gizli ve en az 24 karakter olmalı; Blueprint onu otomatik üretir.
4. İlk kurulumda `SHELL_API_ENABLED=false` kalır. İzinli ve gerçek API entegrasyonunu kullanmak için Render Environment'ta `SHELL_API_ENABLED=true` yap.
5. **Kalıcı hesap saklamak istersen** `DATABASE_URL` ortam değişkenine harici PostgreSQL bağlantını ekle. Ücretsiz Render diski kalıcı değildir. Harici ücretsiz DB farklı bir hizmetin kotasına ve şartlarına tabidir.
6. Uygulamayı açıp yönetici şifresiyle giriş yap. Render URL'sini kimseyle paylaşma; paylaşsan bile yönetici şifresi zorunludur.

**Web Service alternatif kurulum:** Build `pip install -r requirements.txt`, Start `uvicorn app:app --host 0.0.0.0 --port $PORT --proxy-headers`, instance `Free`.

## Yerel çalışma

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export APP_SECRET='change-this-to-a-very-long-secret-key'
export ADMIN_PASSWORD='change-this-strong-password'
export COOKIE_SECURE=false
uvicorn app:app --reload
```

Panel: http://localhost:8000 ; health: http://localhost:8000/health

## Önemli sınırlamalar

- Render Free web servisi yaklaşık 15 dakika gelen trafik görmeyince **uyur**; takip de durur. Uyandığında/yeniden başladığında önceki takip görevleri devam etmez. **Kesintisiz 7/24 takip yoktur.** Uyanık tutma hileleri kullanılmaz.
- Ücretsiz hizmette yerel `/tmp` SQLite kayıtları **geçicidir**. `DATABASE_URL` ile dış DB bağlantısı şarttır. Şifreleme anahtarı `APP_SECRET` değişirse eski kayıtlar çözülemez.
- OTP verisi 5 dakika ve servis süresince bellekte saklanır; yeniden başlatmada kaybolur.
- Shell API'nin Android dışından çalışması garanti değildir. Uygulama web cihazı olarak dürüstçe tanımlanır; API reddedebilir. Daha önce oluşturulmuş **kendi cihaz ID** bilginiz varsa web formunda kullanabilirsiniz. **Oturum bilgilerini sohbette veya GitHub'da paylaşmayın.**
- `SHELL_API_ENABLED` varsayılan olarak kapalıdır; yalnızca hizmet sağlayıcının izin verdiği erişimlerde açılmalıdır.
- Otomatik çoklu ödül talepleri, cihaz taklidi ve hız limiti aşma yöntemleri aktarılmamıştır.

## Güvenlik

Güçlü yönetici şifresi, oturum çerezi (HttpOnly + Secure + SameSite Strict), CSRF başlığı, temel giriş hız sınırı, şifrelenmiş hesap saklama, gizli tokenların loglanmaması. GitHub'a gerçek `.env`, token, müşteri verisi, APK içinden çıkan oturum sırları yükleme. Küçük, tek yönetici panelidir; kamuya açık çok kullanıcılı SaaS olarak tasarlanmamıştır.

## Takip ayarları

Her hesap için hedef ödül (ör. `50`, `500`), kontrol aralığı (60–3600 saniye) ve sorgu sayısı üst sınırı (1–100) seçilebilir. Sistem **ödül üretmez / çarkı çeviremez**, yalnızca izinli durum sorgusu yapar. Hedef dışı ödüller filtrelenir; hedef kazanılmış görünürse izleme durur, otomatik talep gönderilmez. 429 / 401 / 403 yanıtlarında takip durur. Seçilen ödülün çıkması garanti değildir. Render Free uyuduğunda izleme devam etmez.

## Takip ayarları

Hesap seçtikten sonra **Hedef ödül** (örneğin `50`), **Kontrol aralığı** (60–3600 saniye) ve **Maksimum sorgu sayısı** (1–10.000) kullanıcı tarafından ayarlanabilir. Süre API hız limitinin altında olamaz, HTTP 429 gelirse takip durur. Bu sorgular yalnızca *durum okuma* işlemleridir; ödül oluşturmaz, sonucu değiştirmez veya otomatik ödül talep etmez. Ücretsiz Render uykuya geçince takip de durur.

## Hedef seçim menüsü

Hedef tutarı yazmak yerine 50, 100, 250, 500 veya 1.000 TL seçeneklerinden biri seçilir. Her hesaba ayrı kaydedilir. Kontrol aralığı 60–3600 saniye ve toplam sorgu sayısı 1–10.000 olarak belirlenebilir. Bu ayarlar sadece sorgulama ve filtrelemeyi yönetir; ödül sonucunu belirlemez, otomatik ödül talebi ya da seri çark çevirme sağlamaz. APK’deki alan gerçekte serbest metindir; menü kullanımı kolaylaştırmak için eklenmiştir.

## Takip sıklığı

Takip aralığı panelden 10–3600 saniye arasında seçilebilir (varsayılan 30 saniye). Tek bir salt-okunur oyun durumu sorgusu yapılır, paralel çark çevirme veya otomatik ödül talebi yoktur. API 429 yanıtı verirse takip durur. Sağlayıcı daha uzun aralık istiyorsa onun sınırı uygulanmalıdır.
