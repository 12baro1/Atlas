# Seyir · ortak risk deneyi

Seyir'deki ilk 50 kontrat geliştirme verisidir. İlk sürüm aynı fiyat şokunda 19 eşzamanlı pozisyona kadar çıktı. Eşit işlem riski varsayımıyla 212 teyitli işlemin toplamı +11,88R, en iyi üç giriş günü çıkarılınca −3,54R idi. Hedef, yüksek net isabeti korurken tek bir düşüşte biriken riski ve birkaç güne bağımlılığı azaltmak.

## Kontrolden önce seçilen kurallar

Geliştirmede 1, 4, 8 saat ve mevcut çıkış, ara kâr alma ve stopu giriş yakınına taşıma karşılaştırıldı. Farklı risk sınırları ve son bir saatte 1, 2, 3 veya 5 ayrı coin koşulu incelendi. Dört saat ve iki coin seçimi geliştirmede altı takvim yılında da pozitif sonuç, yüksek isabet ve çift maliyette pozitif net üretti. Çoklu denemeler geliştirme sonucunu iyimser kılabilir.

1. Seyir'in dakikalık teyitli işlemlerini aynı sırayla, aynı stop ve hedefle gölge kayıt olarak izle. Erken kapanan veya reddedilen işlem, aynı sembolde yeni sinyal aranmasını hızlandırmaz.
2. Son 60 dakikada bu sembol dahil en az iki farklı teyitli sembol olmalı. İlk tekil sinyal geriye dönük alınmaz. Aynı dakika açılışları birlikte gözlenen bir grup olarak değerlendirilir. Mum içindeki sonraki fiyatlar veya işlem sonuçları seçime girmez.
3. Her girişe en fazla bir ilk stop riski (1R) ayır. Kayan 24 saatte girişlere ayrılan toplam risk 12R'yi aşamaz. Aynı dakika sinyalleri kalan hakkı eşit paylaşır. Pozisyon kapansa da hakkı ancak 24 saat sonra yenilenir. 12R bir model sınırıdır, hesap yüzdesi veya garanti edilmiş en kötü kayıp değildir.
4. Girişten 240 dakika sonra zaman çıkışı uygula. Stop ve hedef aynı dakikadaysa önce stop. Giriş ve çıkışta %0,055 komisyon ve %0,05 makas/kayma varsayımı, aleyhte gerçekleşen fonlama ve aynı işlemlerde iki kat komisyon/kayma testi geçerlidir. Durum takibinde yalnızca önceki veriler kullanılır.
5. Eşzamanlı açılışları gözleme ve dolum süresi belirsizliği için ayrıca bir tam dakika gecikmeli senaryo raporlanır. Gecikmede hedef veya stopa dokunulmuşsa, işlem yoksa ya da yeni açılış ilk fiyat bandının dışındaysa pas geçilir. Ayrılan risk iade edilmez. Bu senaryo kural seçmek için kullanılmaz.

## Ayrı kontrol

16 Aralık 2026 tarihli Binance USDT sürekli vadeli listesinde işlem gören, 1 Ekim 2022 öncesinde açılmış, ilk deneylerde değerlendirilmemiş 52 sembol içinden alfabetik sırada birinci, üçüncü ve böyle devam ederek 26 tanesi alındı. BTCDOM endeksi hariç. Sabit liste aşağıdadır.

1000LUNC, ALICE, API3, BAND, BEL, CELO, CHR, CTSI, ENJ, FLOW, GTC, INJ, IOTX, KAVA, LPT, MASK, NEO, ONE, PEOPLE, RLC, RSR, SFP, SPELL, VET, XMR, ZEN.

1 Ocak 2023 – 15 Aralık 2026 UTC. Gerekli geçmiş eksikse önce veri doğrulanır. Gerçek kapsam eksikliği ayrıca açıklanır ve yerine başka sözleşme alınmaz. Güncel listeden seçmek hayatta kalma yanlılığı oluşturur. Bu semboller farklı olsa da takvim önceki deneylerle ortaktır.

Aday tek seferde sınanır. Önceki alt sınırlar korunur. En az 60 işlem, en az %60 net isabet, 1,20 veya üzeri kâr faktörü, en az iki pozitif yıl, çift giderde ve en büyük kazanç çıkarıldığında pozitif net gerekir. Ayrıca en iyi üç giriş günü hariç sonuç da pozitif olmalıdır. Tüm sonuçlar başlangıç riskine göre ifade edilir. Hiçbir deney canlı emir iletmez.
