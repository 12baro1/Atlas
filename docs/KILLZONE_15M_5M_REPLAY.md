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

## Yeni akış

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
| Session Range Breakout | 180 | 32 | 5 | 5 | 1 | 1 | 100% | — | +0,3136 |
| Liquidity Sweep & Reclaim | 180 | 35 | 0 | 0 | 0 | 0 | — | — | — |
| Volatility Expansion | 180 | 9 | 6 | 6 | 0 | 0 | — | — | — |
| ICT Silver Bullet | 180 | 75 | 0 | 0 | 0 | 0 | — | — | — |

Ham setup, uygulanabilir 5M giriş, stop ve doğrulama kanıtı bulunan
plandır. Hedef ve ortak risk kontrolleri bu aşamadan sonra uygulanır.
Kazanç olup zarar gerçekleşmediğinde Profit Factor için payda sıfırdır.

| Model | 5M yön kırılımı yok | 5M giriş bölgesi yok | İlk yapısal hedef zayıf | Net RR veya stop maliyeti |
| --- | ---: | ---: | ---: | ---: |
| Session Reversal | 25 | 4 | 5 | 0 |
| Session Continuation | 26 | 7 | 5 | 0 |
| Judas Swing | 8 | 1 | 5 | 0 |
| Power of Three / AMD | 0 | 0 | 3 | 0 |
| Session Range Breakout | 25 | 2 | 2 | 2 |
| Liquidity Sweep & Reclaim | 31 | 4 | 0 | 0 |
| Volatility Expansion | 3 | 0 | 3 | 3 |
| ICT Silver Bullet | 63 | 12 | 0 | 0 |

Killzone kapalıyken üç setup seçildi, iki BNB işlemi gerçekleşti ve net
sonuç −2,7156R oldu. Açıkken aynı BNB sonuçlarına bir BTC Session Range
Breakout işlemi eklendi. Dört setup seçildi, üç işlem gerçekleşti ve net
sonuç −2,4020R oldu. BTC işlemi IS'te ve ikinci walk-forward test diliminde
yer aldı. Her iki ayarda OOS işlemi sıfır. Bu örneklem model kârlılığı
veya sonraki işlemlerin isabeti hakkında çıkarım yapmak için yetersiz.

`strategy_backtest.py --compare-killzone-cached` JSON çıktısı, sembol
bazında seans, rejim, IS/OOS, walk-forward ve çalışma ölçümlerini verir.
