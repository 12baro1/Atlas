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
