# Atlas strateji ve Killzone üretim denetimi · 1 Aralık 2026

**Kârlılık doğrulanmadı.** İki üretim hatası düzeltildi. Beş strateji ve
sekiz Killzone alt modeli ayrı ölçüldü. Strateji sayısı, normal SMC'nin 4H
CHoCH şartı, 7/24 çalışma, ortak Net RR ≥2.0, TP2 sonrası breakeven ve
sanal takip/gerçek emir güvenlik sınırı değiştirilmedi.

## Somut düzeltmeler

1. Continuation ve Sweep & Reclaim, OB retesti isterken temas edilmiş OB'yi
   önceden eliyordu. Bu iki model artık distal kenarı alınmamış, kısmen
   test edilmiş OB'yi değerlendirebilir. Gerçek retest, yönsel rejection,
   BOS/CHoCH ve displacement hâlâ zorunludur. Paylaşılan OB kanıtı ve
   normal SMC'nin mitigasyon kuralları değiştirilmez.
2. Ortak ham-aday hedef kurtarması tüketilmiş eski swing seviyelerini de
   sıralıyordu. Artık daha sonraki kapanmış mumlar ve HTF kapanışından sonraki
   alt-mum iğneleriyle alınmış likiditeyi çıkarır. Yakındaki **alınmamış**
   hedef yetersiz RR verirse aday yine elenir. Stop mesafesi veya risk eşiği
   gevşetilmedi, sentetik hedef eklenmedi.
3. Normal SMC sonucu, Killzone alt modeliyle aynı rapor satırında örtülüyordu.
   `native_strategies` beş native sonucu saklar; `killzone_evaluations` sekiz
   modelin sıfır üretimini, pencere durumunu ve fırsat sayısını gösterir.
   ADX ve compression için eski, zorunlu filtre izlenimi veren açıklamalar
   gerçek jeneratör koşullarıyla eşleştirildi.

## Veri ve yöntem

Temel sürüm `ea8143d` (#293). BTC, ETH, BNB ve SOL Gate USDT perpetual.
Temmuz–Ağustos geliştirme karşılaştırmasında sembol/ay başına aynı 84 kapanış,
672 karar kullanıldı. Eski seçilmiş planların zaman ve fiyatları önceki
raporun kayıtlarıyla birebir karşılaştırıldı. Düzeltme kuralları yazıldıktan
sonra daha önce değerlendirilmemiş Haziran'da dört sembolde 336 karar çalıştı.
Haziran, kronolojik ileri OOS değildir; daha eski, dokunulmamış dönem
kontrolüdür. Artık bu dönem de görülmüş veridir. Buna dayanarak model/eşik
seçmek yeni bir bağımsız doğrulama gerektirir.

Kapalı gerçek 5M, 15M, 1H ve 4H mumlar; 15M üç ardışık 5M'den toplanır.
5M giriş geçmişi 96 mumla sınırlıdır. Karar başına yalnızca o anda kapanmış
mumlar ve bilinen funding geçmişi gösterilir. İlk 299 adet 15M mum warmup
olarak ayrılır; Haziran arşivinin başında bu yüzden karar alınmaz.
15M/5M veri kuralları canlı motorla aynıdır.

Replay mevcut `backtest.py`, `motor_ablation.py`, `strategy_backtest.py`
üzerinden çalışır. LIMIT geçerliliği 2 saat, işlem tutma bütçesi 8 saat.
Maker %0,02, taker %0,05, spread %0,02, slipaj %0,03; gerçek arşiv funding
kesintisi kalan açık miktara uygulanır. Funding kredileri eklenmez.
Belirsiz giriş/çıkış sırası kâr olarak yazılmaz. Her sembolde çözülmüş açık
işlem sırasında yeni işlem açılmaz. R, işlem başına başlangıç riskidir;
portföy bileşik getirisi veya sermaye yüzdesi değildir.

## Sonuçlar

| Ölçüm | Karar | Seçilen | İşlem | Kazanma | Net R | PF | En büyük düşüş |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Temmuz–Ağustos, önce | 672 | 39 | 16 | %37,50 | −2,0419 | 0,8080 | 4,5337R |
| Temmuz–Ağustos, sonra | 672 | 50 | 27 | %37,04 | −1,2545 | 0,9224 | 6,9891R |
| Haziran, daha önce kullanılmamış | 336 | 29 | 14 | %28,57 | −6,7558 | 0,4243 | 9,4524R |
| Yeni sürüm, üç ay toplam | 1008 | 79 | 41 | %34,15 | −8,0103 | 0,7129 | 14,1695R |

Üretim arttı, ancak kârlılık eşiği aşılmadı ve geliştirme dönemindeki düşüş
büyüdü. Haziran'da Volatility Expansion dört stopla −4,7916R verdi;
aynı model Temmuz–Ağustos'ta +2,6043R idi. Bir dönemin iyi sonucuna bakarak
modeli üstün kabul etmek desteklenmiyor. Birleşik 41 işlemin 21'i tam stop,
biri kısmi kâr sonrası stop. İşlem başına ortalama maliyet 0,2119R.

## Killzone açık/kapalı kontrolü

Aynı Haziran verisinde, aynı 336 karar ve maliyetlerle Killzone kapalıyken
7 işlem, net -1.9077R, PF 0.5493 ve 1.9513R düşüş
ölçüldü. Killzone açıkken 14 işlem ve −6,7558R sonucu vardı. Bu örnekte
Killzone önceliği avantaj sağlamadı. Normal stratejiler kapalı ayarda da
çalıştı; beş strateji sözleşmesi korundu. Bu tek dönemden model kapatma
kararı çıkarılmadı.

## Bütün strateji ve modeller

Aşağıdaki 1008 karar yalnızca Killzone açık çalışmalardır. Native satırlarda
"aday" ortak filtre öncesi ham plan; Killzone satırlarında model koşuluna
uyan 15M fırsatıdır. Aynı karar birden fazla likidite fırsatı içerebilir.
5M sütunu tam risk onayı değil, giriş yapısı doğrulamasıdır. Aynı fırsatın
mükerrer alt modelleri ortak filtreden sonra tek karar içinde elenir.
PF, hiç kayıp yoksa veya hiç işlem yoksa hesaplanmış sonsuz başarı olarak
sunulmaz. `—` ölçülemedi demektir.

| Strateji / model | Analiz | Aday / fırsat | 5M doğrulanan | Seçilen | İşlem | Kazanma % | PF | Net R |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| AMD | 1008 | 70 | 55 | 5 | 1 | 100.0 | — | +1.0590 |
| JUDAS_SWING | 1008 | 77 | 31 | 8 | 3 | 0.0 | 0.0 | -3.0480 |
| LIQUIDITY_SWEEP_RECLAIM | 1008 | 408 | 85 | 4 | 3 | 33.33 | 1.0947 | +0.2294 |
| SESSION_CONTINUATION | 1008 | 188 | 22 | 0 | 0 | — | — | +0.0000 |
| SESSION_RANGE_BREAKOUT | 1008 | 86 | 51 | 13 | 2 | 50.0 | 0.0198 | -1.2226 |
| SESSION_REVERSAL | 1008 | 169 | 63 | 3 | 1 | 0.0 | 0.0 | -1.3963 |
| SILVER_BULLET | 1008 | 39 | 7 | 1 | 0 | — | — | +0.0000 |
| VOLATILITY_EXPANSION | 1008 | 177 | 111 | 18 | 8 | 25.0 | 0.701 | -2.1873 |
| mean_reversion | 1008 | 30 | — | 9 | 9 | 33.33 | 0.7536 | -1.4073 |
| orderflow_momentum | 1008 | 0 | — | 0 | 0 | — | — | +0.0000 |
| smc | 1008 | 49 | — | 11 | 7 | 42.86 | 0.6891 | -1.1859 |
| trend_pullback | 1008 | 92 | — | 5 | 5 | 60.0 | 1.5541 | +1.4604 |
| volatility_breakout | 1008 | 18 | — | 2 | 2 | 0.0 | 0.0 | -0.3117 |

## Sıfır işlemin nedeni

- **Session Continuation:** 188 fırsat bulundu; 166'sı 5M doğrulamasını
  geçemedi. Kalan 22'nin 17'sinde yakın yapısal hedefin RR'si yetersiz,
  beşinde ortak maliyet/risk filtresi başarısızdı. Motor fırsat buluyor;
  doğrulanmış kârlı plan oluştuğu söylenemez.
- **Silver Bullet:** 39 fırsattan yedisi 5M doğrulandı. Bir plan seçildi,
  ama doğrulanmış gerçekleşen işlem çıkmadı. 1008 kararın yalnızca 136'sı
  özel zaman penceresindeydi; diğerleri normal Atlas analizine devam etti.
- **Order Flow Momentum:** mum/funding replay'inde tarihsel book ve trades
  yoktur; bunun sıfır sinyal üretmesi eksik veri sonucudur. Ayrıca BNB
  Eylül/Ekim ve DOGE Ekim arşivlerinde 72 zaman anı araştırıldı. 56'sının
  girdileri doğrulanamadı; 16 geçerli snapshot'ta yerel akış, mum yönü ve
  defter dengesizliği birlikte uyum sağlamadı. İşlem çıkmadı. Bu strateji
  için kârlılık/kârsızlık ölçülemedi.
- **Normal SMC:** 1008 kararda 49 ham plan, 11 seçim, yedi işlem var.
  Başlıca erken engeller ters kırılımla geçersizleşen CHoCH, yön uyuşmazlığı
  ve girişin geçerli OB/FVG dışında kalması. Bu zorunlu kurallar korunmuştur.
- **Trend / Breakout / Mean Reversion:** sırasıyla 92 / 18 / 30 ham plan ve
  5 / 2 / 9 gerçekleşmiş işlem. Tüketilmiş swing düzeltmesi üretim yolunu
  açıyor; bunun sürdürülebilir ekonomik üstünlük sağladığı henüz gösterilmedi.

## Yeniden çalıştırma ve sınırlar

`model_funnel_audit.py` yerel veriyle çalışır; API isteği ve öğrenme günlüğü
kaydı yapmaz. `--no-killzone` aynı örneklerde kontrol koşuludur.

```bash
python model_funnel_audit.py --symbol BTC/USDT:USDT --start 2026-06-01 --end 2026-07-01 --samples 84 --cache-dir /path/to/gate-cache --output btc-june.json
```

Cache her zaman dilimi için `BTC_USDT_USDT_5m.json` benzeri dosyada
`{"provider":"GATEIO","rows":[[timestamp_ms,open,high,low,close,volume],...]}`
biçimindedir. `BTC-meta.json` gerçek `tick_size`, `BTC-funding.json`
`[{"timestamp": milliseconds, "value": funding_rate}, ...]` içerir.
Mum arşivi `https://download.gatedata.org/futures_usdt/candlesticks_5m/YYYYMM/BTC_USDT-YYYYMM.csv.gz`
şeklindedir; 1H/4H ve funding aynı arşivde kendi feed adlarını kullanır.
Sözleşme hacmi `quanto_multiplier` ile baz birime çevrilmelidir.

[Makine tarafından okunabilir sonuçlar, ret nedenleri, işlemler ve veri SHA256'ları](reports/model_funnel_2026_12_01.json)

Ayda 84 karar sürekli 15M tarama değildir. Kısa ömürlü fırsatlar örnekler
arasında kaçabilir; sonuçlar canlı botun bütün fırsatlarını temsil etmez.
Birden fazla sembolde aynı olayın etkisi bağımsız gözlem sayılmaz. Her model
başına işlem sayısı güvenilir kârlılık iddiası için küçüktür. Sabit spread ve
slipaj gerçek tarihsel emir defteri yürütmesi değildir. Book incelemesi ana
mum replay'inin eksik Order Flow verisini tamamlamaz. Gerçek VPS yükü ve
canlı Telegram çalışması bu ortamdan doğrulanmadı.

## Doğrulama

Yerel tam çalışmada 1733 test geçti, beş test atlandı. Son eklenen alt-mum
kapanış sınırı testiyle 97 odaklı test de geçti. Ek regresyonlar kısmi OB retesti,
distal invalidation, LONG/SHORT simetrisi, paylaşılan kanıtın değişmemesi,
tüketilmiş yapısal hedefler, normal SMC/alt model ayrımı, gelecekteki mum ve
funding bilgisinin kullanılmaması ve sıfır işlemin ölçülememiş sonuç olarak
sunulmasını kapsıyor. Compile ve diff kontrolleri geçti. Bu test sonucu
kârlılık kanıtı değildir. Üretim ayarları veya VPS servisi değiştirilmedi.
