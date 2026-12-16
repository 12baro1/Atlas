# Pusula deney planı

Bağımsız USDT sürekli vadeli kontrat araştırması. Gate BTC, ETH, SOL, XRP, ADA, DOGE, LINK, AVAX, LTC, BCH. Evren baştan sabit. Hayatta kalma yanlılığı olabilir. Yeni listelemeler ve likit olmayan küçük kontratlar bu deneye dahil değil.

Her dört saatte aynı anda kapanmış 10 mum serisine bak. Son 20 mumun gerçek aralığının aritmetik ortalaması ATR. Karar mumundan sonra bir tam mum bekle. Fiyat 1 ATR'den fazla uzaklaştıysa geç. Aksi halde sonraki açılıştan simüle et. Bir seferde tek pozisyon. LONG ve SHORT simetrik.

- Öncü. Hem son gün hem son hafta en az 6 kontrat aynı yönde. Haftalık getirisi o yönde olan, önceki üç mumda 20 mumluk ortalamaya geri dönmüş ve şimdi üç mumluk sınırı kıran en güçlü kontratı haftalık hareket / ATR ile seç. İlk stop 2 ATR. En iyi kapanıştan 3 giriş ATR'si takip et. En çok 30 mum.
- Sapma. En fazla 6 ve en az 4 kontrat son günde yükselmiş. Günlük getirisi piyasa medyanından en az 2,5 ATR ayrışmış, son mumda geri dönüş başlamış ve kapanış geri dönüş tarafındaki son üçte birlik bölümde. En büyük sapmayı ters yönde izle. Stop 1,5 ATR. Sapmanın yarısı geri alındığında çık. En çok 9 mum.
- Yayılım. Son haftada en az 7 kontrat aynı yönde. 60 mumluk sınırın dışında kapananlar arasından o yönde haftalık hareket / ATR değeri en yüksek olanı seç. Stop 2 ATR ve ardından 18 mumluk ters kanal. En çok 60 mum.

İlk risk birimi R, giriş ile ilk stop arasındaki fiyat farkıdır. Her bacakta %0,055 komisyon ve %0,05 toplam spread ve kayma varsay. Stopu aşan açılışlarda açılış fiyatı geçerli. Aynı mumda stop önce gelir. Takip stopu ancak sonraki mumda uygulanır. Her yarıyılın sonunda açık pozisyonu son kapanışta tasfiye et. Sonuçlar bileşik getiri içermez.

Geliştirme dönemi 1 Ocak 2024 – 30 Haziran 2026, beş ayrı yarıyıl. Sekiz saatte bir tahmini %0,01 fonlama gideri. Yarıyıl başına işlem başına net R medyanı en yüksek modeli seç. Eşitlikte toplam net R. Her dönemde en az 5 kapanış, toplamda en az 50 işlem, en az 3 pozitif yarıyıl ve iki kat komisyon ve kaymada toplam pozitif sonuç iste. Hiçbiri geçmezse en yüksek medyanlı model yalnızca tanı amaçlı gösterilir.

Son kontrol 1 Temmuz – 15 Aralık 2026 UTC dahil. Önceki Atlas çalışması son iki haftanın üç kontratını farklı kurallarla inceledi. Bu yüzden bu dönem tamamen kör bir deney sayılmaz. Gerçek fonlama kesintilerini yaklaşık kapanış değeriyle uygula, alacakları sayma. Çıkış mumu içinde olay sırası belirsizse gideri dahil et. Aynı kurallarla tek sefer değerlendir. Sonuç yetersizse parametreleri bu veriye uydurma. Son kontrolde en az 30 işlem ve hem normal hem iki kat işlem maliyetinde pozitif net R olmadan modeli ileriye dönük deneme için seçme.

## İkinci deney — Denge

İlk üç model geliştirme eşiğini geçemedi. Öncü 224 işlemde +5,09R, iki kat giderde −6,83R. Sapma 14 işlemde −7,42R. Yayılım 147 işlemde −5,31R. İlk protokoldeki seçim ve son kontrol değişmedi. Son dönem değerlendirilmeden önce kaydedilen bu ek hipotez keşif amaçlıdır.

BTC son 7 günde diğer 9 kontratın en az 7’sini geride bıraktıysa bir tam 4 saatlik mum bekle. Koşul sürüyorsa eşit nominal tutarla BTC LONG ve 9 kontratın eşit ağırlıklı sepeti SHORT. Miktarları girişte sabitle. Üstünlük 3 veya altına inince ya da fark kapanışta −%4'e ulaşınca sonraki açılışta kapat. En fazla 42 mum (7 gün). Yeni karar için çıkıştan sonra en az bir kapalı mum bekle. R tek tarafın nominal değerinin %4'ü, kesin zarar sınırı yok. Her bacakta iki yönde maliyet, iki taraf için ayrı fonlama. Sistemin piyasa riski sıfırlanmaz. Aynı yarıyıllar, maliyet ve geçiş koşulları uygulanır. Son testten sonra yeni model seçilmez.
