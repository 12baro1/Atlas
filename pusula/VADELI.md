# Atlas vadeli · saatlik toparlanma

## Kontrol öncesinde sabitlenen kural

Geliştirme aralığı 1 Ocak 2022 – 31 Aralık 2024 UTC. BTC, ETH, SOL, XRP, ADA, DOGE, LINK, AVAX, LTC, BCH. İlk sıralamada 6, 24, 72 saat, %6, %10, %15 eşik, iki yön, son mumun yönüne bağlı üç seçenek ve üç hedef/stop birleşimi denendi. 162 denemede sekiz saatte bir %0,01 fonlama gideri tahmin edildi. En az 60 işlem, en az %60 isabet, en az 1,20 kâr faktörü, çift giderde ve en iyi üç işlemi çıkarınca pozitif sonuç arandı. Kalanlar içinde en kötü yıl net R değeri en yüksek olan seçildi. Geliştirme sonuçları seçim yanlılığı taşır.

1. On seride de son 73 saat kesintisiz olmalı. Her saat başında kapanmış mumlarla son 24 saatlik kapanış farkını hesapla. En çok düşen tek kontrata bak. Eşitlikte yukarıdaki sıra geçerli. En az %10 düşüşte yalnız LONG planı oluştur.
2. Fark D = 24 saat önceki kapanış − son kapanış C. Bir tam saat bekle. Sonraki saat açılışı C ± 0,20D aralığındaysa açılıştan simüle et. Aralık dışında geç. Ara saatin fitili giriş oluşturmaz. Stop C − D, tek hedef C + 0,5D. Stop pozitif olmalı.
3. Stop temasında çık. Açılış stopun altındaysa açık fiyattan çık. Hedefi yalnız fiyat üzerine geçerse gerçekleşmiş say. Aynı mumda ikisi görülürse stop önce. Giriş dahil 48. saatin sonunda kalan pozisyonu kapat. Bir defada bir plan, kapanışın kaydedildiği anda yeni karar yok. UTC ayı sona ermeden bekleme ve 48 saatlik süre sığmalı.
4. Ücret %0,055 ve toplam makas ile kayma %0,05 her bacakta. Stres senaryosunda tüm bu oranlar iki kat. Gerçekleşen olumsuz fonlama oranlarını saat başlangıç fiyatıyla hesapla. Giriş saatini dahil et, çıkış mumundan sonraki ödemeyi sayma. Lehte fonlama geliri eklenmez.
5. Kontrol 1 Ocak 2025 – 30 Kasım 2026. Aynı on kontrat ve ayrıca BNB, TRX, DOT, ATOM, ETC, XLM, UNI, AAVE, FIL, NEAR ayrı test edilir. Dönemlerin bazıları önceki Atlas araştırmalarıyla ortaktır. Bu ileriye dönük canlı doğrulama değildir. Sabit evren hayatta kalma yanlılığı içerir.
6. İki kontrolde de Seyir eşiğini uygula. En az 60 kapanış, %60 isabet, kâr faktörü 1,20, iki pozitif yıl, çift giderde ve en iyi işlem hariç pozitif net sonuç. Eksik kapsamı ayrıca göster. Sonuca göre yeni parametre seçilmez.

## Sabit kuralla arşiv sonuçları

**Karar: ATLA.** Her iki kontrolde de kayıp var. Yeni emir, takip, havuz adayı veya Telegram sinyali üretilmez. Aşağıdaki değerler yalnız bu deneyin sonuçlarıdır.

| Dönem ve evren | Kazanan / işlem | İsabet | Net R | R / işlem | Kâr faktörü | En büyük düşüş R | Çift gider net R |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2022–2024 geliştirme | 82 / 124 | %66,1 | +6,60 | +0,053 | 1,27 | 2,81 | +4,64 |
| 2025–Kasım 2026 aynı 10 | 35 / 62 | %56,5 | −3,77 | −0,061 | 0,72 | 5,35 | −4,78 |
| 2025–Kasım 2026 ek 10 | 48 / 97 | %49,5 | −5,53 | −0,057 | 0,78 | 8,84 | −7,06 |

İlk kontrolde ortalama kazanç +0,273R, ortalama kayıp −0,494R oldu. 2025 ve 2026 bölümleri ayrı ayrı zarar etti. R, açılış fiyatı ile ilk stop arasındaki uzaklığa göre ölçülür. Düşüş kapanışlar üzerinden hesaplanır. Tasfiye, emir derinliği ve gerçek dolum sırası ölçülmedi.

Gate USDT vadeli işlem arşivindeki saatlik mumlar ve fonlama kullanıldı. Geliştirmede ADA için 2, AVAX için 3 saat, ek kontrolde ATOM için 1 saat eksik. Başlangıçta geçmişin oluşması dahil sırasıyla 435, 0 ve 73 karar atlandı. Eksik dönemler onay alamaz. Açık pozisyonda fiyatı belirsiz kalan kayıt yoktu. Model en az 8 saatte bir fonlama kaydı arar, dosyadaki daha sık kayıtları da hesaba katar. Saat içindeki gerçek ödeme fiyatı yerine saat açılışını kullanır.

Depo kökünde aşağıdaki komut ilk çalışmada herkese açık arşivi indirir. Aynı dosyalarla tekrar çevrimdışı çalışabilir. JSON çıktısındaki `controls_passed` iki kontrolün birlikte geçip geçmediğini gösterir. `trades` tüm kapanışları içerir.

```sh
python -m pusula.vadeli_replay --export /tmp/atlas-vadeli.json
```
