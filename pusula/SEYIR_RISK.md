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

## Çalıştırma

Atlas kök dizininde Python 3.10 veya daha yenisiyle çalışır. Emir göndermez. Borsa anahtarı kullanmaz.

```bash
python3 -m pusula.seyir_risk --export kontrol.json
python3 -m pusula.seyir_risk --development --export gelistirme.json
python3 -m pusula.seyir_risk --forward --export ileri.json
```

İlk komut 26 yeni kontratı, ikincisi 50 geliştirme kontratını çalıştırır. Üçüncü komut aynı 26 kontrat için 17 Aralık 2026 UTC'den başlayıp son tam UTC gününe kadar yeni gözlemleri ölçer. İlk tam gün 18 Aralık 2026 saat 03.05 TSİ itibarıyla ölçülebilir. Kendiliğinden zamanlanmaz. İlk indirme çok sayıda fiyat ve fonlama isteği gerektirebilir. Veriler `~/.cache/pusula` dizininde saklanır. Ayrı bir kopya için `--cache` kullanın.

JSON çıktısındaki `decisions` bölümünde giriş dakikası, coin, son bir saatte kaç ayrı sembolde teyit görüldüğü ve ayrılan risk yer alır. SOLO tekil teyit, FULL tükenmiş bütçe, SHARED paylaşılan son bakiye, OK tam 1R ayrılan karar anlamındadır. `cases` bölümünde her karşılaştırmanın özeti ve işlem defteri vardır. Seyir ile dört saatlik çıkış aynı işlem listesini kullanır. Ortak riskte ve gecikmeli girişte işlem sayısı ve toplam kullanılan risk değişebilir. Gecikmeli senaryoda da ilk risk rezervasyonu 24 saat boyunca tutulur.

- Bir işlemdeki 1R, o işlemdeki ilk stop mesafesine göre sabitlenen parasal risk birimidir. Paylaştırma varsa sonuçlar ve giderler `size` ile çarpılmıştır. Getiri bir hesap yüzdesi değildir. Aynı dakika görülen açılışlardan gecikmesiz dolum varsayımı iyimser olabilir.
- `dd` yalnızca kapanışlarda biriken net sonucun düşüşüdür. `marked_dd` her dakika sonunda açık pozisyonları son fiyatla değerler, o ana dek hesaplanan aleyhte fonlamayı ve olası çıkış maliyetini düşer. Aynı anda gerçekleşen hareketler birlikte toplanır. Dakika içindeki en kötü fiyat ve teminat tasfiyesi ölçülmez.
- `peak_risk` aynı anda açık olan ilk stop risklerinin en büyük toplamıdır. `allocated` tüm dönemdeki girişlere ayrılan risklerin toplamıdır. `net_per_risk` toplam net sonucun toplam ayrılan riske oranıdır. Aradaki nakit ve teminat ihtiyacı modellenmez.
- `without_top_days` işlemleri UTC giriş gününe göre gruplar ve en iyi üç günün katkısını çıkarır. Takvim sıfırdan oynatılmaz. Üç gün hariç sonuç sıfır veya negatifse yeni eşik geçilmez.

## Sonuç · önceki girişler ve yeni kontroller

26 kontratın tamamı test edildi. 380 dört saatlik adayın 79'unda ilk Seyir teyidi bulundu. Ortak risk kuralı bunların 24'ünü aynı saat içinde başka teyit olmadığı için, birini risk sınırı nedeniyle elemiştir.

| Yeni 26 sembol | İşlem | Gün | İsabet | Net R | Çift gider R | Açıklar dahil düşüş R | En iyi üç gün hariç R |
|---|---:|---:|---:|---:|---:|---:|---:|
| Önceki Seyir | 79 | 29 | %63,3 | +2,78 | +1,73 | 5,85 | −2,74 |
| Sadece 4 saat sınırı | 79 | 29 | %69,6 | +2,07 | +1,02 | 6,35 | −2,76 |
| Ortak risk | 54 | 11 | %75,9 | +2,06 | +1,38 | 5,06 | −2,49 |
| Ortak risk ve bir dakika gecikme | 20 | 9 | %75,0 | +1,20 | +0,96 | 1,94 | −0,27 |

Ortak risk kuralında 41 kazanç ve 13 kayıp var. Ortalama kazanç 0,18R ve ortalama kayıp 0,41R. Kâr faktörü 1,39. 2023, 2024, 2025 ve 2026 için giriş yılına göre sırasıyla +0,13R, +3,15R, −1,84R ve +0,63R ölçüldü. 2026 dönemi 15 Aralık dahil. Kapanan işlemlere göre en büyük düşüş 3,43R. Eşzamanlı ilk stop riski önceki sürümde 12R iken bu sürümde 11R oldu.

Geliştirmedeki 50 kontratta 134 işlemden 107'si kazandı. İsabet %79,9, net +11,50R ve en iyi üç gün hariç +2,62R oldu. Bu değerler seçimde kullanıldı. Kontrol grubunda daha yüksek isabetle birlikte daha düşük toplam net kazanç gözlendi. 60 işlem ve ilk üç gün hariç pozitif sonuç eşikleri geçilemedi. Canlı sinyal kuralları değişmedi.
