# Atlas vadeli · saatlik toparlanma

## Kontrol öncesinde sabitlenen kural

Geliştirme aralığı 1 Ocak 2022 – 31 Aralık 2024 UTC. BTC, ETH, SOL, XRP, ADA, DOGE, LINK, AVAX, LTC, BCH. İlk sıralamada 6, 24, 72 saat, %6, %10, %15 eşik, iki yön, son mumun yönüne bağlı üç seçenek ve üç hedef/stop birleşimi denendi. 162 denemede sekiz saatte bir %0,01 fonlama gideri tahmin edildi. En az 60 işlem, en az %60 isabet, en az 1,20 kâr faktörü, çift giderde ve en iyi üç işlemi çıkarınca pozitif sonuç arandı. Kalanlar içinde en kötü yıl net R değeri en yüksek olan seçildi. Geliştirme sonuçları seçim yanlılığı taşır.

1. On seride de son 73 saat kesintisiz olmalı. Her saat başında kapanmış mumlarla son 24 saatlik kapanış farkını hesapla. En çok düşen tek kontrata bak. Eşitlikte yukarıdaki sıra geçerli. En az %10 düşüşte yalnız LONG planı oluştur.
2. Fark D = 24 saat önceki kapanış − son kapanış C. Bir tam saat bekle. Sonraki saat açılışı C ± 0,20D aralığındaysa açılıştan simüle et. Aralık dışında geç. Ara saatin fitili giriş oluşturmaz. Stop C − D, tek hedef C + 0,5D. Stop pozitif olmalı.
3. Stop temasında çık. Açılış stopun altındaysa açık fiyattan çık. Hedefi yalnız fiyat üzerine geçerse gerçekleşmiş say. Aynı mumda ikisi görülürse stop önce. Giriş dahil 48. saatin sonunda kalan pozisyonu kapat. Bir defada bir plan, kapanışın kaydedildiği anda yeni karar yok. UTC ayı sona ermeden bekleme ve 48 saatlik süre sığmalı.
4. Ücret %0,055 ve toplam makas ile kayma %0,05 her bacakta. Stres senaryosunda tüm bu oranlar iki kat. Gerçekleşen olumsuz fonlama oranlarını saat başlangıç fiyatıyla hesapla. Giriş saatini dahil et, çıkış mumundan sonraki ödemeyi sayma. Lehte fonlama geliri eklenmez.
5. Kontrol 1 Ocak 2025 – 30 Kasım 2026. Aynı on kontrat ve ayrıca BNB, TRX, DOT, ATOM, ETC, XLM, UNI, AAVE, FIL, NEAR ayrı test edilir. Dönemlerin bazıları önceki Atlas araştırmalarıyla ortaktır. Bu ileriye dönük canlı doğrulama değildir. Sabit evren hayatta kalma yanlılığı içerir.
6. İki kontrolde de Seyir eşiğini uygula. En az 60 kapanış, %60 isabet, kâr faktörü 1,20, iki pozitif yıl, çift giderde ve en iyi işlem hariç pozitif net sonuç. Eksik kapsamı ayrıca göster. Sonuca göre yeni parametre seçilmez.
