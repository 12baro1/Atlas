# Killzone kırılım girişinin kabul edilen tarafta kalması · 1 Aralık 2026

Temel sürüm `f6de895` (#294). Bu çalışma bütün strateji denetimini izleyen,
kırılım modeli giriş geometrisine yönelik bir düzeltmedir. Modelleri geçmiş
kârlarına göre açıp kapatma, RR eşiğini gevşetme veya stopu sonuca göre
kaydırma yapılmadı.

## İncelenen tutarsızlık

Kırılımın kabulü güncel 5M kapanışlarında kontrol ediliyordu. Ancak önerilen
LIMIT girişin kırılan seviyeye göre konumu kontrol edilmiyordu. Böylece,
önceki aralıktaki henüz test edilmemiş bir OB, kırılım devam girişi olarak
seçilebiliyordu. Bunun kârsızlığın tek nedeni olduğu iddia edilmiyor.

Haziran'ın dört Volatility Expansion stopunda bu durum vardı:

| Sembol / UTC karar | Yön | Kırılan seviye | Eski giriş | Eski net R |
| --- | --- | ---: | ---: | ---: |
| BTC · 26 Haziran 03:00 | SHORT | 59310,10 | 59381,20 | −1,1805 |
| ETH · 24 Haziran 12:45 | LONG | 1664,42 | 1658,26 | −1,2584 |
| ETH · 26 Haziran 03:00 | SHORT | 1556,45 | 1558,64 | −1,1361 |
| SOL · 24 Haziran 12:45 | LONG | 69,14 | 68,88 | −1,2165 |

Dört işlem yalnızca iki ortak karar anında oluştu; bağımsız dört piyasa
olayı sayılmamalı. Bu kayıtlar geliştirme örnekleridir, bağımsız doğrulama
olarak kullanılmadı.

## Uygulama

`confirm_opportunity`, `breakout=True` olan modellerde borsa fiyat adımına
yuvarlanmış LONG girişin seviyenin altında, SHORT girişin üstünde kalmasını
reddeder. Reddedilen OB/FVG yerine varsa sıradaki gerçek giriş bölgesi
incelenir. Fiyat seviyeye yapay olarak taşınmaz. Ret nedeni
`KILLZONE_5M_ENTRY_INSIDE_BROKEN_RANGE` olarak model tanısına yazılır.

Kural yalnızca kırılım hipotezlerine uygulanır. Reversal/sweep hipotezleri,
normal SMC ve diğer dört stratejinin koşulları değişmedi. Sekiz alt model,
merkezi karar, ortak maliyet sonrası Net RR ≥2.0, 7/24 analiz ve TP2
sonrası breakeven korunuyor. Yeni API veya canlı veri bağımlılığı yok.

Aynı Haziran kararları tekrar oynatıldığında BTC ve 24 Haziran ETH kararı
WAIT oldu. 26 Haziran ETH başka bir geçerli FVG girişine geçti ve yine
−1,0932R ile kapandı. SOL'de merkezi seçici AMD'yi seçti; bu işlem de
−1,2167R kaybetti. Dolayısıyla elenen eski stopları doğrudan kâr artışı
saymak yanlış olur; rapor bütün sistemin yeni seçimini ve sonucunu ölçer.

## Veri ve bağımsız kontrol

BTC, ETH, BNB ve SOL, Gate USDT perpetual. Haziran–Ağustos'ta önceki
1008 karar anı birebir korundu. Mayıs, bu kural yazılmadan önce sonucu
incelenmemiş bir dönemdir. Mayıs 5M ve funding arşivi ayrıca indirildi.
Tam saatlerin 5M'den toplanan OHLC değerleri Gate'in mevcut 1H arşiviyle
eşleşti.

27 Mayıs 11:45–11:50 UTC'de BTC/ETH/SOL için iki, BNB için 11:45–11:55
aralığında üç adet 5M
mum eksikti. Hiçbiri doldurulmadı; sonuçlara bakılmadan kontrol aralığı
1 Mayıs dahil, 27 Mayıs hariç olarak sınırlandı. İlk 299 adet 15M mum
warmup'tır. Ayda/sembolde 84 karar seçen mevcut örnekleyici kullanıldı.
Mayıs karşılaştırması her sürüm için 336 karar içerir. Bu daha eski bir
tarihsel doğrulamadır; kronolojik ileri OOS veya canlı ileri test değildir.

Aynı kapalı mumlar, gerçek funding olayları, maker %0,02 / taker %0,05,
spread %0,02 / slipaj %0,03, 2 saat LIMIT ömrü ve 8 saat işlem bütçesi
kullanıldı. İşlem fiyatları değiştirilmeden mevcut strict replay çalıştı.
Gelecekteki mumlar giriş analizine verilmedi. Book ve son işlem akışı
bulunmadığından Order Flow performansı bu karşılaştırmada ölçülemedi.

## Karşılaştırma

| Dönem | Karar | İşlem önce / sonra | Net R önce / sonra | PF önce / sonra | Düşüş önce / sonra |
| --- | ---: | ---: | ---: | ---: | ---: |
| Haziran, geliştirme | 336 | 14 / 12 | -6.7558 / -4.2741 | 0.4243 / 0.5381 | 9.4524 / 6.9707 |
| Temmuz–Ağustos, görülen dönem | 672 | 27 / 28 | -1.2545 / -2.3641 | 0.9224 / 0.8632 | 6.9891 / 8.0987 |
| Mayıs, bağımsız eski dönem | 336 | 11 / 9 | -8.4611 / -5.9559 | 0.2780 / 0.3536 | 9.2771 / 6.7718 |

**Kârlılık doğrulanmadı.** Mayıs ve Haziran'da zarar azaldı; Temmuz–Ağustos'ta
arttı. Yeni kural her rejimde ekonomik üstünlük sağlamıyor. Yapısal tutarlılık
kontrolü kârlılık garantisi olarak sunulmamalı. Sonuca bakarak ek filtre veya
model kapatma yapılmadı.

## Tutma süresi duyarlılığı

Telegram `CandleSimulation` giriş yapmış işlem için süreye bağlı kapanışı
kapatır. Sekiz saatlik replay bütçesi bu nedenle gerçek takip davranışının
birebir kopyası değildir. Yeni `replay_horizon_audit.py` aynı seçilmiş kararları
8/24/72 saatle tekrar yürütür. Her senaryo en uzun süreyi kapsayan aynı,
kesintisiz gelecek veri kümesini kullanır. Mayıs'taki veri boşluğuna ulaşan
beş seçilmiş plan bütün sürelerden dışlanır; bu yüzden bu tablonun Mayıs
sekiz saat sonucu ana tablodan farklıdır. Canlı girişte gelecek mumlar
kullanılmaz; bu kontrol yalnızca araştırmanın sonuç ölçümüne aittir.

| Dönem | Tutma saati | İşlem | Net R | Tam stop | Süre kapanışı |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mayıs, ortak kapsama | 8 | 8 | -4.4936 | 6 | 2 |
| Mayıs, ortak kapsama | 24 | 8 | -4.7433 | 6 | 1 |
| Mayıs, ortak kapsama | 72 | 8 | -6.1328 | 6 | 0 |
| Haziran | 8 | 12 | -4.2741 | 7 | 5 |
| Haziran | 24 | 12 | -8.1727 | 9 | 2 |
| Haziran | 72 | 12 | -10.7242 | 10 | 1 |
| Temmuz–Ağustos | 8 | 28 | -2.3641 | 13 | 12 |
| Temmuz–Ağustos | 24 | 26 | -5.0216 | 16 | 3 |
| Temmuz–Ağustos | 72 | 25 | -5.3280 | 15 | 2 |

Daha uzun tutma bu örneklerde zararı çözmedi. Sabit spread/slipaj, seyrek
örnekleme ve küçük işlem sayısı sınırları devam ediyor. Süre sonunda açık
kalan işlemin mark-to-market kapanışı, sınırsız canlı takibin nihai sonucu
olarak yorumlanamaz. Aynı sembolde açık işlem varken sonraki girişler atlanır;
bu durum farklı sürelerde işlem sayısını değiştirebilir. Dosyalar arası
aynı kararlar tekilleştirilir, açık işlem durumu ay sınırında sıfırlanmaz.

Örnek tekrar çalıştırma:

```bash
python model_funnel_audit.py --symbol BTC/USDT:USDT --start 2026-05-01 --end 2026-05-27 --samples 84 --cache-dir /path/to/may-cache --output btc-may.json
python replay_horizon_audit.py --audits btc-may.json --cache-dir /path/to/may-cache --hours 8 24 72 --output btc-horizons.json
```

[İşlemler, model sonuçları, ret nedenleri ve arşiv SHA256 kayıtları](reports/breakout_acceptance_2026_12_01.json).
Veri biçimi [önceki üretim denetiminde](MODEL_FUNNEL_AUDIT_2026_11.md) açıklanır.

## Kod doğrulaması

Regresyonlar LONG/SHORT kabul yönünü, alternatif gerçek FVG seçimini,
borsa fiyat adımını, reversal OB davranışının korunmasını ve tutma süresi
karşılaştırmasında eşit veri kapsamasını sınar. Tekrarlı kararların mükerrer
işlem açmaması, dosyalar arası açık işlemin korunması ve yeni cache'te karar
indeksinin zaman damgasından bulunması da test edilir. Gerçek emir gönderimi,
VPS servisi ve Telegram portföy kayıtları değiştirilmedi.

Yerel tam test çalışmasında 1740 test geçti, beş test atlandı. Compile ve
`git diff --check` kontrolleri geçti. Test başarısı kârlılık kanıtı değildir.
