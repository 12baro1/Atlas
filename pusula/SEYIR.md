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

- Yeni grup, Binance USDT sürekli vadeli NEAR, FIL, SAND, AXS, GALA, CRV, ALGO, HBAR, RUNE ve ICP. 1 Ocak 2023 – 15 Aralık 2026 UTC. İşlem sayısı kazanma oranına göre sembol eklenmez veya çıkarılmaz.
- İlk sürümün pencerelerini aynı takvimde gölge kayıt olarak izlemeye devam et. Her pencere için **ilk** aşağı geçişi bir dakikalık dilimlerle bul. Aynı dört saat içinde bir dakikalık mum limitin üstünde kapanırsa bir tam dakika daha bekle. Sadece bir sonraki açılış limit ile limit artı ilk risk mesafesinin %10'u arasında kalırsa giriş varsay. Bu tek denemeden sonra daha iyi fiyat arama. Öncesinde ilk stop veya seviye geri alındıktan sonra hedef görülmüşse, zaman aşılırsa veya aynı sembolde önceki pozisyon sürüyorsa pas geç.
- İlk stop ve hedefi koru. 1R yeni giriş ile ilk stop arasındaki farktır. Girişten itibaren ilk temasları dakika bazında işle. Dakikada iki temas varsa stop önce gelir. En geç ilk pencerenin başlangıcından 24 saat sonra çık. Fonlama için girişten sonraki sınırları ilgili dakika kapanışlarından hesapla. Lehte ödemeleri yine yok say. Yalnızca gözlem. Mumlar emir defteri sırasını veya gerçek kaymayı göstermez.
- Dakika verisi ilk dört saatin OHLC verisi ile tutarlı olmalı. Boş, eksik, mükerrer ya da zaman dışı veride dur. Gelecekteki işlemleri sıraya koymak için önceki gölge işlemin kapandığı zamandan önce yeni fırsat aranmaz. Teyitli işlem daha uzun sürerse onun kapanışı da beklenir. Kontrol grubunda hem ilk sürümü hem teyitli sürümü yayımla.

## Ek doğrulama planı

Teyitli kural yeni 10 sembolde 32 işlem üretti. Yeni sembol testinde tek başına 60 işlem hedefi için aşağıdaki 24 sözleşmeyi ayrıca değerlendiriyoruz. Süre, kural, zamanlama, risk ve masraf modeli değişmez. Bu grubun sonucu önceki testten ayrı hesaplanacak. İyi sonuç çıkana kadar sembol değiştirilmez.

1000SHIB, ZEC, DASH, XTZ, COMP, SNX, KSM, ZIL, IOTA, THETA, EGLD, MANA, CHZ, LDO, APE, OP, AR, FET, GRT, IMX, STX, SUSHI, 1INCH, DYDX. Bir kontrat için tam dönem bulunamazsa sebebi ve eksik kapsam açıklanır. Geçerli veri bulunmayan kontratın yerine başka kontrat konulmaz. Aynı takvimde yeni semboller bağımsız zaman testi olmaz.
