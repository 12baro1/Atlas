# Atlas SMC ve Seyir V2

Seyir V2, Gate USDT sürekli vadeli sözleşmelerinde mevcut SMC planını ikinci kez değerlendirir. Gölge değerlendirme ilk seçimden sonra çalışır. **Havuz sırasını, giriş fiyatını, hedefleri, stopu veya takip durumunu değiştirmez.** Gerçek emir göndermez. Eski `/seyir` komutunun LONG gözlemi bağımsız kalır.

## Kullanım

- TUI strateji raporunda ve mevcut `/setup`, `/havuz`, `/eniyi5`, `/eniyi10` yanıtlarında yeni değerlendirme en fazla aynı 15 dakikalık dönemde görünür. V2 BEKLE yalnızca deneysel filtrenin görüşüdür. Ana planın geçerlilik kontrolü aynen sürer.
- `/islemler` doğrulanmış son 5 dakikalık kapanışa göre izleme durumunu gösterir. Süresi geçmiş durum gizlenir. İlk çıkış incelemesi kayıtta korunur. Kısmi hedeflerin ve stopun yönetimi Atlas'a aittir.
- `/ogrenme` yalnızca bu sohbetin kapanan, maliyeti kaydedilmiş SMC sinyallerini karşılaştırır. Manuel kapanışlar hariçtir. V2 etiketi takibe başlarken sabitlenir. Lehte ve aleyhte hareketler gözlenen kapanışlardan hesaplanır. Mum içi en iyi fiyatı veya ulaşılabilir kârı göstermez. Sinyal maliyetleri tahminidir ve fonlama hariçtir.
- Gözlem varsayılan olarak açıktır. `ATLAS_SEYIR_V2_SHADOW=0` ile yeniden başlatmak yeni değerlendirmeyi ve gösterimi kapatır. Kayıtlar korunur. Ek servis, API anahtarı veya tarama isteği gerekmez.

## Değerlendirme

1. Mevcut SMC üreticisi CHoCH, OB/FVG, yapısal stop, likidite hedefleri, giriş tazeliği, risk ve maliyet kontrollerini uygular. V2 elenen planı geri getiremez.
2. Son 50 kapalı 4 saatlik mum rejimi belirler. Geçiş rejiminde 50 kapalı saatlik mum ikinci kontrolü sağlar. Eksik, sırasız sınırları düzeltilemeyen, boşluklu veya geçersiz seride değerlendirme BEKLE olur.
3. Seyir son 15 dakikalık mumun önceki 20 mumun tek bir ucunu süpürüp aralığa dönmesini arar. Önceki kapanış medyanından en az 1,5 ATR sapma, mum aralığının en az %60 geri alınması ve dönüş yönünde gövde gerekir. ATR olaydan önce hesaplanır. İki yönlü süpürme oy üretmez.
4. Trend yönünde geri çekilme, ters yönde ve yatayda süpürme, sıkışmada kapanışla kırılım aranır. Yüksek oynaklıkta dönüş puanı en az 8 olmalıdır. Geçişte geri dönüş, teyitli kırılım veya destekli LIMIT testi gerekir. Bekleyen LIMIT için önceki aralığın uygun yarısı ve motor desteği aranır. Emir dolumu varsayılmaz.
5. Her yönde en güçlü kanıt kullanılır. Puanlar toplanmaz. Destek farkı en az 4 olmalıdır. 0–10 ölçeği olasılık değildir. Açık pozisyon miktarındaki %5 veya daha büyük düşüş, dönüş kanıtı yoksa uyarı üretir. Bu veri tek başına tasfiye kanıtı sayılmaz.
6. Sohbete özel gölge sınır üç açık sinyaldir. Yöne göre düzeltilmiş korelasyon en az 0,90 ise ortak risk uyarısı çıkar. Eksik korelasyon güvenli kabul edilmez. Son 512 sembol saklanır, tek sorguda en fazla 20 aday ve 3 açık sinyal karşılaştırılır. Bu gösterim hesap bakiyesini ölçmez ve geçmiş testteki tek sembollü filtreye dahil değildir.
7. Zarar tarafındaki önceki 20 mumun sınırı kapanışla kırılırsa veya 1R sonrasında geri çekilme eşiği aşılırsa çıkış incelemesi kaydedilir. Geri çekilme eşiği en az 0,5R, trend dönüş düzeltmelerinde 2 ATR ve diğer durumlarda 1,25 ATR'dir. ATR giriş planının oluşturulduğu anda sabitlenir.
8. Motorlar sembol, yön, rejim, saatlik değerlendirme, giriş kuralı, emir türü, maliyet modeli, hedef sayısı ve oy yönüne göre ayrılır. Tarih sıralı iki yarının sınırını aşan eğitim işlemleri çıkarılır. Her iki yarıda en az 300 kapanış aranır. Her ikisinde de beklenti ≥0,20R, kâr faktörü ≥1,5, başarı ≥%60 ve kapanış bazlı gerileme <10R ise araştırma önerisi +0,25 olur. İki yarı da negatifse öneri −0,25 olur. Bunlar seçilmiş örneklem üzerindeki ilişkilerdir. Canlı ağırlıklara aktarılmaz.

## Geçmiş karşılaştırması

Mevcut Gate geçmişi yükleyicisiyle tek sembol için çalıştırın.

```bash
ATLAS_SEYIR_V2_SHADOW=1 ATLAS_SMC_FOUR_TARGETS=1 ATLAS_SMC_MOTOR_REQUIRE_SUPPORT=1 \
ATLAS_SMC_MOTOR_CONFLICT_WAIT=1 ATLAS_SMC_MOTOR_GRADUATED_SCORE=1 ATLAS_KILLZONE_ENABLED=0 \
python -m strategy_backtest --symbol BTC/USDT:USDT --days 30 --compare-seyir-v2
```

Komut çalıştırıldığı tarihten geriye bakar. Geçmiş fonlama ve kesintisiz 5 dakika verisi ister. Güncel kontrat fiyat adımını kullanır. Sinyal üretiminde saatlik açık pozisyon verisi bir saat geciktirilir. Dört senaryo ayrı pozisyon takibi kullanır. LIMIT bekleme süresi varsayılan iki saattir. Aynı geometri ikinci kez kullanılmaz. Çıkış incelemesi, simülasyonda mevcut mumun stop ve hedeflerinden sonra kalan miktarı sonraki 5 dakikalık açılıştan kapatır. Açılış boşluğu ve işlem maliyetleri hesaba katılır.

`all` kapanan işlemleri, `net_if_closed` ise açık kalanları son kapanıştan kapatma varsayımını içerir. `is` ve `oos` zamanın %70 ve %30'luk bölümleridir. Sınırı geçenler `purged` grubundadır. `--persist` ile birlikte kullanılamaz. Her senaryo farklı zamanda pozisyon boşaltabildiği için işlem sayısı değişebilir.

## 17 Aralık 2026 tarihli geliştirme kontrolü

Arşivlenmiş Gate verisiyle sabit dönemler incelendi. BTC, ETH, SOL için 1 Eylül – 30 Kasım 2026 UTC aralığında 26.208 karar anı tarandı. Önce zorunlu 4 saatlik CHoCH koşulu uygulandı. 48 seçim tekrar eden planlar dahil ham adaylardır. Dört hedef ve zorunlu motor desteği kullanıldı. Maker %0,020, taker %0,055, piyasa bacaklarında spread %0,020 ve kayma %0,030 varsayıldı. Yalnızca aleyhte tarihsel fonlama uygulandı. Tarihsel emir defteri yoktu.

| Senaryo | Kapanış | Kazanan | Kapanan net | Dönem sonu kapanış varsayımı |
|---|---:|---:|---:|---:|
| SMC | 5 | 3 | −0,8756R | +1,4189R |
| V2 giriş | 1 | 0 | −1,0218R | −1,0218R |
| V2 çıkış | 11 | 5 | −0,6107R | −0,6107R |
| V2 giriş ve çıkış | 2 | 0 | −0,1761R | −0,1761R |

SMC'de bir SOL SHORT açık kaldı. Eylül–Kasım geliştirmede kullanıldığı için bağımsız başarı kanıtı sunmaz. 12–31 Ağustos 2026 kontrolünde SMC tek kapanışta −1,1327R, çıkış deneyi −0,5127R verdi. 12 Kasım – 31 Aralık 2025 BTC ve ETH kontrolünde SMC dört kapanışta −2,9120R, çıkış deneyi beş kapanışta −1,1670R verdi. Bu son aralıkta tarihsel açık pozisyon verisi bulunmuyordu. Her iki ek kontrolde V2 giriş filtresi işlem bırakmadı. **Örneklem yetersiz. Canlı kuralları değiştirmeyi destekleyen sonuç yok.**
