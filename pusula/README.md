# Pusula

Pusula, 10 Gate USDT sürekli vadeli kontratını dört saatlik kapanışlarda karşılaştıran bağımsız araştırma aracıdır. Atlas'ın tarayıcısını, sinyal kurallarını, Telegram servisini ve hesaplarını kullanmaz. Yalnızca herkese açık fiyatları okur. Python 3.10 veya üstü yeterli.

## Seyir · ortak risk karşılaştırması

[Deney planı ve sonuçlar](SEYIR_RISK.md). Yeni 26 kontratta önceki Seyir, dört saatlik çıkış, ortak risk sınırı ve bir dakika gecikme senaryolarını karşılaştırmak için `python3 -m pusula.seyir_risk --export kontrol.json` çalıştırın. Kontrol grubunda isabet artarken toplam net kazanç azaldı. Bu deney standart taramayı etkilemez.

## Seyir · düşüş sonrası toparlanma

[Deney kuralları, örneklem sınırları ve doğrulama sonuçları](SEYIR.md). Doğrudan giriş ile bir dakikalık teyidi karşılaştırmak için `python3 -m pusula.seyir --export seyir.json` çalıştırın. Yeni dönem için `python3 -m pusula.seyir --forward` kullanın. Bu deney Binance USDT sürekli vadeli verisi kullanır. Emir göndermez.

## Kullanım

Depo kökünde çalıştırın.

```bash
python3 -m pusula --scan
python3 -m pusula --export pusula-sonuc.json
```

İlk komut son kapanan dört saatlik mumdaki koşulları gösterir. Bu bir gözlem ekranıdır. Önceki pozisyonları izlemez, emir göndermez. Kapanışlar TSİ 03, 07, 11, 15, 19 ve 23 saatlerindedir. On piyasanın verisi eşzamanlı değilse bekler. İkinci komut ilk çalıştırmada Gate'ten mumları alır ve iki aşamalı deneyi yeniden üretir. Farklı bir dizine yeniden indirmek için `--cache` kullanın. JSON kaydı dönem özetlerini ve kapanan simülasyon işlemlerini içerir.

## Bulgular

**Hiçbir model geliştirme eşiğini geçmedi.** [Deney planı](PROTOCOL.md) değiştirilmeden son dönem de tanı amacıyla raporlandı. Sonuçlara göre yeniden model seçilmedi. Öncü, ek maliyetle kolayca zarara geçti. Yayılım'ın beş yarıyılın dördünde artıda kalması, tek dönemdeki büyük kaybını karşılamadı.

| Model | Geliştirme işlemi | Geliştirme net R | Son test işlemi | Son test net R | Son test düşüş R | Son test 2× maliyet net R |
|---|---:|---:|---:|---:|---:|---:|
| Öncü | 224 | +5,09 | 44 | +0,50 | 11,02 | −2,28 |
| Sapma | 14 | −7,42 | 5 | −3,11 | 3,11 | −3,51 |
| Yayılım | 147 | −5,31 | 31 | −7,22 | 10,29 | −9,10 |
| Denge | 96 | −7,60 | 17 | −2,80 | 3,86 | −4,58 |

Geliştirme 1 Ocak 2024 – 30 Haziran 2026. Son test 1 Temmuz – 15 Aralık 2026. UTC kullanıldı. 1 Kasım 2023'ten başlayan 68.460 adet 4 saatlik mum, ısınma dönemi dahil. Modeller ayrı çalışır. İşlemlerini toplamak portföy sonucu vermez.

## Veriyi ve sonuçları okuma

- Gate API v4 `/futures/usdt/candlesticks` ve `/futures/usdt/funding_rate` halka açık uçları kullanıldı. Sabit dönem için [fonlama kaydı](funding.csv) 16 Aralık 2026 tarihinde alındı. 505 satır, kontrat başına 505 oran. İlk ve son sınır dahil. Kaynak zamanları UTC sekiz saatlik dönemin ilk birkaç saniyesinde olduğundan dönem başlangıcına indirildi. Sütunlar ondalık oranlardır.
- Geliştirme döneminde fonlama sekiz saatte bir %0,01 gider olarak modellendi. Son testte sadece aleyhteki gerçek oranlar mum kapanışından hesaplandı. Çıkış mumundaki kesinti gerçekleşenden fazla olabilir. Gider stresinde fonlama sabit kaldı.
- Her yönlü işlemde R giriş ve ilk stop farkıdır. Denge için R tek bacağın başlangıç nominalinin %4'üdür. Denge kayıtlarında giriş 0, çıkış ise iki bacağın toplam brüt getirisidir. Aradaki fark, ödenen giderlerden önceki sonucu verir. Denge her iki tarafta da ücret öder.
- Düşüş kapanmış işlemlerin net R toplamından hesaplandı. Açık işlem sırasındaki kayıp daha yüksek olabilir. Fiyat boşlukları, likidite, emir sırası ve tasfiye koşulları gerçek uygulamada farklı sonuçlar doğurabilir. Girişte açılış fiyatından işlem varsayılır. Müdahale gecikmesi ayrıca modellenmedi.
- Başlangıç ve bitişler önceden tanımlıdır. Her yarıyılın sonunda kalan pozisyon son kapanıştan değerlenir. Çıkış zamanı mumun sonunu, gerçek dolum zamanı bilinmediğinde en geç olası zamanı gösterir. İki bacaklı modelde kapanış kararı sonraki açılıştan işlenir.
- Tek bir borsa ve bugünden seçilmiş sabit bir evren kullanıldı. Az sayıda işlem ve aynı piyasa rejimine bağlı sonuçlar gelecekteki performansı ölçmek için yetersizdir.

## Atlas içinde yeni deneyler

Depo kökünde aşağıdaki komutları çalıştırın. İlk çalıştırmada geçmiş fiyatlar ve oranlar internetten alınır. Varsayılan önbellek `~/.cache/pusula` dizinidir. Ayrı indirme için `--cache` ile boş bir dizin verin.

| Komut | Sınanan soru |
|---|---|
| `python3 -m pusula.ayna --play` | Coin ve tarih gizliyken hangi yöne karar verirdim? |
| `python3 -m pusula.ayna --export kararlar.json` | Aynı koşulda ters yön veya diğer dokuz kontrat daha mı iyiydi? |
| `python3 -m pusula.ritim --export ritim.json` | Haftalık portföy modeli maliyetlerden sonra ayakta kalıyor mu? |
| `python3 -m pusula.ikiz` | Gate ve Binance arasında geçmiş fonlama farkı dört emrin giderini karşılıyor mu? |

[Ayna ve İkiz yöntemleri](AYNA.md) · [Ritim kuralları](RITIM.md)

Ayna'da 166 sabit zaman penceresi var. Son dönemdeki 26 karardan 21'i giriş koşulunu karşıladı. Öncü −1,82R, ters yön −3,15R, diğer dokuz kontrat aynı yönde +2,40R. Sepet için yeni bir doğrulama gerekir. Ayna'nın ayrı zamanlama kuralı nedeniyle Pusula tablosundaki sonuçlarla doğrudan karşılaştırılamaz.

İkiz'de 23 haftada eşik hiç aşılmadı. Zorunlu haftalık değişimde tek bacak başına baz puanların toplamı fonlama +26,01, fiyat farkı +13,52, maliyet −973,33 ve net −933,80 oldu. Her haftanın başlangıç fiyatı farklıdır. Bu toplam, bileşik portföy getirisi değildir.

Ritim'de Örgü'nün 2025 neti +%4,08, çift giderde +%2,68. 2026'da 15 Aralık dahil net −%6,71, çift giderde −%8,07. Yıllar ayrı başlar. Sonuç bileşenleri başlangıç sermayesine göre gösterilir. Yedi farklı başlangıç gününü karşılaştırma, ana test sonrasında eklenen bir duyarlılık ölçümüdür. Yeni başlangıç günü seçilmez.

Binance verisi herkese açık USDT vadeli `/fapi/v1/klines` ve `/fapi/v1/fundingRate` uçlarından gelir. Fonlama kayıtlarının ilk dakikadaki zaman farkları ilgili döneme yuvarlanır. İşlem giderleri varsayımdır. Özel hesap veya emir bağlantısı bulunmaz.

## Yön · fiyat koşulları

[Gate USDT vadeli yön araştırması](YON.md) 30 kontratta 6, 24 ve 72 saat sonraki hareketleri ve işlem maliyetleriyle iki strateji adayını sınar. Her iki aday da kontrolü geçemedi. Geçmiş veri araştırması için `python -m pusula.yon --export /tmp/atlas-yon.json` çalıştırılır.
