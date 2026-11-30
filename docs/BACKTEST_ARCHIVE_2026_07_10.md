# Atlas · Temmuz–Ekim 2026 arşiv doğrulaması

Temel sürüm `e859881` (#292). Geliştirme için Temmuz ve Ağustos,
doğrulama için Eylül ve Ekim ayrıldı. BTC, ETH, SOL ve BNB her iki
dönemde kullanıldı. Kesirli fiyat hassasiyetini ayrıca sınamak için
DOGE, Eylül–Ekim doğrulamasına eklendi. Sembol başına ayda eşit
aralıklı 84 kapanış seçildi. Karar örneklerinin zaman aralığı UTC
takvim ayına dayanıyor. Killzone, gerçek 5M verisi ve ortak risk
kurallarıyla açık tutuldu. Yeni kural seçmek için doğrulama dönemi
performansı kullanılmadı.

Veri kaynağı Gate USDT perpetual arşivi. 15M mumlar üç ardışık 5M
mumdan toplandı. 5M, 1H ve 4H arşiv fiyatları mevcut REST verisiyle
örtüşen aralıkta çapraz kontrol edildi. Funding olayları
`funding_applies` arşivinden alındı. Kararlar yalnızca kapanmış
mumları gördü. LIMIT için iki saat, açık işlem için sekiz saatlik
sınır kullanıldı. 24 saatlik tutma ile spread ve slipajın iki katı
duyarlılık koşulları olarak ayrıca ölçüldü. Ay sınırını geçen kararlar
24 saatlik senaryoya alınmadı. Order Flow Momentum için zaman uyumlu
emir defteri ve işlem akışı bu replay'de kullanılmadı.

Maliyet varsayımları maker %0,02, taker %0,05, spread %0,02 ve
slipaj %0,03. Funding kredisi muhafazakâr olarak hesaba katılmadı.
Kâr ve zarar işlem başına ilk risk birimi cinsinden verilir.
Eşzamanlı piyasa hareketlerini aynı kümeye almak için işlem
beklentisinin belirsizliği UTC karar haftaları üzerinden 10.000
bootstrap tekrarıyla hesaplandı. Az sayıdaki etkin hafta nedeniyle
aralıklar yaklaşık göstergedir.

[Gate arşiv biçimi ve örnek alanlar](https://www.gate.com/help/annlist/others/21688/Gate.io-Makes-all-Historical-Data-Downloads-Available-Transactions-Depth-Contract-Snapshots-for-Quantitative-Backtesting)

## Düzeltilen hesap hataları

Dört haneli yuvarlama, fiyat adımı daha küçük sözleşmelerde giriş, stop
ve hedefleri aynı fiyata yuvarlayabiliyor veya bir mumun seviyeye
dokunduğu izlenimini verebiliyordu. Replay fiyatları borsanın özgün
hassasiyetiyle karşılaştırıyor. Sonuçların sunumundaki R yuvarlaması
fiyat karşılaştırmasına uygulanmıyor.

Funding kesintisi, kısmi hedefte kapanmış sözleşmeleri de hesaba
katıyordu. Artık funding yalnızca açık kalan miktara uygulanıyor.
Kısmi çıkış ve funding aynı mum sınırına denk gelirse kapanış sırası
bilinmediği için daha yüksek açık miktar kullanılıyor.

## Sonuçlar

| Dönem ve yürütme | Karar | Seçim | İşlem | Kazanma | Brüt R | Net R | Profit Factor | En büyük düşüş |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Temmuz–Ağustos · 8 saat | 672 | 39 | 16 | %37,50 | +0,5059 | −2,0419 | 0,8080 | 4,5337R |
| Eylül–Ekim · 8 saat | 840 | 66 | 27 | %29,63 | +5,9808 | +1,4794 | 1,0730 | 11,6444R |
| Eylül–Ekim · iki kat spread ve slipaj | 840 | 66 | 27 | %29,63 | +5,9808 | −0,0737 | 0,9966 | 12,7379R |
| Eylül–Ekim · 24 saat | 840 | 66 | 27 | %29,63 | +6,9289 | +2,5457 | 1,1208 | 12,2212R |

Geliştirme döneminde yaklaşık 2,55R sürtünme, brüt +0,51R'yi net
−2,04R'ye çevirdi. 24 saatlik tutma bu dönemde −3,7163R verdi.
Doğrulama dönemindeki +1,4794R tek başına güçlü kanıt sağlamıyor.
Eylül 20 işlemde −2,8475R, Ekim 7 işlemde +4,3269R verdi. Doğrulama
beklentisi işlem başına +0,0548R, sekiz etkin haftayla ölçülen
yaklaşık %95 belirsizlik aralığı ise −0,6218R ile +1,1894R.
Doğrulamada 16 tam stop vardı. 66 seçimin 27'si gerçekleşti.
37 seçimden doğrulanmış sonuç çıkmadı. Birinde giriş ve çıkış sırası
belirsizdi, birinde sembolde açık sanal işlem vardı.

Session Reversal beş doğrulama işleminde +10,5614R verdi. Diğer
modeller toplam −9,0820R verdi. Volatility Expansion geliştirmede
dört işlemde +2,6043R, doğrulamada on işlemde −4,1382R üretti.
Bu değişim, tek dönem kârına bakarak model açıp kapatmanın
yanıltıcı olabileceğini gösteriyor.

Aynı seçilmiş planlar düzeltme öncesi yürütmeyle de çalıştırıldı.
Geliştirme sonucu −2,0515R'den −2,0419R'ye ve doğrulama sonucu
+1,3198R'den +1,4794R'ye değişti. Doğrulama funding maliyeti
0,14849R'den 0,09920R'ye indi. Bir DOGE işleminin sonucu hassasiyet
düzeltmesiyle +1,9432R'den +2,2945R'ye, diğerininki +2,9170R'den
+2,6833R'ye değişti.

### Emir akışı kontrolü

Ana replay'e ek olarak Eylül ve Ekim'de BNB ile DOGE'nin 32 karar
anı için zaman damgalı emir defteri ve işlem akışı araştırıldı.
Defteri ve son işlemleri doğrulanabilen 10 karar analiz edildi.
Order Flow Momentum bu 10 kararda setup üretmedi. 22 karar eksik
veya doğrulanamayan veri nedeniyle dışarıda kaldı. Bu dar örneklem
Order Flow Momentum'un finansal performansını ölçmek için yetersiz.

**Sürdürülebilir kârlılık doğrulanmadı.** Ayrı dönemdeki ufak pozitif
beklenti temkinli maliyet varsayımına duyarlı ve haftalık belirsizlik
aralığının içinde sıfır var.
