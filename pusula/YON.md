# Gate USDT vadeli · Yön araştırması

## Kontrol öncesi plan

2022–2024 dönemi, sırayla BTC ETH SOL XRP ADA DOGE LINK AVAX LTC BCH. Saatlik Gate USDT sürekli vadeli mumları ve gerçekleşen fonlama. Dört saatte bir kapanışta ölç. Önce yaklaşık 60 fiyat, hacim ve fonlama koşulu araştırıldı. Düşüş sonrası tepki daha belirgin çıktı. Geliştirme döneminde, bir günde en az %5 düşen ve son 24 saatlik toplam fonlaması negatif olan grupta sonraki 24 saatin ortalama brüt değişimi yaklaşık +%1,18 oldu. Sepet medyanı bir günde en az %4 ve kontrat dört saatte en az %2 düştüğünde yaklaşık +%0,97 görüldü. Bu ortalamalar örtüşen gözlemleri içerir ve işlem getirisi olarak kullanılamaz.

- A. LONG için kontrat son 24 saatte en az %5 düşmüş ve toplam 24 saatlik fonlaması negatif. SHORT karşılaştırmasında en az %5 yükseliş ve en az 6 baz puan toplam fonlama. Bu asimetri, pozitif fonlamanın yaygın olmasından kaynaklanan bir araştırma tercihidir.
- B. LONG için on kontratın günlük değişim medyanı en fazla −%4 ve kontratın son dört saati en fazla −%2. SHORT için medyan en az +%4 ve kontrat en az +%2.
- Her yön için A, B ve A veya B ayrı. Birden çok adayda önce iki şartı birden sağlayan, ardından yönün tersine son 24 saatte en çok hareket etmiş olan, sonra listedeki ilk kontrat. Aynı anda tek pozisyon. Eksik son 192 saat, geçersiz fiyat veya eksik ana fonlama kaydı olduğunda yeni karar verme.
- Sinyalden sonra bir tam saat bekle. İzleyen saat açılışı sinyal kapanışından bir ATR'den fazla uzaklaştıysa veya stop ya da hedef geçilmişse atla. ATR son 24 saatlik gerçek aralıkların aritmetik ortalaması. LONG stopu son 24 saatin dibinden iki ATR aşağıda, SHORT stopu tepeden iki ATR yukarıda. Risk giriş ve stop farkı. Fiyat boşluğunda stopu aşan açılışı kullan. Aynı mumda önce stop. Hedef için seviyenin ötesine işlem şartı. Kapanıştan sonra yeniden sinyal için en az bir yeni saat gerekir.
- Çıkışlar ayrı ayrı son 24 saatlik aralığın ortası, 24 saat önceki kapanış ve yalnız zaman sınırı. Her durumda en çok 24 saat. Süre sınırında son kapanış. Giriş ve çıkışta ayrı ayrı %0,055 komisyon, %0,020 makas ve %0,030 kayma. Aleyhte gerçek fonlama oranlarını saat açılışıyla fiyatla, lehte gelir ekleme. Giriş ve çıkış saatlerinin içindeki yayınlar dahil. İki kat giderde fonlama sabit, diğer giderler iki kat.
- Toplam 18 aday. Önce en az 90 dolum, %55 isabet, 1,20 kâr faktörü, +0,05R ortalama, bütün yıllarda artı, çift maliyette ve en iyi üç işlem çıkınca artı ara. Geçenler içinde en kötü yılın toplam R değeri, sonra iki kat maliyet neti en yüksek olanı seç. Geçen olmazsa en az 90 dolumlu en iyi aday yalnız araştırma amacıyla gösterilir.
- Kontrol 1 Ocak 2025 – 30 Kasım 2026 UTC. İlk grup yanında iki ayrı onlu evren, aynı tarihlerde BNB TRX DOT ATOM ETC XLM UNI AAVE FIL NEAR ve SUI APT ARB OP INJ RUNE ICP CRV LDO WLD. Semboller değiştirilmez. Her grup kendi içinde tek pozisyon taşır. Portföy sonuçları birleştirilmez. Gruplar aynı piyasa şoklarını paylaşır. Dönemin bir bölümü önceki Atlas çalışmalarında incelendi. Bu çalışma canlı ileri test değildir.
- Karar için her kontrolde en az 60 dolum, %55 isabet, 1,20 kâr faktörü, iki pozitif yıl, iki kat maliyette ve en iyi üç sonuç çıkarıldığında pozitif net R ve fiyatlanamayan pozisyon olmaması aranır. Kontrole göre kural veya eşik değiştirilmez. Geçse bile otomatik emir, puan veya havuz değişikliği yoktur.

## İkinci hipotez · geliştirme verisine bakılarak eklendi

İlk 18 modelin hiçbiri bütün geliştirme eşiklerini geçmedi. Önceden tanımlanan ilk karşılaştırma değişmedi. LONG A, süre çıkışı 191 işlemde +0,061R, çift maliyette −7,657R verdi. %60,7 isabetli A orta hedef bile −1,744R ile zarardaydı.

Kontroller açılmadan önce 2022–2024 içinde ilk ve tekrarlanan sinyalleri, saatlik yönü, bekleme saatindeki dönüşü ve fiyatın giriş bandından çıkmasını ayrıca inceledik. Bekleme saatinde yükselişi kovalamak zayıftı. Bu nedenle LONG A için ek bir fiyat koşulu ve sabit bekleme süresi araştırdık. Bu ikinci arama keşif niteliğindedir ve ek seçim yanlılığı taşır.

- Son 24 saatte en az %5 düşüş ve gerçekleşmiş toplam fonlama sıfırın altında. Onlu sepette en çok düşen uygun kontrat. Dört saatlik karar anı, tek pozisyon. Karar anındaki son 24 saatlik dipten iki ATR aşağısı ilk geçersizlik eşiği. Bir saat sonraki açılış ilk eşikten yüksek ve sinyal kapanışından düşük olmalı. İlk deneydeki mutlak 1 ATR bandı bu ikinci hipotezde kullanılmaz.
- Aynı üç çıkış, üç farklı stop ile denendi. İlk eşik, bekleme saatinin dip fiyatının iki ATR altı ile ilk eşikten düşük olan, girişin dört ATR altı ile ilk eşikten düşük olan. Erken kapanan işlemde bile girişten itibaren 24 saat dolana kadar yeni pozisyon yok. 24 saatin sonunda bir yeni saatlik mumdan sonra ilk dört saatlik karara geç. Diğer masraflar ve dolum varsayımları aynı.
- Dokuz ek modeli ilk ölçütlerle sırala. Geliştirmede geçenler arasında en kötü yıl neti en yüksek adayı ilk adayla aynı üç kontrol grubunda karşılaştır. Ek adayın kontrol eşiği ilk adayla aynı. Kontrollere göre üçüncü bir tur yapılmayacak.

## Sonuçlar

**BEKLE.** Her iki aday da üç kontrolün hiçbirinde bütün şartları geçmedi. Yön araştırması havuza, tarayıcıya veya emir sistemine bağlanmadı. Geliştirmede bakılan eşikler, saat tercihleri ve devam denemeleri seçim yanlılığı yaratır.

İlk uygulama ikinci hipotezde de A ve B koşullarını birlikte sağlayan kontrata öncelik verdi. Bu hata kontrol sonuçları görüldükten sonra düzeltildi. Önceki günlük kapanışı hedefleyen ilk hesapta kontrol sonuçları −2,59R, +1,78R ve −10,05R idi. Aday sıralamasını planlandığı gibi yalnız günlük düşüşe göre yapıp tüm modelleri aynı seçim ölçütleriyle yeniden çalıştırdık. İlk 18 model, ilk aday ve fiyat istatistikleri değişmedi. Ek dokuz modelde geliştirme eşiklerini yalnız **dört ATR tabanlı stop ve son 24 saatlik fiyat aralığının ortasını hedefleyen** model geçti. Düzeltilmiş sonuçlar yeni bir kör test sayılmaz.

| İkinci aday | Kazanan / işlem | İsabet | Net R | R / işlem | Kâr faktörü | En büyük düşüş R | Çift gider net R |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2022–24 ilk 10 | 69 / 112 | %61,6 | +7,25 | +0,065 | 1,28 | 3,67 | +3,88 |
| 2025–Kasım 2026 ilk 10 | 51 / 98 | %52,0 | −3,73 | −0,038 | 0,86 | 9,87 | −7,36 |
| Aynı dönem ikinci 10 | 58 / 115 | %50,4 | −3,56 | −0,031 | 0,89 | 5,51 | −7,49 |
| Aynı dönem üçüncü 10 | 61 / 122 | %50,0 | −11,10 | −0,091 | 0,70 | 11,86 | −14,71 |

İlk aday kontrol gruplarında sırasıyla 160, 196 ve 195 işlemde −0,16R, +5,94R ve −24,78R verdi. İkinci adayda ilk onluda brüt −0,02R, ikinci onluda brüt +0,48R, üçüncü onluda brüt −7,37R görüldü. İkinci grubun 3,93R işlem gideri ve 0,11R fonlama yükü brüt kazancı aştı. Düşüş, gerçekleşmiş sonuçların sıfırdan başlayan toplamında zirveden en düşük noktaya farktır. Bileşik getiri, pozisyon büyüklüğü, gerçek likidasyon ve derinlik etkisi ölçülmedi.

## Fiyat hareketi ve işlem arasındaki fark

Dört saatte bir kapanıştan sonra bir saat beklenir. Takip eden saat açılışı ile 6, 24 ve 72 saat sonraki açılış arasındaki basit yüzde değişimleri hesaplanır. Üç ufuk aynı fiyat örneklemini kullanır. Arşiv sonuna kadar 72 saat sığmayan, ileri fiyatı eksik veya son 192 saatinde grup verisi eksik gözlemler hariçtir. Ham keşif sırasında yalnız eldeki ufuklar ve daha kısa veri şartı da kullanıldı. İlk paragraftaki +%1,18'in tüm ufuklarda ve aynı veri şartlarında tekrarı +%1,25, kontrol dönemi ise +%0,36 oldu. Gözlemlerin tekrarları ve farklı kontratlar arasındaki korelasyon, bağımsız örnek sayısını azaltır.

115.915 kontrol gözleminde sonraki 24 saatte yükseliş sıklığı %47,85, ortalama getiri −%0,10. Onlu grup medyanı günlük en az %4 ve kontrat dört saatte en az %2 düştüğünde 3.854 gözlemde %54,98 yükseliş ve ortalama +%0,50 görüldü. Haftada %10 veya daha fazla yükseliş sonrasında 14.753 gözlemde %56,34 düşüş ve ortalama −%0,13 görüldü. İlk ilişkide koşulsuz farka ait yaklaşık %95 aralık −0,15 ile +1,36 yüzde puan. İkincisinde −0,43 ile +0,36. İkisi de sıfırı içerir.

`profiles` içindeki `delta` koşullu ortalama eksi aynı örneklemin koşulsuz ortalamasıdır. `margin` bunun yüzde puan olarak yaklaşık %95 yarı genişliğidir. Her takvim grubu ilk karar zamanından başlayan yedi günlük bloklara ayrılır. Kontratları ortak bloklarda toplayıp iki ortalamanın merkezlenmiş katkı farkının karelerini toplar, blok sayısı G için G/(G−1) ile düzeltir, karekökünü 1,96 ile çarparız. 30'dan az sinyal haftasında aralık verilmez. Bloklar arasındaki bağımlılığı ve çoklu denemeleri tam düzeltmez. Nedensellik çıkarılamaz.

Eksik veya geçersiz saatler geliştirmede ADA 2, AVAX 3, kontrolde ATOM 1, RUNE 48 ve ICP 1. ICP'nin negatif hacimli kaydı çıkarıldı. Eksik fiyatlar taşınmadı. Grupların her birinde sekiz saatlik ana fonlama kayıtları kontrol edilir ve dosyadaki ek ödemeler de hesaba girer. Bu inceleme geçmiş evren seçimi ve hayatta kalma yanlılığı içerir.

## Tekrarlama

Depo kökünde çalıştır. İlk çalışmada herkese açık [Gate arşivinden](https://www.gate.com/developer/historical_quotes) veri indirilir. Aynı arşivi tekrar kullanmak için önbelleği koru.

```bash
python -m pusula.yon --cache ~/.cache/pusula/vadeli --export /tmp/atlas-yon.json
```

`training` 27 son modeli, `profiles` karşılaştırılabilir 32 koşul ve tabanı, `runs` seçilen iki modelin kapanışlarını ve `eligible` geçiş sonucunu verir. Saatler UTC, oranlar ve hacim aynı kontrat içinde karşılaştırılır. Geçmiş tarama verilere bağlıdır ve yeni listelemelere genellenemez.
