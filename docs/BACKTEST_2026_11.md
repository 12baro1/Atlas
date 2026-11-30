# Atlas kârlılık incelemesi · Kasım 2026

## Veri ve yöntem

Gate.io USDT perpetual BTC, ETH, BNB, SOL, DOGE ve XRP için 1–29 Kasım
2026 UTC aralığında sembol başına eşit aralıklı 84 karar incelendi.
Toplam 504 karar hem Killzone kapalı hem açık olarak aynı zamanlarda
çalıştırıldı. Karar için kapanmış 15M mumlar ve canlı analizin kullandığı
boyutta üst zaman dilimi geçmişi kullanıldı. Giriş ve çıkışlar sonraki
5M mumlarla değerlendirildi. İlk %70 ve son %30 kronolojik olarak
ayrıldı. Sınırı aşan pozisyonlar ayrı tutuldu. Daha eski 5M veri için
Gate.io'nun 10.000 mumluk tarih sınırı geçerliydi.

Maker %0,02, taker %0,05, spread %0,02 ve slipaj %0,03 varsayıldı.
Gerçek Gate.io funding zamanları ve oranları kullanıldı. Muhafazakâr
maliyet modeli funding kesintilerini hesaba kattı ve funding gelirini
saymadı. Spread ve slipajın iki katı ayrıca duyarlılık senaryosu
olarak ölçüldü. Bu senaryo yayımlanan planları tekrar seçmedi ve aynı
planlara daha yüksek gerçekleşme maliyeti uyguladı.

Arşiv emir defteri, tarihli alım-satım akışı ve tarihli açık pozisyon
serisi kullanılabilir değildi. Bu koşul Order Flow Momentum'un gerekli
kanıtlarını ve gerçek spread geçmişini kapsam dışı bırakır. LIMIT
planı için iki saat, açık işlem için sekiz saat simülasyon sınırı
kullanıldı. Kapanış sonucu R, her işlemin kendi başlangıç riskine göre
ölçüldü. Toplam R eşzamanlı pozisyonlar için ayrıca sermaye veya
portföy riski kısıtı uygulamaz.

## Ölçülen kusurlar

- Eski strateji replay'i bazı LIMIT planlarını MARKET'e dönüştürüyor,
  fiyat seviyeyi atladığında açılıştan fill yazıyor ve bazı hedefleri
  yeniden bazlıyordu. Güncellenen replay yayımlanan LIMIT ve hedefleri
  kullanır. Giriş ve çıkış sırası doğrulanamadığında ayrı sayaç üretir.
  Girişten sonraki belirsiz 5M çıkışlarda muhafazakâr stop önceliği
  kullanılır. Eski araştırma modu karşılaştırma için saklanır.
- Taze emir defteri spread'i yalnızca Killzone adaylarının maliyetinde
  kullanılıyordu. Artık ortak risk filtresinde bütün stratejiler için
  dikkate alınır. Tarihsel defter verisi bulunmadığı için bu canlı
  düzeltmenin etkisi kârlılık tekrarında ölçülemedi.
- Mean Reversion, sınıflandırılmış 4H trendinin tersindeki bir yapı
  için yalnızca puan düşürüyordu. Trendin aksi yönündeki giriş artık
  engellenir. Teknik koşulları geçen trend yönündeki planlar
  değerlendirilmeye devam eder.

## Maliyet sonrası sonuç

| Ana örneklem, yayımlanan LIMIT ile | İşlem | Kazanma | Net R | Profit Factor | En büyük düşüş | Son %30 net R |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Eski stratejiler, Killzone kapalı | 8 | %25,00 | −4,0871 | 0,3401 | 4,7061R | −4,7061 |
| Eski stratejiler, Killzone açık | 17 | %47,06 | −0,1459 | 0,9870 | 5,2794R | −3,2652 |
| Düzeltmeden sonra, Killzone kapalı | 4 | %50,00 | +0,8404 | 1,6638 | 1,0798R | −1,0798 |
| Düzeltmeden sonra, Killzone açık | 13 | %61,54 | +4,7816 | 1,7570 | 3,5041R | +0,3611 |

Eski yürütme kurallarıyla ana örneklem, Killzone açıkken 18 işlemde
−0,5458R verdi. LIMIT seviyesi görülmeden açılıştan kaydedilen bir
işlem, yayımlanan emir kurallarıyla sonucu belirsiz olarak işaretlendi.
Kalan 17 işlem brüt +3,0046R üretti. Maliyet sonrası sonuç −0,1459R oldu.
Spread ve slipaj iki katına çıkınca net sonuç −1,4942R'ye geriledi.

Mean Reversion'ın tek başına seçildiği dört LONG, teyitli düşüş
trendine karşı açılmış ve toplam −4,9275R ile kapanmıştı. Dördü de
stop oldu. Üçü son %30'da aynı karar anında seçilen XRP, DOGE ve SOL
işlemleriydi. Düzeltmeden sonra bu kararlar yeniden analiz edildi
ve yerlerine uygun aday bulunmadı. Aynı örneklemde kazanılan +4,7816R,
kusuru bulmakta kullanılan verinin tekrarına aittir. Son %30'da
kalan tek işlem +0,3611R getirdi. Daha yüksek maliyet senaryosunda
düzeltilen açık koşulun toplam sonucu +3,8970R oldu.

### İlave sembol kontrolü

ADA, AVAX ve LINK ilk altılıya dahil değildi. Aynı tarih aralığında
sembol başına 48 karar ve toplam 144 karar incelendi. Killzone açık
koşulunda 14 plan seçildi, 7 işlem gerçekleşti ve 5'i stop oldu.
Önceki ve düzeltilmiş seçimler bu üç sembolde aynı kaldı. Net
sonuç **−3,3258R**, Profit Factor **0,4068**, en büyük düşüş
**5,6062R** oldu. Son %30'da iki işlem toplam −0,5717R verdi.
Spread ve slipaj iki katında toplam −3,6919R'ye geriledi.

Session Range Breakout ana örneklemde üç işlemde +6,0140R üretirken
ilave sembollerde üç işlemde −0,5332R verdi. Bu farklılık, küçük işlem
sayıları ve ortak piyasa dönemiyle birlikte değerlendirildiğinde
Atlas'ın sürdürülebilir kârlılığını doğrulamıyor. 648 ayrı karar
gözlemlendi. İşlem sayıları bunların içindeki gerçekleşen alt kümeler.
