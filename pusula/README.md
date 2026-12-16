# Pusula

Pusula, 10 Gate USDT sürekli vadeli kontratını dört saatlik kapanışlarda karşılaştıran bağımsız araştırma aracıdır. Atlas'ın tarayıcısını, sinyal kurallarını, Telegram servisini ve hesaplarını kullanmaz. Yalnızca herkese açık fiyatları okur. Python 3.10 veya üstü yeterli.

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
