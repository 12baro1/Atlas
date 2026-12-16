# Seyir · yüksek isabetli vadeli işlem araştırması

## Deneyden önce konulan sınırlar

Net kâr eden işlemlerin oranı en az %60 olacak. Sıfır sonuç da paydada. Ücret ve kayma ikiye katlandığında toplam net R pozitif, normal net kâr faktörü en az 1,20 olacak. En büyük tek kazancı çıkarınca da net sonuç pozitif olmalı. Kâr faktörü pozitif net sonuçlar toplamının mutlak negatif net sonuçlar toplamına oranıdır. Her kontrol kümesinde en az 60 işlem ve iki ayrı pozitif takvim yılı gerekir. Yıllar ayrı raporlanır. İşlem sayısı ile sermaye getirisi birbirine karıştırılmaz.

- Geliştirme kümesi, önceki Ritim deneyinin 10 Binance USDT sürekli vadeli kontratı, 2021–2024.
- Zaman kontrolü aynı kontratların 2025 ve 1 Ocak – 15 Aralık 2026 dönemi. Bu piyasalar başka deneylerde kullanıldı.
- Yeni sembol kontrolü BNB, TRX, DOT, ATOM, ETC, XLM, UNI ve AAVE, 1 Ocak 2023 – 15 Aralık 2026. Bu kümenin getirilerine aday sabitlenmeden bakılmayacak. Farklı sembollerde aynı günler ortak piyasa şoklarını paylaşabilir. Sabit evren seçim yanlılığı içerir.
- Sadece geliştirme kümesinde yeni fikirler araştırılabilir. Adayın kuralları kontrollerden önce kaydedilir. Her iki kontrolü geçmeden olumlu bir sonuç ilan edilmez. Sonradan kural değişirse yeni doğrulama verisi gerekir.

Bir yön için her işlemde %0,055 komisyon ve %0,05 makas ile kayma payı alınır. Stres testinde bunlar ikiye katlanır. Fonlama ayrı hesaplanır. R ilk stop mesafesidir. Her iki seviyeye aynı mumda değerse önce stop sayılır. Yeni sinyal geçmişte kapanmış veriden üretilir. Geçmiş sonuçlar canlı işleme yetki vermez.

## Sabitlenen aday · derin düşüşte toparlanma

İlk araştırmada beş sembolde hızlı dönüşleri inceledik. 324 yön, zaman aralığı, eşik, fitil, eğilim ve çıkış birleşimi tarandı. Bazı yüksek isabetli örnekler çift giderde zarar etti. Ardından 10 sembolde derin harekete önceden seviye belirleyen iki yönü, beş derinliği ve iki gecikmeyi karşılaştırdık. Long tarafındaki beş ve altı ATR çevresinde stop ve hedef hassasiyetini ölçtük. Bu çoklu denemeler geliştirme sonuçlarını iyimser kılabilir.

Seçim gerekçesi 2021–2024 yıllarının her birinde pozitif net R, en iyi üç giriş günü çıkarıldığında da pozitif sonuç, tam mum gecikmesi ve 150 üstü işlem. Geçmişte en yüksek görünen oran tek başına seçim nedeni olmadı.

1. Her 4 saatlik UTC dilimi için önceki tam mumu bekleme süresi olarak ayır. Ondan önceki kapanış referanstır. O kapanışla biten son 20 gerçek aralığın aritmetik ortalamasını (ATR) al. Başlangıçta bir sembolde en fazla bir açık kayıt tutulur.
2. Bir sonraki dört saatlik pencerede fiyat referanstan 6 ATR aşağıdaki seviyenin **altına** inerse long dolum varsay. Yalnızca dokunursa atla. Önceki pencerede olup bitene göre kural değiştirme. Daha düşük açılışta bile limit fiyatından maliyetlendir. Stop fiyatı sıfır veya altına iniyorsa baştan ele.
3. Stop girişten 6 ATR aşağıda, hedef referansa dönüşün yarısında. Giriş mumunda stop geçerli, hedef geçersiz. Sonrasında hem stop hem hedef görülürse stop öncelikli. Açılış stopun altındaysa daha düşük açılış kullanılır. En geç giriş dahil altıncı mumun kapanışında çık. Sabit test bitimine altı mumdan az kalmışsa yeni deneme başlatma.
4. Fonlamada yalnızca long aleyhine olan geçmiş oranları kullan. Giriş ve çıkış mumları dahil her mumun sonuna kadar olan kesintiyi mum kapanışıyla yaklaşık hesapla. Lehte ödemeleri dışarıda bırak. 2022 SOL kısa fonlama aralıklarını da dahil et.
5. Tek bir R tutarını her sembol için eşit say. Aynı anda birden fazla coin risk taşıyabilir. En büyük düşüşü aynı dört saatlik dilimde kapananları birlikte toplayarak hesapla. Giriş günü yoğunlaşmasını ve en iyi üç giriş günü olmadan sonucu ayrıca göster. Fiyat boşluğu hassasiyeti için stopların ilgili mumun en düşük fiyatından çıktığı ayrı bir uç senaryo göster. Bu, gerçek dolum tahmini değildir.

Geliştirme ve kontroller ayrı başlatılır. Sembol evrenleri, kontrol tarihleri, ana aday ve başarı eşiği sonuçlar görüldükten sonra değiştirilmeyecek.

## İkinci hipotez · dakikalık geri alış teyidi

İlk kurallar zaman kontrolünden geçmedi. 10 Ekim 2025'te tek bir giriş gününde ilk grupta −6,64R, ek sembollerde −5,39R oluştu. İlk iki kontrol artık ikinci hipotez için geliştirme verisidir. Aşağıdaki ek test yeni 10 sözleşmede sonuçlara bakmadan sabitlenir. Başarı eşiği değişmez. Tek bir yeni kontrolü geçmek de ileri doğrulamanın yerini tutmaz.

- Yeni grup, Binance USDT sürekli vadeli NEAR, FIL, SAND, AXS, GALA, CRV, ALGO, HBAR, RUNE ve ICP. 1 Ocak 2023 – 15 Aralık 2026 UTC. İşlem sayısına veya kazanma oranına göre sembol eklenmez veya çıkarılmaz.
- İlk sürümün pencerelerini aynı takvimde gölge kayıt olarak izlemeye devam et. Her pencere için **ilk** aşağı geçişi bir dakikalık dilimlerle bul. Aynı dört saat içinde bir dakikalık mum limitin üstünde kapanırsa bir tam dakika daha bekle. Sadece bir sonraki açılış limit ile limit artı ilk risk mesafesinin %10'u arasında kalırsa giriş varsay. Bu tek denemeden sonra daha iyi fiyat arama. Öncesinde ilk stop veya seviye geri alındıktan sonra hedef görülmüşse, zaman aşılırsa veya aynı sembolde önceki pozisyon sürüyorsa pas geç.
- İlk stop ve hedefi koru. 1R yeni giriş ile ilk stop arasındaki farktır. Girişten itibaren ilk temasları dakika bazında işle. Dakikada iki temas varsa stop önce gelir. En geç ilk pencerenin başlangıcından 24 saat sonra çık. Fonlama için girişten sonraki sınırları ilgili dakika kapanışlarından hesapla. Lehte ödemeleri yine yok say. Yalnızca gözlem. Mumlar emir defteri sırasını veya gerçek kaymayı göstermez.
- Dakika verisi ilk dört saatin OHLC verisi ile tutarlı olmalı. Boş, eksik, mükerrer ya da zaman dışı veride dur. Gelecekteki işlemleri sıraya koymak için önceki gölge işlemin kapandığı zamandan önce yeni fırsat aranmaz. Teyitli işlem daha uzun sürerse onun kapanışı da beklenir. Kontrol grubunda hem ilk sürümü hem teyitli sürümü yayımla.

## Ek doğrulama planı

Teyitli kural yeni 10 sembolde 32 işlem üretti. Yeni sembol testinde tek başına 60 işlem hedefi için aşağıdaki 24 sözleşmeyi ayrıca değerlendiriyoruz. Süre, kural, zamanlama, risk ve masraf modeli değişmez. Bu grubun sonucu önceki testten ayrı hesaplanacak. İyi sonuç çıkana kadar sembol değiştirilmez.

1000SHIB, ZEC, DASH, XTZ, COMP, SNX, KSM, ZIL, IOTA, THETA, EGLD, MANA, CHZ, LDO, APE, OP, AR, FET, GRT, IMX, STX, SUSHI, 1INCH, DYDX. Bir kontrat için tam dönem bulunamazsa sebebi ve eksik kapsam açıklanır. Geçerli veri bulunmayan kontratın yerine başka kontrat konulmaz. Aynı takvimde yeni semboller bağımsız zaman testi olmaz.

## Atlas'ta kullanım

Python 3.10 veya daha yenisiyle depo kökünde çalıştırın.

```bash
python3 -m pusula.seyir --export seyir.json
python3 -m pusula.seyir --forward --export seyir-ileri.json
```

İlk komut, geçmiş deneyi ve işlem defterini üretir. İlk çalıştırma yüzlerce halka açık Binance isteği gerektirir ve birkaç dakika sürebilir. Veriler varsayılan olarak `~/.cache/pusula` dizinine kaydedilir. `--cache` ile farklı dizin seçilebilir. Yalnız dört saatlik koşu için `--base-only`, yalnız ilk 28 sözleşme için `--initial` kullanın.

İkinci komut, yalnızca 17 Aralık 2026 UTC itibarıyla başlayan yeni dönemi ölçer. Önceki dört gün göstergeleri hazırlamak içindir. İlk tam gün 18 Aralık 2026 saat 03.05 TSİ'de hesaplanabilir. Gün içinde çağrıldığında son tamamlanmış UTC gününe kadar verileri kullanır. Otomatik zamanlayıcı kurmaz. Geçmiş deneydeki gibi 24 saatlik penceresi tamamlanmayan girişleri rapora katmaz. Yeterli veri yoksa sonuç dosyası oluşturmaz. Her iki komut da analizle sınırlıdır.

FET fiyatları 17 Ocak 2023, STX fiyatları 21 Şubat 2023 itibarıyla mevcut olduğundan ek doğrulama 22 sözleşme ile yapıldı. İleri test aynı sabit 50 sözleşmededir. Bir sözleşmenin fiyatı veya zorunlu fonlaması eksikse çalışma durur. Sekiz saatlik ana takvime ek olarak saatlik ve ara fonlamalar saklanır. Sıfır hacimli dakikada önceki kapanıştan farklı fiyat kabul edilmez ve dolum yapılmaz.

## Sınırlar

Toplam R her işleme aynı başlangıç riski verildiğinde kapanan sonuçların toplamıdır. Hesap bakiyesi, kaldıraç, teminat, tasfiye, birikimli yeniden yatırım, asgari kontrat ve emir defteri derinliği modellenmedi. Aynı anda çok sayıda pozisyonun kaybetmesi mümkündür. En büyük düşüş, aynı anda kapanan işlemler birlikte sayılarak kapanışlar arasında ölçülür. Gün içi kayıplar daha büyük olabilir. Teyitli ve doğrudan sürümlerde farklı zaman çözünürlüğü ve giriş kuralları kullanıldığı için sonuç farkının tümünü teyide bağlayamayız.

## Ölçülen sonuçlar

Her satır ayrı bir deneydir. İlk 10 kontratın zaman kontrolü ve ek 8 kontratın sonuçları teyit fikrini geliştirirken görüldü. Teyit sonrasında yeni 10 ve ek doğrulamadaki 22 kontrat ayrı değerlendirildi. Bu iki grup aynı piyasa tarihlerini kullandı.

| Teyitli grup | İşlem | Giriş günü | Kazanma | Net R | Çift gider R | Kâr faktörü | Düşüş R | En iyi üç gün hariç R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| İlk 10, 2021–2024 | 50 | 26 | %66,0 | +1,51 | +0,58 | 1,20 | 2,23 | −1,31 |
| İlk 10, 2025–2026 | 22 | 8 | %59,1 | −0,26 | −0,60 | 0,94 | 3,49 | −3,74 |
| Ek 8, 2023–2026 | 29 | 21 | %69,0 | +3,33 | +2,68 | 1,91 | 1,54 | +0,39 |
| Yeni 10, 2023–2026 | 32 | 16 | %75,0 | +3,84 | +3,43 | 2,12 | 1,67 | −0,15 |
| Ek doğrulama 22, 2023–2026 | 79 | 24 | %62,0 | +3,46 | +2,30 | 1,42 | 3,38 | −2,17 |

Son 22 sözleşme tek başına sayısal eşikleri geçti. 49 kazanç, 30 kayıp, işlem başına ortalama +0,044R. Yıllık net R sırasıyla +1,83, +0,78, +2,16 ve −1,31. Bu grupta doğrudan giriş 314 işlemde %61,8 isabet, +8,37R ve 25,41R düşüş üretti. Dakikalık teyit toplam neti ve düşüşü birlikte azalttı. Kârın az sayıda güne bağımlı kalması ve son yılın zararda olması nedeniyle yalnız araştırma amaçlıdır.

İki yeni grubun teyitli defterleri birlikte incelendiğinde 111 işlem 28 ayrı güne dağıldı. 73 kazanç, %65,8 isabet ve +7,30R görüldü. En iyi üç giriş günü olmadan −1,84R kaldı. Grupların sonuçları birbirinden bağımsız kabul edilmemeli.

Dakika verisi denetiminde 817 adayın her birinin ilk dört saatlik OHLC değerleri eşleşti. Girişten sonraki diğer dilimlerin ek denetiminde 10 Kasım 2023 12.00 UTC diliminde 18 sembolde dört saatlik kapanış ile son dakika kapanışı farklıydı. İlgili doğrudan girişler o tarihte saat 00.00 UTC itibarıyla zaten kapanmıştı. İlgili pencerelerde teyitli giriş yoktu.

Bu 18 kapanış, dakika kayıtlarından gelen değerlerle değiştirilerek ilgili sembollerde doğrudan giriş deneyi tekrarlandı. Üretilen işlem defterleri değişmedi.
