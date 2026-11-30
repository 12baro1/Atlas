# Killzone 15M ve 5M replay raporu

## PR #285'te sıfır işlemin nedeni

`ca58486` sürümü, önceki BTC, BNB ve TUT örneklerinde yeniden ölçüldü.
72 karar anında 127 yakın seans olayı incelendi. Eski kod, her olayda aynı
yönde ve olaydan sonra gelmiş bir 15M BOS veya CHoCH arıyordu. 127 olayın
127'si bu aşamada elendi. Hiçbiri 15M giriş bölgesi ve zorunlu 4H CHoCH
kontrollerine ulaşmadı. Bu örneklemde doğrudan darboğaz, 4H kapısından
önceki 15M zaman eşleşmesiydi.

Aşağıdaki yan ölçüm, eski kodun 15M ve 1H kırılım kapıları devre dışı
bırakıldığında model koşullarını karşılayabilen olayları sayar. Bunlar
işlem ve giriş onayı içermez.

| Model | Eski model eşleşmesi | Zaman eşleşmesi kapıları hariç |
| --- | ---: | ---: |
| Session Reversal | 0 | 7 |
| Session Continuation | 0 | 12 |
| Judas Swing | 0 | 4 |
| Power of Three / AMD | 0 | 3 |
| Session Range Breakout | 0 | 1 |
| Liquidity Sweep & Reclaim | 0 | 13 |
| Volatility Expansion | 0 | 4 |
| ICT Silver Bullet | 0 | 0 |

## PR #288 ile 15M ve 5M akışı

Korumalı SMC stopunu içeren `729a78b` ile birleştirilen sürüm ölçüldü.
Gate.io USDT perpetual BTC, ETH, BNB, SOL ve DOGE verileri kullanıldı.
16–29 Kasım 2026 UTC aralığında her sembol için 36 karar kapanışı, her
ayar için toplam **180 karar anı** değerlendirildi. Örneklemde 41 TREND,
120 TRANSITION ve 19 RANGE kararı ile farklı New York seansları ve seans
dışı saatler yer aldı.

İki ayar da aynı 15M karar zamanlarını, aynı kapanmış 5M mumları ve aynı
yürütme kurallarını kullandı. Giriş ve çıkış simülasyonu karar anından
sonraki 5M barlarla yapıldı. Varsayılan LIMIT bekleme süresi iki saat,
maksimum tutma süresi sekiz saat. Başabaş stopu TP2'den sonra taşındı.
Komisyon, spread ve slipaj aynı varsayımlarla hesaplandı. Arşivdeki
emir defteri ve funding serileri bu çalışmada kullanılmadı. Replay
sırasında canlı API isteği yapılmadı.

| Model | Analiz | 15M fırsat | Ham setup | 5M doğrulandı | Seçildi | İşlem | Winrate | Profit Factor | Net R |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Session Reversal | 180 | 34 | 5 | 5 | 0 | 0 | — | — | — |
| Session Continuation | 180 | 38 | 5 | 5 | 0 | 0 | — | — | — |
| Judas Swing | 180 | 14 | 5 | 5 | 0 | 0 | — | — | — |
| Power of Three / AMD | 180 | 3 | 3 | 3 | 0 | 0 | — | — | — |
| Session Range Breakout | 180 | 32 | 5 | 5 | 0 | 0 | — | — | — |
| Liquidity Sweep & Reclaim | 180 | 35 | 0 | 0 | 0 | 0 | — | — | — |
| Volatility Expansion | 180 | 9 | 6 | 6 | 0 | 0 | — | — | — |
| ICT Silver Bullet | 180 | 75 | 0 | 0 | 0 | 0 | — | — | — |

Ham setup, uygulanabilir 5M giriş, stop ve doğrulama kanıtı bulunan
plandır. Hedef ve ortak risk kontrolleri bu aşamadan sonra uygulanır.
Bu örneklemde hiçbir Killzone işlemi gerçekleşmediği için model winrate,
Profit Factor ve Net R sütunları boş gösterilir.

| Model | 5M yön kırılımı yok | 5M giriş bölgesi yok | İlk yapısal hedef zayıf |
| --- | ---: | ---: | ---: |
| Session Reversal | 25 | 4 | 5 |
| Session Continuation | 26 | 7 | 5 |
| Judas Swing | 8 | 1 | 5 |
| Power of Three / AMD | 0 | 0 | 3 |
| Session Range Breakout | 25 | 2 | 5 |
| Liquidity Sweep & Reclaim | 31 | 4 | 0 |
| Volatility Expansion | 3 | 0 | 6 |
| ICT Silver Bullet | 63 | 12 | 0 |

240 model fırsatından 181'inde 5M yön kırılımı, 30'unda taze 5M giriş
bölgesi eksikti. 5M'yi doğrulayan 29 planın tamamı ilk geçerli yapısal
hedefin korumalı stop mesafesine göre yetersiz kalması nedeniyle elendi.
Önceki denemede görülen BTC Session Range Breakout, güncel korumalı
stopla birlikte bu denetimi geçemedi.

| Ayar | Setup | İşlem | Winrate | Profit Factor | Net R | Maksimum düşüş |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Killzone kapalı | 2 | 1 | %0 | 0 | −1,2724 | 1,2724R |
| Killzone açık | 2 | 1 | %0 | 0 | −1,2724 | 1,2724R |

Her iki ayarda da iki seçimin biri NY Lunch sırasında, diğeri seans
dışında geldi. Yalnızca seans dışındaki BNB işlemi gerçekleşti. IS'te
bir işlem, OOS'ta sıfır işlem oluştu. Walk-forward testinde aynı BNB
işlemi ilk dilimde gerçekleşti. Örneklem kârlılık çıkarımı için yetersiz.

Beş paralel sembol sürecinde sembol başına medyan CPU analiz süresi
kapalıyken 423–722 ms, açıkken 398–713 ms oldu. En yüksek süreç RSS
ölçümü sırasıyla yaklaşık 121 ve 122 MiB idi. İki ayar aynı süreçte
sırayla çalıştığı için bu değerler süreç tepe ölçümleridir. Tarihçe
önbellekten okundu ve iki ayarda da sıfır canlı API isteği yapıldı.
Canlı 5M istek gecikmesi bu süre ölçümünün dışındadır.

`strategy_backtest.py --compare-killzone-cached` JSON çıktısı, sembol
bazında seans, rejim, IS/OOS, walk-forward ve çalışma ölçümlerini verir.

## Hedef ve giriş seçimi düzeltmesinin etkisi

Aynı beş sembol ve 180 karar anı dört koşulda karşılaştırıldı. Üç yapısal
hedef, TP1 için minimum 1,25R, ortak 2,0R net RR ve korumalı stop kuralları
her koşulda aynı kaldı. Dört koşulda da 240 model fırsatı ve 29 kapalı 5M
giriş doğrulaması kaydedildi.

| Koşul | TP1 yetersiz kalan model fırsatı | Killzone planı seçilen karar | Gerçekleşen Killzone işlemi | Killzone net R |
| --- | ---: | ---: | ---: | ---: |
| PR #288 | 29 | 0 | 0 | — |
| Yalnızca dokunulmuş ve süpürülmüş hedefleri ayıkla | 22 | 2 | 1 | −1,0866 |
| Yalnızca alternatif 5M girişlerini dene | 16 | 2 | 0 | — |
| İki düzeltme birlikte | 3 | 8 | 1 | −1,0866 |

Birlikte çalışan sürüm Judas Swing'i üç, Session Range Breakout'u dört
ve Session Continuation'ı bir karar anında seçti. Altı model fırsatında
ortak net RR veya işlem maliyeti reddi kaydedildi. Aynı plan ardışık karar
anlarında görülebileceği için seçim sayısı benzersiz işlem sayısını
göstermez. ETH Session Continuation işlemi örneklem içi dönemde
gerçekleşti ve −1,0866R ile kapandı. Örneklem dışında işlem gerçekleşmedi.
Gerçekleşen tek Killzone işlemiyle model kârlılığı değerlendirilemez.

## Session Continuation retest düzeltmesi

17 Kasım 2026 saat 16.00 UTC kararında ETH SHORT için kırılan NY PM
seviyesi 1.810,30'du. Saat 15.55'te açılan 5M mum, 1.781,73–1.796,53
FVG aralığına ulaştı. Mumun en yükseği 1.786,69 ve kapanışı 1.784,51
olduğu için kırılan seviye tekrar test edilmedi ve mum FVG altında
kapanmadı. Önceki koşul bu teması retest sayıyordu. Fiyat sonraki
mumlarda 1.796,53 LIMIT girişine, saat 23.05 UTC'de açılan mumda
1.821,72 stop seviyesine ulaştı.

Session Continuation için retest artık 5M kırılımı ve giriş bölgesi
oluştuktan sonra gerçekleşir. Kapanmış mum giriş bölgesiyle kesişmeli,
kırılan seans seviyesine 0,25 5M ATR içinde dönmeli ve bölgenin dışında
kırılım yönünde kapanmalıdır. Sweep & Reclaim de retest için bölge
oluştuktan sonraki kapanmış mumları kullanır.

Aynı 180 karar anında 240 fırsat tespit edildi. 5M doğrulaması 29'dan
24'e indi ve seçilen Killzone planlarının sayısı 8 kaldı. Dört Session
Range Breakout, üç Judas Swing ve bir AMD seçildi. Hatalı ETH
Continuation elendi. Aynı karar anında seçilen AMD planı LIMIT girişine
ulaşmadı. Bu tekrarda Killzone işlemi gerçekleşmedi. Önceki koşulda
işlem gören normal BNB planının −1,2724R sonucu tekrarlandı.

## Sekiz modelde olay sırası ve doğrulama

PR #290 ile aynı beş sembol ve aynı 180 karar kapanışı kullanıldı.
Ortak stop, hedef, yürütme ve maliyet kuralları aynı kaldı. Olay başlangıcı,
süpürme iğnesi, geri kazanma ve kırılım kabulü yalnızca karar anında
kapanmış mumlardan belirlendi. Model koşulları mimari belgesinde yer alır.

| Model | 15M fırsat | 5M onayı | Seçim | Sanal işlem | Net R |
| --- | ---: | ---: | ---: | ---: | ---: |
| Session Reversal | 42 | 8 | 1 | 0 | — |
| Session Continuation | 38 | 0 | 0 | 0 | — |
| Judas Swing | 26 | 1 | 0 | 0 | — |
| Power of Three / AMD | 11 | 5 | 2 | 0 | — |
| Session Range Breakout | 22 | 12 | 5 | 0 | — |
| Liquidity Sweep & Reclaim | 61 | 5 | 0 | 0 | — |
| Volatility Expansion | 18 | 14 | 3 | 0 | — |
| ICT Silver Bullet | 21 | 1 | 1 | 1 | −1,2680 |
| Toplam | 239 | 46 | 12 | 1 | −1,2680 |

PR #290 sürümünde aynı örneklem 240 fırsat, 24 onay, 8 seçim ve sıfır
Killzone işlemi üretmişti. Bu tekrarda bir BNB Silver Bullet işlemi
gerçekleşti. Örneklem dışında işlem gerçekleşmedi. En sık ret nedenleri
5M yön kırılımının eksikliği (128), eksik 5M olay geçmişi (25) ve
doğrulanmamış 5M retest (24) oldu. Bu gözlemlerle kârlılık veya beklenen
isabet oranı hesaplanamaz.
