# Ritim · vadeli portföy deneyi

## Başarı ölçütü ve zaman ayrımı

2021–2024 geliştirme. 2025 ve 1 Ocak – 15 Aralık 2026 sonraki kontrol. Diğer deneyler bu piyasalardan bazılarını gördü. Kontrol yeni bir canlı örneklem değildir. Her takvim yılı nakitle başlar ve bitiş sınırında kapanır. Dört geliştirme yılında en az üç pozitif yıl, toplamda iki kat maliyette pozitif getiri, her yılda en az 40 aktif hafta, her yılda günlük kapanıştan ölçülen azami düşüş %25 altında olmalı. Geçenler arasından iki kat giderde yıllık getirilerin medyanı en yüksek olanı seç. Hiçbiri geçemezse yeni fikirleri yalnızca geliştirmede dene ve açıkça raporla. Son kontrolü açtıktan sonra model değiştirme. Kontrolde her iki yılın da stres altında pozitif olması, aynı düşüş ve hafta sınırını geçmesi gerekecek.

## Veri ve muhasebe

Binance USDT sürekli vadeli işlemleri. BTC, ETH, SOL, XRP, ADA, DOGE, LINK, AVAX, LTC, BCH. Sabit evren seçim yanlılığı taşır. Günlük UTC mumları ve geçmiş fonlama. Her yedi günde bir günün açılışında, son tam günü atlayarak karar al. Elindeki miktar ile hedef arasındaki farka tek yönde %0,055 komisyon ve %0,05 makas/kayma uygula. Miktar sonraki dengelemeye kadar sabit. Günün 00 UTC fonlaması o andan önce elde tutulan miktara yazılır. Sekiz saatte bir yayımlanan oranı o günün açılış fiyatıyla yaklaşık değerle. Çıkış gününün 00 UTC tahsilatında son kapanışı kullan. İki kat giderde fonlamayı değiştirme. Toplam başlangıç hedefi her dengelemede o anki özsermayenin en çok %100'ü. Arada oran değişebilir. Tasfiye, emir sırası, minimum kontrat boyutu ve vergi yok.

## İlk üç kural

- Akış. 28 ve 84 günlük getirilerin yönü aynıysa o yönde pozisyon al. Son 30 günlük basit getirilerin standart sapmasıyla her sembolün ağırlığını sınırla. Ağırlık, %0,3 / günlük oynaklık ile %10'un küçüğü. Uyuşmayanlar nakit.
- Yarış. 28 günlük getirisi en yüksek üç kontratta long, en düşük üçte short. Her biri toplam özsermayenin 1/6'sı.
- Kalabalık. Son 21 tam günün toplam fonlaması en yüksek üç kontratta short, en düşük üçte long. Her biri 1/6.

Eşitliklerde sabit sembol sırası kullanılır. Pozitif sonuç gelecekte kârı garanti etmez. Küçük örneklemde riskin olduğundan düşük ölçülmesi mümkündür.

## Geliştirme sonrası sabitlenen ikinci tur

İlk üç modelin her biri en az bir yılda düşüş sınırını aştı. Yarış ve Kalabalık'ın yarı boyutlu sürümlerini ve ikisini eşit birleştiren Örgü'yü denedik. Örgü, portföyün dörtte birini Yarış'a ve dörtte birini Kalabalık'a ayırır. Aynı sembolde ters ağırlıklar emir masrafından önce birbirini götürür. Dengelemede toplam mutlak hedef %50'yi aşmaz. Long ve short taraflarının hedef nominal değerleri eşittir. Bu, piyasa riskini sıfırlamaz.

Yarım yarış ve Örgü ilk aşamayı geçti. Geliştirmede iki kat giderde yıllık medyanı daha yüksek olan **Örgü** tek kontrol adayı olarak sabitlendi. 2024 net sonucu negatif. Kontrolde farklı bir kurala geçilmeyecek. Düşüş sınırı hem normal hem çift maliyete uygulanır.

Veri incelemesinde SOL için geçmişte iki ve dört saatte bir ek fonlama kayıtları bulundu. Sekiz saatlik ana takvime ek olarak bunların hepsi hesaba girer. 00 UTC tutarları önceki kapanışla, gün içindeki oranlar günün açılışıyla yaklaşık hesaplanır. Her yılda son kısa hafta da sayılır. Günlük düşüş gün içi kaybı göstermez.
