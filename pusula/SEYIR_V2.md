# Atlas SMC ve Seyir V2

Seyir V2, Gate USDT sürekli vadeli sözleşmelerinde mevcut SMC planını ikinci kez değerlendirir. Gölge değerlendirme ilk seçimden sonra çalışır. **Havuz sırasını, giriş fiyatını, hedefleri, stopu veya takip durumunu değiştirmez.** Gerçek emir göndermez. Eski `/seyir` komutunun LONG gözlemi bağımsız kalır.

## Kullanım

- TUI strateji raporunda ve mevcut `/setup`, `/havuz`, `/eniyi5`, `/eniyi10` yanıtlarında yeni değerlendirme en fazla aynı 15 dakikalık dönemde görünür. V2 BEKLE yalnızca deneysel filtrenin görüşüdür. Ana planın geçerlilik kontrolü aynen sürer.
- `/islemler` doğrulanmış son 5 dakikalık kapanışa göre izleme durumunu gösterir. Süresi geçmiş durum gizlenir. İlk çıkış incelemesi kayıtta korunur. Kısmi hedeflerin ve stopun yönetimi Atlas'a aittir.
- `/ogrenme` yalnızca bu sohbetin kapanan, maliyeti kaydedilmiş SMC sinyallerini karşılaştırır. Manuel kapanışlar hariçtir. V2 etiketi takibe başlarken sabitlenir. Lehte ve aleyhte hareketler gözlenen kapanışlardan hesaplanır. Mum içi en iyi fiyatı veya ulaşılabilir kârı göstermez. Sinyal maliyetleri tahminidir ve fonlama hariçtir.
- Gözlem varsayılan olarak açıktır. `ATLAS_SEYIR_V2_SHADOW=0` ile yeniden başlatmak yeni değerlendirmeyi ve gösterimi kapatır. Kayıtlar korunur. Ek servis, API anahtarı veya tarama isteği gerekmez.

## Değerlendirme

1. Mevcut SMC üreticisi CHoCH, OB/FVG, yapısal stop, likidite hedefleri, giriş tazeliği, risk ve maliyet kontrollerini uygular. V2 elenen planı geri getiremez.
2. Son 50 kapalı 4 saatlik mum rejimi belirler. Geçiş rejiminde 50 kapalı saatlik mum ikinci kontrolü sağlar. Eksik, sırasız sınırları düzeltilemeyen, boşluklu veya geçersiz seride değerlendirme BEKLE olur.
3. Seyir son 15 dakikalık mumun önceki 20 mumun tek bir ucunu süpürüp aralığa dönmesini arar. Önceki kapanış medyanından en az 1,5 ATR sapma, mum aralığının en az %60 geri alınması ve dönüş yönünde gövde gerekir. ATR olaydan önce hesaplanır. İki yönlü süpürme oy üretmez.
4. Trend yönünde geri çekilme, ters yönde ve yatayda süpürme, sıkışmada kapanışla kırılım aranır. Yüksek oynaklıkta dönüş puanı en az 8 olmalıdır. Geçişte geri dönüş, teyitli kırılım veya destekli LIMIT testi gerekir. Bekleyen LIMIT için önceki aralığın uygun yarısı ve motor desteği aranır. Emir dolumu varsayılmaz.
5. Her yönde en güçlü kanıt kullanılır. Puanlar toplanmaz. Destek farkı en az 4 olmalıdır. 0–10 ölçeği olasılık değildir. Açık pozisyon miktarındaki %5 veya daha büyük düşüş, dönüş kanıtı yoksa uyarı üretir. Bu veri tek başına tasfiye kanıtı sayılmaz.
6. Sohbete özel gölge sınır üç plandır. Açık, bekleyen ve doğrulaması süren planlar birlikte sayılır. Yöne göre düzeltilmiş korelasyon en az 0,90 ise ortak risk uyarısı çıkar. Eksik korelasyon güvenli kabul edilmez. Son 512 sembol saklanır, tek sorguda en fazla 20 aday ve 3 kayıtlı plan karşılaştırılır. Bu gösterim hesap bakiyesini ölçmez ve geçmiş testteki tek sembollü filtreye dahil değildir.
7. Zarar tarafındaki önceki 20 mumun sınırı kapanışla kırılırsa veya 1R sonrasında geri çekilme eşiği aşılırsa çıkış incelemesi kaydedilir. Geri çekilme eşiği en az 0,5R, trend dönüş düzeltmelerinde 2 ATR ve diğer durumlarda 1,25 ATR'dir. ATR giriş planının oluşturulduğu anda sabitlenir.
8. Motorlar sembol, yön, rejim, saatlik değerlendirme, giriş kuralı, emir türü, maliyet modeli, hedef sayısı ve oy yönüne göre ayrılır. Tarih sıralı iki yarının sınırını aşan eğitim işlemleri çıkarılır. Her iki yarıda en az 300 kapanış aranır. Her ikisinde de beklenti ≥0,20R, kâr faktörü ≥1,5, başarı ≥%60 ve kapanış bazlı gerileme <10R ise araştırma önerisi +0,25 olur. İki yarı da negatifse öneri −0,25 olur. Bunlar seçilmiş örneklem üzerindeki ilişkilerdir. Canlı ağırlıklara aktarılmaz.

## Geçmiş karşılaştırması

Mevcut Gate geçmişi yükleyicisiyle tek sembol için çalıştırın.

```bash
ATLAS_SEYIR_V2_SHADOW=1 ATLAS_SMC_FOUR_TARGETS=1 ATLAS_SMC_MOTOR_REQUIRE_SUPPORT=1 \
ATLAS_SMC_MOTOR_CONFLICT_WAIT=1 ATLAS_SMC_MOTOR_GRADUATED_SCORE=1 ATLAS_KILLZONE_ENABLED=0 \
python -m strategy_backtest --symbol BTC/USDT:USDT --days 30 --compare-seyir-v2
```

Komut çalıştırıldığı tarihten geriye bakar. Geçmiş fonlama ve kesintisiz 5 dakika verisi ister. Güncel kontrat fiyat adımını kullanır. Sinyal üretiminde saatlik açık pozisyon verisi bir saat geciktirilir. On senaryo ayrı pozisyon takibi kullanır. LIMIT bekleme süresi varsayılan iki saattir. Aynı geometri ikinci kez kullanılmaz. Çıkış incelemesi, simülasyonda mevcut mumun stop ve hedeflerinden sonra kalan miktarı sonraki 5 dakikalık açılıştan kapatır. Açılış boşluğu ve işlem maliyetleri hesaba katılır.

`all` kapanan işlemleri, `net_if_closed` ise açık kalanları son kapanıştan kapatma varsayımını içerir. `is` ve `oos` zamanın %70 ve %30'luk bölümleridir. Sınırı geçenler `purged` grubundadır. `--persist` ile birlikte kullanılamaz. Her senaryo farklı zamanda pozisyon boşaltabildiği için işlem sayısı değişebilir.

## 17 Aralık 2026 tarihli geliştirme kontrolü

Arşivlenmiş Gate verisiyle sabit dönemler incelendi. BTC, ETH, SOL için 1 Eylül – 30 Kasım 2026 UTC aralığında 26.208 karar anı tarandı. Önce zorunlu 4 saatlik CHoCH koşulu uygulandı. 48 seçim tekrar eden planlar dahil ham adaylardır. Dört hedef ve zorunlu motor desteği kullanıldı. Maker %0,020, taker %0,055, piyasa bacaklarında spread %0,020 ve kayma %0,030 varsayıldı. Yalnızca aleyhte tarihsel fonlama uygulandı. Tarihsel emir defteri yoktu.

| Senaryo | Kapanış | Kazanan | Kapanan net | Dönem sonu kapanış varsayımı |
|---|---:|---:|---:|---:|
| SMC | 5 | 3 | −0,8756R | +1,4189R |
| V2 giriş | 1 | 0 | −1,0218R | −1,0218R |
| V2 çıkış | 11 | 5 | −0,6107R | −0,6107R |
| V2 giriş ve çıkış | 2 | 0 | −0,1761R | −0,1761R |

SMC'de bir SOL SHORT açık kaldı. Eylül–Kasım geliştirmede kullanıldığı için bağımsız başarı kanıtı sunmaz. 12–31 Ağustos 2026 kontrolünde SMC tek kapanışta −1,1327R, çıkış deneyi −0,5127R verdi. 12 Kasım – 31 Aralık 2025 BTC ve ETH kontrolünde SMC dört kapanışta −2,9120R, çıkış deneyi beş kapanışta −1,1670R verdi. Bu son aralıkta tarihsel açık pozisyon verisi bulunmuyordu. Her iki ek kontrolde V2 giriş filtresi işlem bırakmadı. **Örneklem yetersiz. Canlı kuralları değiştirmeyi destekleyen sonuç yok.**

## İlk hedef maliyeti ve kâr koruması

Bu deneyler aynı SMC adaylarını kullanır. Önceki dört senaryo (`smc`, `entry`, `exit`, `entry_exit`) korunur. Aşağıdaki üçü bağımsız çalışır. V2 onayını şart koşmazlar.

- `quality` fiyat sırasındaki ilk hedef dolup kalan pozisyon girişte kapanırsa net sonuç pozitif mi diye bakar. Aynı fiyattaki hedeflerin payları toplanır. Giriş komisyonu, hedef komisyonu ve kalan payın piyasa maliyeti gerçek ağırlıklarla hesaplanır. Fonlama ve fiyat boşluğu bu ön hesapta bilinmez. Kontrol plan fiyatında ve simüle edilen dolumda yapılır. Bekleyen LIMIT girişten önce bir hedefe ulaşırsa deney o planı eler. Giriş ve çıkış sırası ispatlanamayan mumda dolum varsayılmaz.
- `protection` ilk kısmi dolumdan sonra en yakın hedefte veya ötesinde hacimli bir 5 dakikalık kapanış arar. Girişten itibaren lehteki hareket en fazla yarısına kadar korunur. Sinyal öncesinde ölçülen ATR’nin iki katı kadar geri çekilme payı bırakılır. Bu pay hareketi aşarsa giriş düzeyi kullanılır. Seviye fiyat adımına göre girişe doğru yuvarlanır. Stop gevşetilmez. Yeni seviye izleyen mumda yürürlüğe girer. Fiyat stopu aşarak açılırsa açılıştan hesaplanır. Bu kurallar masraflar sonrası kâr garantisi vermez.
- `quality_protection` iki deneyi birlikte uygular.

`--compare-seyir-v2` aynı raporu `double_friction` altında iki kat spread ve kaymayla da üretir. Ücret tarifesi ve fonlama serisi sabit kalır. Artan maliyet giriş filtresinin işlem kümesini değiştirebilir. `matched_exits` yalnız iki senaryoda da kapanan, aynı sembol, yön, sinyal zamanı, dolum zamanı, emir tipi, giriş ve ilk stopa sahip işlemleri eşleştirir. Fark deney eksi SMC olarak hesaplanır. `winners_cut` getirisi azalan kazançları, `losses_reversed` zarardan kâra geçenleri sayar. Eşleşmeyen kapanışlar ayrıca sayılır. Açık pozisyonlar eşleştirmeye girmez.

TUI ve mevcut Telegram özetlerinde ilk hedef tahmini görünür. Girişe taşınmış bir stop varsayımıdır. Atlas'ın o anda stop taşıyacağı anlamına gelmez. `/islemler` ekranında **Deneme stopu** geçici bir gölge seviyedir. Seviye geçildiğinde, veri akışı kesildiğinde veya kapanış eskidiğinde gösterilmez. İşlem takibi, havuz sıralaması ve canlı stop değişmez.

### Aynı sembolde yeniden giriş

`exit_smc_slots` ve `protection_smc_slots` erken çıktıktan sonra ana SMC planının gölge takibini sürdürür. Ana plan açık veya beklemedeyken sembol yeniden kullanılamaz. Yeni sinyal geldiğinde o ana ait doluluk ve daha önce kullanılmış planlar kontrol edilir. Önceki işlemin ileride kâr veya zararla biteceği karara girmez. Diğer semboller bağımsız kalır. Bu iki deney, ilk yedi sonucun incelenmesinden sonra eklendi.

## 18 Aralık 2026 tarihli Gate kontrolü

1 Haziran – 30 Kasım 2026 UTC arasında BTC, ETH ve SOL USDT sürekli vadelileri birlikte incelendi. 52.704 adet 15 dakikalık karar anı, 3.294 adet dört saatlik sembol penceresi içeriyor. Zorunlu CHoCH koşulunu geçen 469 pencerede 7.504 tam motor analizi yapıldı. Tekrarlanan seçimler yeni işlem sayılmadı. Her sembolün pozisyonu ayrı tutuldu. Bu hesap bir VPS veya hesap bakiyesi simülasyonu değildir.

- Gate `futures_usdt` arşivinin 5 dakikalık mumlarından 15 dakika serisi oluşturuldu. 27 Mayıs'taki boşluk sonrasında 432 kapalı 15 dakika mumuyla başlandı. Eksik mum doldurulmadı. Her karar yalnız o ana kadar kapanan mumları kullandı.
- Gate API üzerinden 1 saat, 4 saat, gün ve hafta serileri alındı. Tarihsel açık pozisyon miktarı, emir defteri ve gerçekleşen piyasa işlemleri bulunmuyordu. Bugünkü kontrat adımı kullanıldı. SMC dört hedef, zorunlu destek ve karşıt motor kontrolüyle çalıştı. Killzone kapalıydı.
- Maker %0,020 ve taker %0,055 alındı. Piyasa bacaklarında %0,020 spread ve %0,030 kayma uygulandı. Kontrat başına 549 fonlama kaydı incelendi. Yalnızca aleyhteki ödemeler düşüldü. 1R ilk giriş ile stop arasındaki fiyat riskidir. Düşüş kapanış sırasındaki birikimli net R üzerinden ölçüldü. Son fiyat sütunu açık işlemlerin kapatıldığı varsayımını ayrıca gösterir.

| Senaryo | Kapanan | İsabet % | Net R | R/işlem | Kâr faktörü | Azami düşüş R | Açık | Son fiyattan kapatılsa R | 2× spread ve kayma, kapanan | 2× net R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| SMC | 12 | 41,67 | −2,1184 | −0,1765 | 0,695 | 4,8570 | 1 | 0,1761 | 12 | −2,5128 |
| V2 giriş | 3 | 0,00 | −2,9753 | −0,9918 | 0,000 | 2,9753 | 0 | −2,9753 | 3 | −3,1083 |
| V2 çıkış | 19 | 42,11 | −2,4407 | −0,1285 | 0,733 | 2,9187 | 0 | −2,4407 | 19 | −3,1585 |
| V2 giriş ve çıkış | 4 | 0,00 | −2,1014 | −0,5254 | 0,000 | 2,1014 | 0 | −2,1014 | 4 | −2,2421 |
| İlk hedef filtresi | 9 | 33,33 | −1,3349 | −0,1483 | 0,781 | 4,0413 | 1 | 0,9596 | 8 | −0,2368 |
| Koruma | 17 | 52,94 | −2,3169 | −0,1363 | 0,736 | 3,8621 | 0 | −2,3169 | 17 | −2,9549 |
| Filtre ve koruma | 14 | 42,86 | −3,5101 | −0,2507 | 0,600 | 4,0078 | 0 | −3,5101 | 12 | −1,3152 |
| V2 çıkış, SMC bekleme | 13 | 53,85 | 1,1435 | 0,0880 | 1,213 | 1,6704 | 0 | 1,1435 | 13 | 0,7171 |
| Koruma, SMC bekleme | 13 | 61,54 | 0,7815 | 0,0601 | 1,144 | 1,8969 | 0 | 0,7815 | 13 | 0,3157 |

98 ham seçim incelendi. 5 dakika arşivinden hesaplanan fiyatlar API ile karşılaştırıldığında 3.294 dört saatlik mumun tamamı eşleşti. Bir saatlik mumda ve 24 günlük mumda fark vardı. Seçim yapılan 98 an, bu iki zaman dilimindeki fiyatlar arşivden yeniden hesaplanarak tekrar analiz edildi. Yön, giriş, stop, hedefler, ağırlıklar ve çıkışa esas V2 verileri değişmedi. Bu ikinci kontrol elenen tüm anları kapsamadı.

Koruma 12 ortak kapanışta 2 zararı kazanca çevirdi, 1 kazancı azalttı ve toplamı 2,3929R iyileştirdi. 8 Ağustos SOL LONG sonucu +3,6142R'den +1,7985R'ye indi. Erken çıkışın ardından yeniden açılan dört ek SOL işlemi toplam −3,0984R verdi. SMC'de açık kalan 11 Ekim SOL SHORT, korumayla +0,5070R'de kapandı. Bu farklar yüzünden sadece eşleşen işlemleri değerlendirmek yanıltıcıdır.

**Sonuçlar geliştirme verisidir.** 13 işlemde en yüksek isabet %61,54 ile yeniden girişi bekleten korumada görüldü. En yüksek kapanan neti aynı beklemeyle V2 çıkış üretti. İki yöntem de Haziran–Temmuz'daki iki işlemde eksi yazdı. Eylül–Kasım, 17 Aralık araştırmasıyla örtüşür. Açık işlemin varsayımsal getirisi gerçekleşmiş kâr değildir. Bu sonuçlar canlıya geçiş için yetersizdir.

## İleriye dönük çıkış ölçümü

Yeni planlarda risk hesabının kullandığı maker, taker, spread ve kayma oranları maliyet modeliyle birlikte havuza aktarılır. Böylece Telegram takibi planlanan ücretleri her doluma ve kalan paya göre hesaplar. Eski işlemlere yeni ücret uygulanmaz. Bunlar halka açık verilerle yapılan tahminlerdir. Hesaptan kesilen gerçek tutarı göstermez.

`/ogrenme` ekranındaki **İlk V2 çıkışı** satırı, kapanmış SMC sinyallerinin ilk çıkış uyarısı sonrasında ne olacağını ölçer. Deneme ana sinyali kapatmaz, yeni bir giriş açmaz ve motor puanını değiştirmez.

1. Doğrulanmış 5 dakika kapanışında ilk inceleme uyarısı verilirse alınan hedefler ve payları kaydedilir. Aynı işlem için ikinci uyarı ilkini değiştiremez.
2. Kalan pay için sonraki 5 dakikanın açılış fiyatı kullanılır. Veri akışı tam sınırdan başlıyorsa ilk işlem grubundaki tek fiyat da kabul edilir. Anlık sıra belirsizse daha sonraki bir işlem fiyatı seçilmez. Tamamlanmış ve doğrulanmış aynı mumun açılışı hâlâ kullanılabilir.
3. Yalnızca hem ana kapanışı hem de tahmini çıkış hesabı doğrulanabilen çiftler toplama girer. Gerekli veri eksikse işlem uyarı sayısında kalır. Örneğin `4/6` yazıyorsa altı uyarının dördü karşılaştırılabilmiştir. Fark, V2 netinden aynı dört ana sinyalin neti çıkarılarak hesaplanır. Uyarısız işlemler, manuel kapanışlar ve fonlama bu ölçüme girmez. Değer tüm stratejinin getirisi olmayabilir.

## Diğer kontratlarla deneme

`pivot_protection_smc_slots` yönün tersinde pivot kırılınca kalan miktarı sonraki 5 dakikalık açılışta kapatmayı dener. Kârın bir kısmının geri verilmesi tek başına erken çıkış üretmez. İlk hedef sonrasında yukarıdaki kâr koruması geçerlidir. Aynı sembolde yeni giriş için ana SMC planının bitmesini bekler. Bu yalnızca geçmiş test senaryosudur.

Her senaryodaki `sensitivity` bölümü en iyi işlem, en iyi UTC giriş günü veya en iyi kontrat çıkarıldığında kalan toplam neti verir. Aynı gruptaki bütün işlemler birlikte çıkarılır. Çıkarıldığında örnek kalmıyorsa değer `null` olur. Boşalan zamanlarda yeni işlem açılmaz. `by_symbol` ve `by_direction` kapanan sonuçları ayırır.

### Sabit Gate testi

1 Eylül – 27 Kasım 2026 UTC dönemi için komutlar aşağıdadır. İlk çalıştırma Gate'in herkese açık USDT vadeli arşivlerini indirir. Varsayılan önbellek `~/.cache/pusula/smc-202609` dizinidir. `--offline` seçeneği tüm gerekli dosyaların orada olmasını bekler. Varsayılan tek işçidir. Tam tarama uzun sürebilir.

```bash
python -m pusula.gate_smc --workers 2 > gate-smc.json
python -m pusula.gate_smc --offline --symbols ADA > gate-ada.json
```

- XRP, ADA, DOGE, LINK, AVAX, LTC ve BCH incelenir. BTC ve ETH yalnız karşılaştırma verisi sağlar. SOL kullanılmaz. Tarihler önceki çalışmayla örtüşür. Bu, farklı sembollerde tarihsel bir kontroldür.
- 20 Ağustos'tan itibaren kesintisiz 5 dakika verisi gerekir. Bu mumlardan 15 dakika serisi türetilir. Resmî saatlik ve dört saatlik fiyatlar arşivle eşleşmezse komut durur. Günlük farklar `ohlc_mismatches` alanında sayılır. Haftalık, günlük, dört saatlik ve saatlik ana seriler Gate API'den alınır. Fiyat adımı önbelleğe alındığı tarihe aittir.
- Geçmiş açık pozisyon miktarı, emir defteri ve işlem akışı yoktur. Pilot dönemdeki dört hedef, motor desteği, maliyetler ve aleyhte fonlama kuralları korunur. Sadece zorunlu dört saatlik CHoCH koşulunu sağlayamayan pencereler önceden elenir. Tam analizi Atlas yapar. Tarama sonuçları üretim günlüğüne kaydedilmez.
- Aynı seçimler standart maliyetlerle ve iki kat spread ve kaymayla simüle edilir. `is`, `oos` ve `purged` dönemleri kapanış zamanına göre ayrılır. Dönem sonunda açık kalanlar `open_marks` içinde ayrıca gösterilir. Her işlemde eşit ilk risk varsayılır. Bu temel sonuçlarda eşzamanlı teminat, portföy limiti ve likidasyon modellenmez.

### 19 Aralık 2026 kontrol sonucu

59.136 karar anı içinden 731 uygun dört saatlik pencerede 11.696 tam analiz yapıldı. 169 ham seçimden SMC için 24 işlem kapandı. Dönem sonunda bu dört senaryoda açık işlem kalmadı. Tablodaki üç çıkış deneyi aynı 24 girişi kullandı. Erken çıkan yöntemler yeni giriş için ana SMC planının kapanmasını bekledi.

| Yöntem | Kazanan | Net R | R/işlem | Kâr faktörü | Azami düşüş R | 2× spread ve kaymada net R | En iyi gün hariç R | En iyi kontrat hariç R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| SMC | 12/24 | 1,572 | 0,0655 | 1,138 | 8,078 | 1,126 | −1,227 | 0,178 |
| V2 çıkışı | 15/24 | 6,005 | 0,2502 | 1,715 | 4,084 | 5,460 | 4,074 | 3,674 |
| Kâr koruması | 15/24 | 4,364 | 0,1818 | 1,467 | 4,084 | 3,840 | 2,281 | 2,266 |
| Pivot ve koruma | 15/24 | 5,316 | 0,2215 | 1,633 | 4,084 | 4,793 | 3,233 | 3,219 |

V2 çıkışı 12 sonucu iyileştirdi, 6 kazancı azalttı ve 6 işlemi değiştirmedi. Üç zarar kazanca döndü. Aynı bekleme olmadan V2 çıkışı 30 kapanışta +2,609R verdi. Beklemeli V2 çıkışında AVAX 6 kapanışta −2,491R getirdi. Diğer 6 kontrat toplamda ayrı ayrı artıda kaldı.

Deney 17 farklı giriş gününü kapsıyor. Son %30'luk zaman diliminde yalnız iki kapanış var. Bu iki işlemde SMC +2,890R, V2 çıkışı +1,514R verdi. Bir V2 işlemi zaman sınırını geçti. Bulgular canlı geçiş, gelecekteki getiri veya kontrat eleme için yeterli kanıt sağlamıyor.

İşlem listesinde saatlik ve dört saatlik fiyatlar arşivle eşleşti. Üç günlük mumda fark görüldü. Karşılaştırma serilerinde ayrıca 13 günlük mum farklıydı. 169 seçimin tamamında giriş, yön, stop, hedef, pay ve V2 karar verileri günlük fiyatlar arşivden türetilince aynı kaldı. Elenen anların tümü bu ikinci kontrolden geçmedi.

## Portföy ve ayrı dönem kontrolü

```bash
python -m pusula.gate_smc --period 2026-07 --workers 2 > gate-july.json
```

1 Temmuz – 11 Ağustos 2026 UTC döneminde XRP, ADA, DOGE, LINK, AVAX ve LTC kullanıldı. BTC ve ETH karşılaştırma serileridir. 19 Haziran'da başlayan hazırlık dahil 45 adet beş dakikalık mum eksik olduğu için BCH dışarıda kaldı. Açıkça BCH istenirse eksik veri hatası alınır. Yeni listelenmiş sözleşmeler için en az 280 kapalı hafta ve listeleme sonrasındaki tüm haftalar aranır. ADA başlangıçta 294 hafta sağladı.

24.192 karar anı tarandı. Dört saatlik 1.512 pencereden 257'si zorunlu CHoCH ön kontrolünü geçti. Atlas 4.112 tam analizde 30 seçim üretti. Saatlik ve dört saatlik fiyatlar arşivle eşleşti. Günlük fark sayısı DOGE için 1, BTC ve ETH için ikişerdi. Dönem içindeki günlük fiyatlar 5 dakikalık arşivden yeniden üretildiğinde 30 seçimde yön, emir türü, giriş, stop, hedefler, paylar ve V2 incelemesinin kontrol edilen alanları değişmedi. Elenen anlar bu ikinci kontrolden geçmedi.

### Aynı çıkış kurallarının sonucu

Önceki tabloyla aynı birim kullanılır. 1R ilk giriş ile stop arasındaki fiyat farkıdır. Sonuçlardan işlem maliyetleri ve aleyhte fonlama düşülür. Başarı, beklenti ve kâr faktörü yalnız kapanan işlemlere aittir.

| Yöntem | Kazanan | Net R | R/işlem | Kâr faktörü | Açık | Son fiyattan kapatılsa toplam R | 2× spread ve kaymayla aynı toplam R |
|---|---:|---:|---:|---:|---:|---:|---:|
| SMC | 3/8 | −2,927 | −0,366 | 0,468 | 1 | −1,749 | −1,978 |
| V2 çıkışı | 2/9 | −3,904 | −0,434 | 0,265 | 0 | −3,904 | −4,217 |

İki yöntemde de kapanan aynı 8 girişte V2 toplamı 0,795R azalttı. Üç sonuç iyileşti, dördü aynı kaldı. DOGE short +1,683R yerine −0,313R ile kapandı. Dokuzuncu giriş olan XRP, SMC'de açık kaldı. Son fiyatla tahmini değeri +1,179R iken V2 −0,181R ile çıkmıştı. Son %30'luk dilimde iki yöntemde de yalnız birer kapanış var. Önceki dönemin kazancı burada tekrarlanmadı. Bu gözlemlerle yön, sembol veya eşik seçilmedi.

### Portföy hesabı

Her iki dönemin JSON raporunda `normal.portfolio` ve `double_friction.portfolio` altında `smc` ve `exit_smc_slots` karşılaştırılır. Bu bölümde **1R bütçesine planlanan giriş ve stopun işlem masrafları dahildir**. Büyüklük, gerçekleşen fiyat bilinmeden belirlenir. Fonlama ve fiyat boşlukları kaybı 1R üzerine taşıyabilir. Kaldıraç, teminat ve likidasyon simüle edilmez.

- `unlimited` tüm uygun planları alır. `limited` sinyal anında en fazla üç plan ayırır. Aynı anda gelenler ağırlıklı net RR, güç ve sembolle sıralanır. Bekleyen LIMIT de yer tutar. Dolmayan plan sekiz adet 15 dakikalık mum sonunda yer açar. Eşzamanlı kapanış yeni sinyale aynı anda yer açmaz.
- Yönle düzeltilmiş dört saatlik getiri korelasyonu 0,90 ve üzerindeyse veya ortak veri yetersizse ikinci plan alınmaz. Son 73 kapalı mumdan en az 20 ortak getiri gerekir. İki senaryoda da referans SMC planı bitmeden aynı sembol tekrar kullanılmaz. Elenen planların yerine yeni bir tarama yapılmaz. Deney tüm uygun SMC girişlerini kapsar. Telegram'daki uyarı ise V2 onayı alan adaylarda gösterilir.
- `drawdown_5m` aynı zamandaki değer değişimlerini toplar. Her beş dakikalık kapanışta gerçekleşen hedefleri, kalanın o fiyattan kapanma maliyetini ve o ana kadarki aleyhte fonlamayı içerir. Mum içindeki en kötü fiyatı ölçmez. Açık pozisyon fiyatlanamıyorsa portföy toplamı ve bu düşüş değeri `null` olur.

Temmuz kontrolünde üçlü sınır ve korelasyon filtresi plan elemedi. Aşağıdaki iki satır her iki sınır seçeneği için de geçerlidir.

| Yöntem | En çok eşzamanlı plan | Yalnız kapanmış net R | Son fiyattan kapatılsa toplam R | Kapananlara göre düşüş R | 5 dk düşüş R |
|---|---:|---:|---:|---:|---:|
| SMC | 2 | −2,712 | −1,577 | 4,158 | 6,558 |
| V2 çıkışı | 1 | −3,500 | −3,500 | 4,445 | 4,814 |

Bu küçük örneklemde erken çıkış, açık pozisyonlar dahil düşüşü sınırlarken dönem sonucunu kötüleştirdi. Erken çıkış ve portföy sınırı otomatik işlem veya havuz kararı üretmez.

## BTC ve ETH ile giriş yönünü karşılaştırma

Atlas bir SMC planı seçtikten sonra, Seyir V2 sinyal anındaki son yedi kapalı dört saatlik mumu kullanır. İlk kapanıştan son kapanışa kadar geçen süre 24 saattir. BTC ve ETH ikisi de sinyal yönünde hareket ettiyse **aynı yönde**, ikisi de tersine hareket ettiyse **ters yönde** yazar. Hareketler ayrışırsa veya bir getiri sıfırsa sonuç **karışık** olur. Hesap son kapanmış dört saatlik mumda biter. Örneğin 14.15 UTC sinyalinde 12.00 UTC kapanışı kullanılır.

Gözlem taramadaki mevcut veriyi kullanır. Ek istek, puan, emir veya otomatik ret üretmez. BTC ve ETH kendi karşılaştırmalarına katılmaz. Mum eksik, eski, geçersiz veya hacimsizse etiket gösterilmez. Eski kayıtlar sonradan etiketlenmez.

`/ogrenme` aynı sohbette kapanmış ve maliyeti kaydedilmiş sinyallerin kaçında etiket olduğunu gösterir. LONG ve SHORT için **ters** ve **diğer** gruplarının işlem sayısını, net R değerini ve kazanan yüzdesini ayrı verir. Diğer grubu aynı yönde ve karışık olanları kapsar. Bu gözlemlerde fonlama yoktur. Az işlemle yüksek bir yüzde görülebilir.

### Filtre deneyi

```bash
python -m pusula.gate_smc --period 2026-04 --workers 2 > gate-april.json
python -m pusula.gate_smc --period 2026-06 --workers 2 > gate-june.json
```

- `baseline_groups` kapanan işlemleri yön, dört saatlik rejim, taktik rejim ve BTC/ETH hareketine göre ayırır. Dört saatlik rejim geçişteyse taktik rejim saatlik mumlardan gelir.
- `market_filter` yalnızca geçmiş testte çalışır. Her iki referans da ters yöndeyse planı atlar. Bilinmeyen veri varsa ilgili planı da atlar ve `complete` alanını kapatır. `raw_states` ham seçim sayılarını verir. Aynı plan birden çok kez seçilebilir.
- Deney SMC ve aynı sembolün SMC kapanışını bekleyen V2 çıkışı için ayrı yürütülür. Elenen plan sembolü meşgul etmez. Daha sonra gelen girişler yeniden değerlendirilir. Ardından her senaryonun portföy sınırları ayrıca uygulanır.
- `closed_changes` aynı fiyat, yön, sembol, stop, emir türü, sinyal ve dolum zamanına sahip kapanışları eşler. `common` iki taraftaki ortak işlem sayısıdır. `opposed` ters yöndeki girişleri, `unknown` verisi eksik girişleri, `displaced` diğer kaybolan girişleri, `added` yeni girişleri gösterir. Açık pozisyonlar bu karşılaştırmaya girmez. Dönem sonu değerlemesi için `net_if_closed` kullanılır.

### 20 Aralık 2026 kontrolü

13–26 Nisan ve 9–29 Haziran 2026 UTC aralıkları, ön hazırlık dahil kesintisiz beş dakikalık verisi olan iki ayrı dönemdir. 27 Nisan ve 27 Mayıs'ta birden fazla kontratta veri boşluğu görüldü. Bu boşluklara fiyat eklenmedi. Aynı altı Gate USDT sürekli vadeli kontratı ve önceki maliyet varsayımları kullanıldı. Her dönem açık pozisyon olmadan başlar. Dönemler tek bir sürekli portföy olarak birleştirilmez.

20.160 karar anında zorunlu CHoCH koşulunu geçen 271 dört saatlik pencerede toplam 4.336 tam analiz yapıldı. 65 ham seçim, filtresiz her senaryoda sekiz kapanışa karşılık geldi. Aynı girişlerin farklı çıkışları ayrı işlem sayılmaz. Dört senaryoda da dönem sonlarında açık pozisyon kalmadı. Tabloda 1R başlangıçtaki fiyat riskidir. Net sonuçlar maliyetleri ve aleyhte fonlamayı içerir. Düşüş kapanışlara göre hesaplanır.

| Dönem | Çıkış | Giriş filtresi | Kazanan | Net R | R/işlem | Kâr faktörü | Düşüş R | 2× spread ve kayma net R |
|---|---|---|---:|---:|---:|---:|---:|---:|
| Nisan | SMC veya V2 | Her iki durumda | 0/2 | −2,274 | −1,137 | 0,000 | 2,274 | −2,382 |
| Haziran | SMC | Yok | 2/6 | −1,478 | −0,246 | 0,624 | 2,065 | −1,596 |
| Haziran | SMC | Var | 0/4 | −4,314 | −1,079 | 0,000 | 4,314 | −4,437 |
| Haziran | V2 | Yok | 3/6 | −0,452 | −0,075 | 0,858 | 2,048 | −0,581 |
| Haziran | V2 | Var | 0/4 | −3,372 | −0,843 | 0,000 | 3,372 | −3,495 |

Nisanda 7 seçimin hepsi BTC ve ETH ile aynı yöndeydi. LTC'de bir LONG ve bir SHORT stop oldu. Bu dönemde filtre işlem elemedi.

Haziranda 58 seçimin 17'si BTC ve ETH'ye tersti. Filtre SMC'nin altı kapanışından beşini eledi. Bu beşinin toplamı −0,435R idi. Sonradan açılan üç LONG işlemi toplam −3,272R kaybettirdi. Yalnızca elenen beş işlemi eski sonuçtan çıkarmak filtrenin katkısını yanlış gösterirdi. Bir işlem iki testte de aynı kaldı.

Temmuz kontrolünde V2 çıkışıyla net sonuç −3,904R'den −1,392R'ye iyileşmişti. Bu etki diğer dönemlerde tekrarlanmadı. Gözlem sayısı sembol, rejim veya yön bazında işlem engellemek için yetersiz. Karar ve takip kuralları değişmedi.

Her iki ek dönemde de saatlik ve dört saatlik fiyatlar beş dakikalık arşivle eşleşti. Nisanda BTC, haziranda ETH için birer günlük mum farklıydı. Dönem içindeki günlük fiyatlar arşivden yeniden üretildiğinde 65 seçimde kontrol edilen giriş, yön, emir türü, stop, hedef, pay, fiyat adımı, rejim ve V2 değerlendirme alanları aynı kaldı. Bu ikinci sınama elenen tüm anları kapsamadı.

## 15 dakikalık dönüş kontrolü

`/giris` havuzda net RR sırasıyla en fazla 10 SMC planı gösterir. `/giris ADA` tek sembolü açar. `/setup ADA` güncel planı kontrol eder. Komut fiyat gözlemidir. Havuzun sırası, emir tipi, stop, hedefler, işlem takibi ve bildirim ayarları değişmez. TUI strateji raporunda aynı kontrol görünür. Seyir V2 kapalıysa yeni gözlem yapılmaz.

Atlas en son 24 kapanmış 15 dakikalık mumun son dördüne bakar. LONG için her mumun önceki 20 mumun en düşük fiyatının altına inip önceki aralığın içine dönmesi aranır. SHORT için bunun tersi geçerlidir. En yeni ilgili taşma dikkate alınır. Aynı mum iki tarafı da süpürmüşse hareket sırası belirsizdir.

- **BEKLE** durumunda ayrıntı görünümü, süpürme henüz yoksa izlenecek seviyeyi, süpürme varsa gereken kapanışı gösterir.
- **Dönüş teyitli** olması için süpürmeden sonraki üç mumdan birinin LONG için süpürme mumunun tepesinin üzerinde, SHORT için dibinin altında kapanması gerekir. Son kapanış hâlâ bu eşiğin ötesinde olmalıdır. Süpürme mumu kendi kendini teyit edemez.
- Fitil ucuna yeniden temas veya süpürülen seviyenin kaybedilmesi dönüşü bozar. Yeni bir süpürme varsa değerlendirme yeniden başlar. Belirtilen fiyatlar emir veya stop talimatı değildir.
- Yalnızca güncel 15 dakikalık zaman dilimi için sonuç gösterilir. Yeni analiz gelmezse eski teyit gizlenir. Eksik mum, geçersiz fiyat, hacimsiz veri veya eski kayıtta gözlem yoksa sonuç bilinmiyor kabul edilir.

`/ogrenme` maliyeti kaydedilmiş, manuel kapatılmamış sonuçları teyitli ve teyitsiz gruplara ayırır. Verisi olmayan kayıtlar gruplara alınmaz. Tarihsel simülasyonda her yöntemin `by_sweep` tablosu kapanan işlemleri durumlarına göre ayırır. Bir planın fiyat teyidi alması, Seyir V2'nin diğer onaylarını aldığı veya girişin hâlâ uygulanabilir olduğu anlamına gelmez.

20 Aralık 2026 kontrolünde nisan ve haziran arşivindeki 65 ham seçimin 55'inde süpürme yoktu. 7'si kapanış bekliyordu. Birinin süresi doldu, birinin dönüşü bozuldu, bir AVAX adayında teyit görüldü. Aynı plan birden fazla kez seçilebilir. Teyitli aday, SMC simülasyonunda kapanan sekiz giriş arasında yer almadı. Bu örneklem teyitli işlemlerin başarı oranını ölçmeye yetmiyor. Standart ve iki kat spread/kayma testlerinde mevcut işlemler ve sonuçlar değişmedi.
