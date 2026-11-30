# EffortLens

[English](README.md) · **Türkçe**

EffortLens, müşterilerinizi yoran destek taleplerini bulur ve müşteri
şikâyet etmek zorunda kalmadan önce ekip liderine haber verir.

[![EffortLens web arayüzünde 40 saniyelik tur](docs/media/effortlens-tour.gif)](docs/media/effortlens-tour.mp4)

*40 saniyelik tur: genel bakış, bir karar ve puan dökümü, belirsizler kuyruğu,
ayarlar simülatörü, etiketleme ve bildirimler.
[mp4 olarak izle](docs/media/effortlens-tour.mp4).*

> **Durum: v0.2.0, erken aşama.** Slack gerçek bir çalışma alanında test
> edildi. Zendesk yalnızca taklit (mock) HTTP ile doğrulandı, gerçek bir
> hesapla değil. Aşağıdaki tüm ölçümler sentetik bir veri kümesinden gelir.

## Ne işe yarar

Bazı talepler panoda sorunsuz görünür ama müşteri için yorucudur. Müşteri
ekipten ekibe aktarılır, sorunu baştan anlatmak zorunda kalır, talebi yeniden
açar ya da saatlerce bekler. EffortLens bu talepleri sizin yerinize fark eder:

1. **Talebin tamamını okur.** Mesajlar, aktarımlar, yeniden açılmalar ve aynı
   müşterinin önceki talepleri buna dahildir.
2. **Bir dil modeline birkaç dar soru sorar.** Konu ne? Müşterinin işi
   etkileniyor mu? Ne kadar sinirli? Aynı bilgiyi tekrar vermek zorunda
   kaldı mı?
3. **Talebe 1 ile 7 arasında bir Müşteri Efor Puanı (CES) verir.** Puan sabit
   bir formülden çıkar, böylece bir talebin o puanı neden aldığını her zaman
   görebilirsiniz.
4. **Puanı talebe geri yazar.** Puan yüksekse Slack'e bir uyarı da gönderir.
5. **Lider puanı tek tıkla onaylar ya da düzeltir.** Her yanıt saklanır.
   Böylece uyarıların ne kadar isabetli olduğunu ölçüp ayarlayabilirsiniz.

Model emin değilse EffortLens uyarı göndermez. Talebi bir kişinin karar
vermesi için *belirsizler* kuyruğuna koyar.

## Neler görürsünüz

Web arayüzü her kararı gösterir ve ekibinizin bunlar üzerinde işlem yapmasını
sağlar. Arayüz İngilizce ve Türkçe kullanılabilir.

| Sayfa | Kim kullanabilir | Ne işe yarar |
|---|---|---|
| Genel bakış | herkes | Puanlar, hacimler, uyarılar ve maliyet tek bakışta. |
| Kararlar | herkes | Puanlanan her talep; puanın adım adım dökümü ve maskelenmiş talep geçmişi. |
| Bildirimler | herkes | Gönderilen uyarılar. |
| Değerlendirme | herkes | Puanlamanın etiketli taleplere göre ne kadar başarılı olduğu. |
| Belirsizler | liderler | Modelin emin olamadığı talepler. Normal ya da yüksek efor olarak işaretlenir. |
| Düzeltmeler | liderler | Her onay ve düzeltme, denetim kaydıyla birlikte. |
| Etiketleme | liderler | Talepleri klavyeyle tek tek etiketleyip bir test kümesi oluşturma. |
| Deneme alanı | liderler | Bir konuşmayı yapıştırıp puanlama. Hiçbir şey kaydedilmez ya da gönderilmez. |
| Ayarlar | yöneticiler | Eşiği, ağırlıkları ve kuralları değiştirme. Kaydetmeden önce etkisini simüle etme, sonra geri alma. |
| İşler, Entegrasyonlar, Kullanıcılar | yöneticiler | Kuyruk durumu, bağlantı sağlığı ve kullanıcı rolleri. |

Ayrıntılar [docs/web-ui.md](docs/web-ui.md) dosyasında (İngilizce).

## Puan nasıl çıkar

Her talep 1 puanla başlar. **Olanlar** için puan eklenir: çok sayıda müşteri
mesajı, aktarımlar, yeniden açılmalar, uzun beklemeler, 30 gün içinde aynı
konunun tekrar gelmesi, kanal değişikliği. **Modelin okudukları** için de
puan eklenir: müşterinin işi aksıyor ya da durmuş, müşteri sinirli, müşteri
bilgiyi tekrar vermek zorunda kalmış. Toplam en fazla 7 olur:

```
CES = min(7, 1 + structural + impact + frustration + repeating)
```

Eşiğe (varsayılan 5.0) ulaşan ya da onu geçen talep uyarı üretir. Aynı talep
12 saat içinde tekrar uyarılmaz. Modelin güveni 0.6'nın altındaysa talep
uyarı yerine belirsizler kuyruğuna gider. Bu değerlerin hepsi `config.yaml`
içindedir. Formülün tamamı [docs/scoring.md](docs/scoring.md) dosyasında
(İngilizce).

## 5 dakikada deneyin (API anahtarı gerekmez)

Docker ve [uv](https://docs.astral.sh/uv/) gerekir.

```bash
git clone https://github.com/bymustfa/effort-lens && cd effort-lens
docker compose up -d postgres
uv sync
cp .env.example .env
uv run effortlens demo
```

`demo` tabloları oluşturur, iki örnek talebi kuyruğa koyar, worker'ı
çalıştırır ve sonucu yazdırır. Varsayılan ayarlarla çevrimdışı sahte bir
etiketleyici kullanır ve uyarıları konsola yazar. Hiçbir veri makinenizden
çıkmaz:

```
demo-first-contact: CES 1.5  other/none  escalation=uncertain
demo-escalation: CES 6.0  hardware/none  escalation=threshold
```

Sahte etiketleyici yalnızca anahtar kelimelere bakar. Bu yüzden ilk talepten
emin değildir (güven düşük, asla uyarı vermez). Demoyu 12 saat içinde tekrar
çalıştırırsanız ikinci talep `escalation=cooldown` gösterir: zaten
uyarılmıştır.

**Web arayüzünü açın.** Bunun için Node.js de gerekir. Arayüzü bir kez
derleyin ve sunucuyu yerel girişle başlatın:

```bash
cd web && npm ci && npm run gen:api && npm run build && cd ..
uv run effortlens users grant UDEV admin
EFFORTLENS_DEV_LOGIN=1 uv run effortlens serve
```

<http://localhost:8000> adresini açın ve dev login ile giriş yapın. Dev login
yalnızca kendi makinenizde çalışır. Gerçek kurulumda kullanıcılar Slack ile
giriş yapar.

**Claude kullanın.** `.env` dosyasına `ANTHROPIC_API_KEY` ekleyin ve
`uv run effortlens demo --llm anthropic` çalıştırın. Claude ilk talebi
`software/none` (CES 1.5, eşiğin altında), ikincisini `hardware/degraded`
(CES 7.0) olarak etiketler.

**Slack'e gönderin.** [docs/slack.md](docs/slack.md) adımlarını izleyin ve
`--notifier slack` ekleyin.

## Kurulum ve işletme

Bu bölüm EffortLens'i çalıştıracak kişi içindir.

```
Zendesk webhook ──► API (HMAC check) ──► Postgres queue ──► worker
                                                              │
     fetch history ◄──────────────────────────────────────────┘
          │
     mask PII ─► structural signals ─► LLM labels ─► CES formula
                                                         │
                         write score to ticket ◄─────────┤
                         Slack alert (threshold) ◄───────┘
                                  │
                   lead confirms / corrects ─► corrections table + ticket
```

- **Webhook API** (`effortlens serve`): `POST /webhooks/zendesk` imzayı
  doğrular, talebi idempotent olarak kuyruğa koyar ve hemen yanıt verir.
  Sağlık kontrolleri için `/health` ve `/health/ready` vardır. Web arayüzünü
  de aynı süreç sunar.
- **Kuyruk ve worker** (`effortlens worker`): Postgres `SKIP LOCKED`; kesintilerde
  (LLM, Zendesk, Slack) artan beklemeyle yeniden deneme; takılan işleri
  kurtarma. Model çalışmadığında iş kaybolmaz; bekler ve yeniden çalışır.
- **Modlar**: `dry-run` yalnızca puanı saklar, `shadow` puanı talebe de yazar,
  `live` ayrıca bildirim gönderir. `dry-run` ile başlayın.
- **Etiketleyiciler**: Anthropic Claude (varsayılan), OpenAI, Ollama,
  çevrimdışı sahte etiketleyici ve deneysel yerel [Laya](docs/laya.md)
  bağdaştırıcısı. Sıcaklık 0, yapılandırılmış çıktı, geçersiz çıktıda bir kez
  yeniden deneme; maliyet ve gecikme her kararla birlikte saklanır. Promptlar
  `prompts/` altında sürümlenir.
- **Gizlilik**: e-posta adresleri, telefon numaraları, kart numaraları ve
  IBAN'lar model metni görmeden önce maskelenir. Loglarda talep içeriği değil,
  yalnızca kimlikler ve hata sınıfı adları bulunur.

| Komut | Ne yapar |
|---|---|
| `effortlens migrate` | Tabloları oluşturur ya da günceller |
| `effortlens serve` | Webhook API ve web arayüzü (Slack HTTP modu ayarlıysa `/slack/events` de) |
| `effortlens worker` | Durdurulana kadar kuyruğu işler |
| `effortlens slack` | Slack buton tıklamalarını Socket Mode üzerinden dinler |
| `effortlens demo` | Örnek talepleri baştan sona puanlar |
| `effortlens backtest` | Etiketli bir veri kümesini puanlar; precision, recall ve diğerlerini raporlar |

Hepsi `--config path/to/config.yaml` alır; başlamak için `config.example.yaml`
dosyasını kopyalayın. Gizli bilgiler ortam değişkenlerinden ya da `.env`
dosyasından gelir, asla config dosyasından gelmez.

## Ölçülen sonuçlar

Claude Sonnet 5.5, prompt v1, 303 sentetik talep, her biri 3 çalıştırma
([tam rapor](docs/eval-report.md), İngilizce):

| Ölçüt | Hedef | Ölçülen |
|---|---:|---:|
| Recall (yüksek efor) | >= %85 | **%75.0** |
| Precision (yüksek efor) | >= %70 | %100.0 |
| Kategori doğruluğu | >= %90 | **%82.8** |
| Spearman (CES ile altın etiket) | >= 0.60 | 0.83 |
| Tutarlılık (ortalama CES aralığı) | <= 0.50 | 0.01 |
| Belirsizlik oranı | <= %15 | %5.0 |
| Talep başına maliyet | | $0.002 |

İki hedef tutturulamadı. Her uyarı doğruydu, ancak yüksek eforlu taleplerin
dörtte biri kaçırıldı: konusu farklı kelimelerle yazılmış kısa tekrar
başvuruları, iğneleyici dil ve işi durmuş olsa da hâlâ nakit ödeme alabilen
kibar müşteriler. Rapor her birini açıklıyor.

Veri kümesi `scripts/generate_demo.py` ile üretilir ve insanlar tarafından
değil, senaryo şablonlarından etiketlenir. Bu bir gerileme kontrolüdür, sizin
talepleriniz için bir söz değildir. Uyarılara güvenmeden önce kendi etiketli
verinizle `effortlens backtest` çalıştırın; nasıl yapılacağı
[docs/evaluation.md](docs/evaluation.md) dosyasında anlatılıyor.

## Bilinen sınırlar

- **Zendesk yalnızca taklit testlerle doğrulandı.** Beş API varsayımı
  [docs/zendesk.md](docs/zendesk.md) dosyasında listeleniyor ve hâlâ gerçek
  bir hesapla doğrulanması gerekiyor.
- **Tekrar tespiti kelime örtüşmesine dayanır.** Farklı kelimelerle yazılmış
  konular ("Payout missing" ile "Payout not received") aynı konu olarak
  tanınmaz.
- **En az bir kez işleme.** Puanladıktan sonra ama işi kapatmadan önce çöken
  bir worker aynı olay için ikinci bir karar üretebilir. Slack gönderimi
  başarılı olup sonraki bir adım başarısız olursa yeniden deneme ikinci bir
  uyarı gönderebilir.
- **Kişisel veri maskeleme regex tabanlıdır.** Kart numaraları Luhn kontrolü
  olmadan biçimlerine göre eşleşir (bazı yanlış pozitifler olur); küçük harfli
  IBAN'lar ve isimler maskelenmez.
- **Aksan katlama**, konu karşılaştırmasında "odeme" ile "ödeme"yi eşleştirir;
  yalnızca aksanla ayrılan kelimeleri de birleştirebilir.
- **OpenAI maliyeti** hesaplanmaz (`cost_usd` boş kalır); Anthropic maliyeti
  hesaplanır.
- **Web arayüzü yenidir.** Giriş yalnızca Slack ile yapılır (yerel kullanım
  için dev login de vardır); parola ile giriş yoktur.

## Belgeler

Belgeler İngilizcedir.

- [Puan formülü ve sinyaller](docs/scoring.md)
- [Web arayüzü](docs/web-ui.md) · [Slack kurulumu](docs/slack.md) · [Zendesk kurulumu](docs/zendesk.md)
- [Değerlendirme](docs/evaluation.md) · [v0.1.0 sonuçları](docs/eval-report.md)
- [Promptlar](docs/prompts.md) · [Laya bağdaştırıcısı](docs/laya.md)
- [Katkı](CONTRIBUTING.md) · [Güvenlik](SECURITY.md) · [Değişiklik günlüğü](CHANGELOG.md)

Tanıtım videosu `web/scripts/record-tour.mjs` ile kaydedilir.

## Lisans

[MIT](LICENSE)
