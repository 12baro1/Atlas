# Atlas Prova

## Deney tasarımı

Soru şu. Aynı kontratta benzer bir fiyat hareketinden sonra bugünkü limit girişi, stop ve hedeflerin yüzde uzaklıklarını uygulasaydık masraflar ne kadarını götürürdü? Aynı dolumda ilk **fiyat** hedefine tamamını koymak neyi değiştirirdi?

- Yalnız havuzdaki güncel, dört hedefli SMC LIMIT planları. Gate USDT vadeli. Hesap veya emir erişimi yok. Kayıtlı oranlar, yön, giriş ve hedef payları sabit. Giriş koşullarını geçmişte yeniden üreten bir SMC backtesti değil. Bu nedenle sonuç bir başarı olasılığı, seçim puanı veya alım satım talimatı olarak kullanılmaz.
- Son kapanmış 15 dakikalık mumda biten 60 gün. Son 24 saat sorguya ayrılır. Daha önceki kesişmeyen 12 saatlik pencerelerin başında yalnız önceki 96 mumla durum hesaplanır. Son 1, 6 ve 24 saatlik log değişim, önceki 96 mumun açılıştan kapanışa log değişimlerinin karelerinin ortalamasının karekökü ve ilgili sürelerin kareköküyle ölçeklenir. Ek iki değişken günlük fiyat aralığındaki konum ve oynaklıktır.
- Oynaklık oranı 0,5–2 dışında olanı alma. Üç değişimin farkları, günlük konum farkının iki katı ve oynaklık oranının ikili logaritmasıyla Öklid uzaklığını hesapla. En fazla 2,5 birim uzaktaki en yakın 40 pencereyi seç. Fiyat sonuçları seçimden sonra okunur. Pencereler ayrı olsa da aynı piyasa rejimine bağlı olabilir.
- Bugünkü fiyat düzeylerini pencerenin başındaki son kapanışa orantılı taşı. Bir tam mum bekle. İlk 8 uygun mumda limiti geçmeyen fiyatı dolum sayma. Emir açılışta piyasa emrine dönüşecekse veya beklerken en yakın hedef önceden görüldüyse geç. Bir bekleme mumu ilk hedefte veya hedefin ötesinde açılmışsa girişten önce hedefe ulaşılmış sayılır. Limitin dolduğu mumda stop geçerli, hedef sayılmaz. Sonraki mumlarda mevcut Atlas kısmi çıkış simülatörünü iki kez çalıştır. Dört hedef ve en yakın tek hedef aynı girişi ve ilk stopu paylaşır. Pencere sonunda kalanı piyasa fiyatından kapat.
- Giriş ve hedeflerde maker, stop ve sürede taker, makas, kayma. Fonlama ve emir defteri sırası model dışı. Çift maliyette her oran iki katıdır. R giriş ve ilk stop arasındaki fiyat farkıdır. Ortalamaları yalnız dolanlarda hesapla. En iyi dolumu çıkararak kırılganlığı da ölç. 20 dolum altında kanıt yetersiz. Hiçbir sonuç kendiliğinden seçim veya takip başlatmaz.
- İlk kontrol Nisan ve Haziran 2026 Gate arşivindeki altı kontratlı Atlas taramalarında seçilen 65 aday. Tekrarları azaltmak için tüm kontratlar arasında zaman sırasıyla en erken planı al, 12 saat dolana kadar yenisini alma. Eşit anda alfabetik sembol sırasını kullan. Eksik veriyi ve dolmayan planı ayrıca say. Sonraki 12 saati yalnız karar dondurulduktan sonra aç. Bu dönemler önceki çalışmalarda da incelendi. Sonuçlara göre eşik seçilmez.

## Terminal ve Telegram

Atlas terminalinin normal komut alanına `prova` veya `prova ADA` yaz. Başında eğik çizgi olan biçimleri de kullanabilirsin. Mevcut Telegram bağlantısında aynı havuz sorgusu `/prova` ve `/prova ADA` ile çalışır. Bu özellik için Telegram gerekmez.

Arşiv deneyi dört hedefli planlarla sınırlı tutuldu. Telegram komutu ayrıca varsayılan üç hedefli kurulumu da destekler. Bu durumda Atlas kayıtlı TP2 sonrasında stopu girişe taşır. Üç hedef için otomatik testler çalıştırıldı, aşağıdaki arşiv sonuçları yalnızca dört hedef için geçerlidir.

1. `/prova` havuzdaki ilk 20 doğrulanmış SMC planı içinde en fazla 10 uygun kontratı listeler. Bu adım veri indirmez.
2. `/prova ADA` gibi bir komut yalnız seçilen kontratı inceler. Her 15 dakikalık dönem için en fazla sekiz kontratın geçmişi bellekte tutulur. Önbellekte yoksa üç paralel Gate isteği yapılır. Komut sürerken plan veya dönem değişirse sonuç kullanılmaz.
3. İlk fiyat hedefi kâr yönündeki en yakın seviyedir. Bu, kayıttaki TP1 ile her zaman aynı seviye olmayabilir. Dört hedefli simülatör, kayıtlı TP3 çalıştığında stopu girişe taşır. Stop ve hedef aynı mumda görülürse önce mevcut stop değerlendirilir.
4. Girişten önceki son kapanış, limit ile en yakın hedef arasında olmalıdır. Yeni listeleme, son 24 saatte boşluk, toplam dört mumdan fazla eksik, bozuk fiyat veya eksik maliyette BEKLE gösterilir. Arşiv kontrolünde 27 Mayıs 2026 tarihinde ortak veri kesintisi görüldü. İlk tam seri kontrolünün 13 dönemden 11'ini engellemesi üzerine eski boşluklar için bu sınırlı istisna eklendi. Eksik geçmişi olan eşleşmeler atlanır. Seçimden sonra sonuç kısmında boşluk görülen pencerenin yerine yeni pencere alınmaz. Fiyat uydurulmaz.
5. Örneklerdeki hareketler birbirine bağlı olabilir. İlk hedefe ulaşanlardan kaçının kademeli çıkışla zararda kapandığı da aynı girişler üzerinden sayılır. Kârlı sonuç bir canlı işlem önerisine çevrilmez. Borsa hesabı, işlem takibi ve havuz puanları değişmez.

## Arşiv kontrolü

13–26 Nisan ve 9–29 Haziran 2026 UTC aralıklarında XRP, ADA, DOGE, LINK, AVAX ve LTC tarandı. Atlas'ın 65 seçimi 13 ayrı 12 saatlik pencereye düştü. Dört açılışta limit zaten geçilmişti, dört pencerede ilk hedef önce görüldü, birinde limit dolmadı. Kalan dört simülasyonu aşağıda karşılaştırıyoruz. Bu tablo Prova'yı filtre olarak kullanmadan alınan sonuçları gösterir.

| Karar (UTC) | Kontrat | Geçmişte benzer dolum | Dört hedef R | İlk hedef R |
| --- | --- | ---: | ---: | ---: |
| 15 Nisan 04.15 | LTC | 24 | −1,166 | −1,166 |
| 16 Haziran 01.00 | ADA | 22 | +0,891 | +0,841 |
| 21 Haziran 09.00 | DOGE | 14 | −1,183 | −1,183 |
| 22 Haziran 20.15 | DOGE | 17 | +1,824 | +0,917 |

| Çıkış | Kazanan | Net R | Ortalama R | Kâr faktörü | En büyük düşüş R | Çift maliyet R |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Dört hedef | 2/4 | +0,366 | +0,091 | 1,16 | 1,458 | −0,089 |
| İlk hedef | 2/4 | −0,591 | −0,148 | 0,75 | 1,508 | −1,012 |

Kapanış bazlı düşüş sıfırdan başlar. Fonlama dahil değildir. İlk kontrolde yalnız üç planda en az 20 benzer dolum bulundu ve bunların ikisinde sonraki 12 saatte limit doldu. En büyük kazanç 20 dolum eşiğinin altındaki bir plandaydı. Bu sonuçlarla Prova'nın kârı artırdığı veya zararı önlediği söylenemez.

Örneğin 15 Nisan LTC planında geçmişteki 24 dolumun dört çıkışlı ortalaması +0,129R idi. En iyi örneği çıkarınca −0,045R, masrafları ikiye katlayınca −0,017R oldu. Planın sonraki gerçek fiyatlarla simülasyonu −1,166R kapandı.

Depo kökünde yeni bir Python süreciyle tekrarlanabilir. İlk çalışmada herkese açık Gate verisine ihtiyaç vardır. Aynı arşiv dosyalarını korumak için aynı önbellek dizinini kullan. Arşivde üç tam 5 dakikalık mumdan 15 dakikalık mum kurulur. Telegram'da doğrudan Gate'in 15 dakikalık mumları kullanılır.

```bash
python -m pusula.prova_replay --workers 4 --cache ~/.cache/atlas-prova > /tmp/atlas-prova.json
```
