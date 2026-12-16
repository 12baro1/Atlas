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

## Gate vadeli kontrolü

Atlas'ın mevcut Telegram grubunda `/seyir` servis listesindeki ilk beş uygun kontratı gösterir. `/seyir BTC` yalnızca BTC'yi sorgular. Aynı bot, grup ve VPS servisi kullanılır. Ek anahtar gerekmez. Seyir ek piyasa verisini yalnızca komutla ister. Bildirim veya takip başlatmaz.

### Atlas havuzuyla birlikte kullanım

Atlas, SMC planını seçtikten sonra uygun LONG planlarına taramadaki kapanmış dört saatlik mumlardan hesapladığı Seyir eşiğini ekler. Bu bilgi havuzda saklanır. `/havuz`, `/setup BTC`, `/eniyi5` ve `/eniyi10` kartlarındaki SMC giriş farkı, planlanan girişin eşiğe göre yüzdesidir. Pozitif değer girişin eşikten yukarıda olduğunu gösterir. Bu satır dakika teyidi vermez. Mumlar eksikse, eşik hesaplanamazsa veya dört saatlik dönem biterse satır gösterilmez. Önceden kaydedilmiş planlar normal taramada yeniden doğrulandıklarında güncellenir.

`/seyir havuz` sıralamada bulunan ve servis envanterinde kalan ilk beş uygun SMC LONG planının güncel Gate verisini ayrı olarak kontrol eder. Uygun plan yoksa envanterden başka coin seçmez. Sorgu sırasında değişen veya süresi dolan planın sonucu gösterilmez. MARKET giriş kontrolü yine `/setup BTC` gibi bir komutla yapılır.

Havuz kabulü, puanlama, risk, üç veya dört hedef, SHORT planları ve emir kilidi aynen korunur. `/havuz` ve `/seyir havuz` takip başlatmaz. Mevcut `/ekle`, `/eniyi5` ve `/eniyi10` komutları uygun SMC planlarını takibe alır. Seyir tek başına havuza plan ekleyemez.

### Dakika kontrolü

Seyir sorgusu Gate USDT sürekli vadeli piyasasından 22 kapanmış dört saatlik mum alır. İlk 21 mumdan eşik hesaplar, son mum bekleme dönemidir. Güncel dört saatlik dönemde yalnızca kapanmış dakikaları inceler. Eşik altından dönüş, bekleme dakikası ve fiyat bandı birlikte gözlenirse teyit zamanını TSİ ile gösterir. Yüzde, son dakika kapanışının eşiğe göre farkıdır. Eksik ya da eski veride BEKLE döner. Teyit geçmiş bir olaydır. Bu sorgu önceki açık pozisyonları, diğer sembollerin bir saatlik teyitlerini veya ortak risk bütçesini takip etmez. Bu nedenle giriş çağrısı yapmaz.

### Arşiv deneyi

```bash
python3 -m pusula.gate_replay --export gate-seyir.json
```

Ayrı çalışan bu komut Gate'in halka açık vadeli mum API'sini ve aylık `futures_usdt/candlesticks_1m` ile `futures_usdt/funding_applies` arşivlerini kullanır. İlk çalışma çok sayıda indirme yapar. Varsayılan önbellek `~/.cache/pusula/gate` dizinidir. Dört saatlik mumlar ve dakikalık fiyat aralıkları karşılaştırılır. Tam bloklarda dört fiyat da eşleşmelidir. Arşiv ve API hacim toplamları bazı bloklarda farklıdır. Hacim büyüklüğü dolum veya likidite garantisi olarak kullanılmaz. Fiyatsız dakikalar doldurulmaz. Eksik dakika öncesinde tamamlanan çıkışlar korunur. Teyit veya çıkış belirlenemezse aday eksik sayılır ve o kontrat için pencere başlangıcından itibaren 24 saat yeni giriş engellenir. Kapsamda boşluk varsa sonuç onaylanamaz.

1 Ocak 2024 – 30 Kasım 2026 UTC. Pusula'nın sabit BTC, ETH, SOL, XRP, ADA, DOGE, LINK, AVAX, LTC ve BCH listesi kullanıldı. Önceki Binance deneylerinin tarih ve sembolleriyle örtüşür. Bu, bağımsız bir ileri test değildir. 106 adaydan 28'inde gereken dakika geçmişi eksikti. İki aday önceki pencereyle çakıştı. Eksikler diğer sembollerin eşleşmesini ve bütçeyi de etkileyebilir. Aşağıdaki sonuçlar gözlenebilen örnekle sınırlıdır. Önceki komisyon ve kayma varsayımları ile yalnızca aleyhte fonlama kullanıldı. Gerçek hesap ücretleri ve emir defteri ölçülmedi.

| Gate | İşlem | Giriş günü | İsabet | Net R | Çift gider R | En iyi üç gün hariç R |
|---|---:|---:|---:|---:|---:|---:|
| Seyir | 22 | 9 | %63,6 | +1,45 | +1,07 | −1,33 |
| 4 saat | 22 | 9 | %68,2 | +0,14 | −0,23 | −0,92 |
| Ortak risk | 13 | 4 | %76,9 | +0,71 | +0,49 | −0,19 |
| Bir dakika gecikme | 6 | 3 | %66,7 | +0,49 | +0,41 | 0,00 |

Ortak riskte 10 kazanç, 3 kayıp, işlem başına +0,055R, kâr faktörü 1,60 ve açık işlemler dahil en yüksek düşüş 1,84R ölçüldü. Bu 13 işlemin tamamı 2025'te gerçekleşti. Örneklem ve farklı yıllarda dayanıklılık koşulları sağlanmadı. Karar BEKLE.
