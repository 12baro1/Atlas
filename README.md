# Atlas

Atlas, Gate.io USDT perpetual piyasalarını analiz eder. VPS canlı taramasında yalnızca SMC setup üretir; araştırma ve eski karşılaştırma modları ayrı tutulur. Android UserLAnd/Ubuntu ve Linux üzerinde kullanılabilir.

**Bu sürüm analiz aracıdır; otomatik al-sat yapmaz.** Borsaya emir veya pozisyon göndermez. Analiz için herkese açık piyasa verilerini kullanır. Gate.io public futures API anahtarı gerekmez.

## Vadeli işlem araştırmaları

[**Pusula**](pusula/README.md) bağımsız geçmiş deneylerini içerir. [Ayna](pusula/AYNA.md) ile geçmiş grafiğin devamını görmeden karar verebilir, [Ritim](pusula/RITIM.md) ile portföyleri ve İkiz ile iki borsanın fonlama farklarını sınayabilirsiniz. Mevcut canlı taramayı değiştirmez.

## Gereksinimler

- Ubuntu (UserLAnd) veya Linux
- Python 3, venv ve pip
- Git
- İnternet bağlantısı

## Kurulum

Ubuntu terminalinde aşağıdaki komutları sırayla çalıştır:

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip build-essential
git clone https://github.com/12baro1/Atlas.git
cd Atlas
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

UserLAnd ortamında `sudo` kullanılamıyorsa apt komutlarını sudo olmadan çalıştır.

## Başlatma

Her yeni terminal oturumunda:

```bash
cd ~/Atlas
source venv/bin/activate
./atlas
```

İstersen komutu sisteme kurup her klasörden `atlas` olarak çalıştırabilirsin:

```bash
python atlas_app.py --install-cli
source ~/.bashrc
atlas
```

Komut bulunamazsa proje klasöründen `./atlas` ile başlat.

Belirli bir sembolle doğrudan açmak için:

```bash
./atlas BTC
./atlas ETH
```

## VPS üzerinde sürekli canlı analiz servisi

Sunucu servisi, terminal arayüzünü açmadan aynı `AtlasRuntime` ve `AtlasEngine` analiz hattını arka planda çalıştırır. Beş strateji, iki kanıt uzmanı ve tek karar mekanizması kullanılır. Gate.io USDT perpetual sözleşmeleri 24 saatlik USDT işlem hacmine göre sıralanır. Sunucu en yüksek hacimli 300 sembolü tarar. `.env` içindeki `ATLAS_MAX_SYMBOLS` ile daha küçük bir sınır seçilebilir (1–300). Yeniden başlatma sırasında sınırı aşan aktif kuyruk, hacme göre yeniden kurulur; önceki tarama ve işlem takibi kayıtları korunur. Fırsat havuzu her 10 sonuçlanan sembolde güncellenir ve yayın işlem takibi işçisini uyandırır. Canlı işlem takibi ve geçmiş doğrulaması kendi işçilerinde sürer.

### Otomatik kurulum (önerilen)

```bash
cd ~/Atlas
./deploy/setup_vps.sh
```

Bu script:
1. Python sanal ortamı ve bağımlılıkları kurar
2. `.env` dosyasını oluşturur (`.env.example` varsa)
3. Testleri çalıştırır
4. systemd kullanıcı servisini kurar ve SSH oturumu kapandıktan sonra da çalışabilmesi için linger ayarını doğrular
5. Servisi etkinleştirir ve güncel servis tanımıyla başlatır

### Manuel kurulum

```bash
cd ~/Atlas
cp .env.example .env
# İsteğe bağlı ayarları .env içinde düzenle.
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q tests/test_atlas_service.py tests/test_telegram_command_service.py
mkdir -p ~/.config/systemd/user
cp deploy/atlas.service ~/.config/systemd/user/atlas.service
systemctl --user daemon-reload
sudo loginctl enable-linger "$(whoami)"
systemctl --user enable atlas.service
systemctl --user restart atlas.service
```

Servis beklenmedik çıkıştan 30 saniye sonra tekrar başlatılır. Ana denetim döngüsünden üç dakika boyunca yaşam sinyali gelmezse systemd süreci yeniden başlatır. Kasıtlı `systemctl --user stop atlas.service` komutu servisi durdurur.

### Doğrulama komutları

```bash
systemctl --user status atlas.service
systemctl --user show atlas.service -p NRestarts -p Result -p WatchdogTimestamp
loginctl show-user "$(whoami)" -p Linger
journalctl --user -u atlas.service -n 100 --no-pager
systemctl --user restart atlas.service
```

VPS taraması Gate hacmine göre en likit en fazla 300 piyasayı tarar. SMC tek setup üreticisidir. Killzone etkinse seans verisi SMC’ye destek sağlar. Seans dışında normal SMC çalışır.

Trend Pullback, Volatility Breakout, Mean Reversion, Relative Strength ve Order Flow Momentum ayrı setup yayınlamaz. Varsayılan ayarlarda SMC planına sınırlı puan katkısı verirler. Aynı fiyat bilgisini kullanan motorlar ayrı ayrı tam puan toplamaz. `/motorlar` veri durumunu ve seçilen planın puanına katkı sayısını gösterir.

Havuz yayını takip başlatmaz. `/ekle`, `/eniyi5` veya `/eniyi10` gibi açık komutlar sanal takip oluşturabilir. `/islemler` takibi, `/gecmis` kapanan kayıtları gösterir. Otomatik emir gönderimi kapalıdır.

BotFather komut menüsü servis başlangıcında `setMyCommands` API'si ile otomatik yüklenir. Elle doğrulamak için:
```bash
source .venv/bin/activate
python -m telegram_botfather verify
```

### Telegram grup komutları

Botu gruba ekledikten sonra BotFather üzerinden `/setprivacy` → botu seç → **Disable** yap. Bu ayar, botun gruptaki düz `BTC` mesajını görebilmesi için gereklidir.

VPS'deki `.env` dosyasına şu ayarları ekle:

```env
ATLAS_TELEGRAM_COMMANDS_ENABLED=1
ATLAS_TELEGRAM_BOT_TOKEN=
ATLAS_TELEGRAM_CHAT_ID=
```

Token'ı depoya veya sohbetlere yazma. `ATLAS_TELEGRAM_CHAT_ID` yalnızca izin verilen grubun ID'si olmalıdır. Bot diğer sohbetleri ve tanınmayan grup mesajlarını sessizce yok sayar.

Komutlar **sadece slash (`/`) formatında** çalışır:
- `/btc` `/eth` `/sol` — Hızlı coin analizi
- `/analiz BTC` — Belirtilen coin analizi
- `/islemler` açık takipte kaydedilmiş oranlarla, kısmi hedefler dahil, şimdiki tahmini net R ile güncel stopta tahmini net R değerini karşılaştırır. Son 60 saniye içinde doğrulanmış fiyat yoksa yalnız stop hesabı görünür. Kayıtlı oranlar veya ağırlıklar eksikse tahmin verilmez. Fonlama, fiyat boşluğu ve gerçek hesap dolumları bu tahmine dahil değildir. Komut pozisyonu değiştirmez.
- [Gate vadeli toparlanma testi](pusula/VADELI.md) iki ayrı kontrolde zarar ettiği için sadece çevrimdışı araştırmada kullanılır. Havuz kararlarını etkilemez.
- Terminalde `prova`, Telegram’da `/prova` bu 15 dakikada yenilenmiş üç veya dört hedefli SMC LIMIT planlarını listeler. `/prova ADA` seçilen planı aynı vadeli kontratın son 60 günündeki benzer fiyat hareketlerine uygular. İlk fiyat hedefinde tam çıkışla planın kademeli çıkışlarını aynı girişlerde karşılaştırır. Fonlama hariçtir. Havuz sırası ve takip değişmez. [Yöntem ve arşiv kontrolü](pusula/PROVA.md).
- `/giris` havuzdaki en fazla 10 güncel SMC planının 15 dakikalık dönüş durumunu listeler. `/giris ADA` süpürme seviyesini, gereken kapanışı ve dönüşü bozan fiyatı gösterir. Bu gözlem tarama veya takip başlatmaz. Güncel planı `/setup ADA` ile kontrol edebilirsin.
- [Seyir V2](pusula/SEYIR_V2.md) mevcut SMC planlarını LONG ve SHORT yönlerinde gölge modunda karşılaştırır. İlk karar ve takip değişmez.
- `/seyir havuz` — Havuz sırasındaki ilk beş uygun SMC LONG planının dakika verisini kontrol eder. Takibe eklemez. Ayrıntılar için `/setup BTC` gibi bir sorgu kullanın.
- `/seyir` veya `/seyir BTC` — Gate USDT vadeli listesinin ilk beşini veya tek bir kontratı [Seyir](pusula/SEYIR_RISK.md#gate-vadeli-kontrolü) ile gözlemler. Sinyal veya takip oluşturmaz.
- `/20tara` `/30tara` `/50tara` `/100tara` — N piyasa tara
- `/tumtara` — Tüm desteklenen USDT perpetual piyasaları tara
- `/kapat ERA` — Açık Atlas takibinde alınmış TP’leri korur, kalan miktarı son 60 saniyede Atlas’ın doğruladığı fiyattan kapatır. Fiyat doğrulanamazsa takip açık kalır. Gate’e emir göndermez; komisyon ve spread/kayma sinyal tahminidir. Grup kullanımı için `ATLAS_TELEGRAM_OWNER_ID` (veya zaten tanımlı `ATLAS_GATE_READ_CHAT_ID`) Telegram kullanıcı ID’si olmalı.
- `/kaldir ARB`, `/kaldır ARB`, `/çıkart ARB` veya `/cikart ARB` — Bu sohbetin ARB takibini durdurur ve sembolü `/islemler` listesinden çıkarır.
- `/ekle ARB` — Yeni bir geçerli plan geldiğinde bu sohbette ARB takibini başlatır.
- `/eniyi5` — Arka plan havuzundan en iyi 5 setup (yeni tarama **başlatmaz**)
- `/mevcut` `/setuplar` `/takip` `/likidite BTC` — Setup ve takip
- `/performans` `/istatistik` `/ogrenme` — Performans ve öğrenme
- `/durum` `/sistem` `/yardim` — Sistem durumu ve yardım

Bot username eklenmiş biçim de çalışır: `/btc@BotAdi`, `/analiz BTC@BotAdi`. Komut isimleri büyük/küçük harf duyarsızdır.

**BotFather komut menüsü** (kod ile birebir eşleşir, `setMyCommands` ile otomatik yüklenir):
```
btc - BTC analizi yap
eth - ETH analizi yap
sol - SOL analizi yap
analiz - Belirtilen coin analizi (örn: /analiz BTC)
20tara - 20 piyasa tara
30tara - 30 piyasa tara
50tara - 50 piyasa tara
100tara - 100 piyasa tara
tumtara - Tüm desteklenen USDT perpetual piyasaları tara
eniyi5 - Arka plan havuzundan en iyi 5 setup'ı getir (yeni tarama başlatmaz)
mevcut - Bugünün setup ve işlem takibi
setuplar - Aktif setup havuzunu listele
takip - Açık sinyal takibi
likidite - Belirtilen coin için likidite haritası (örn: /likidite BTC)
performans - Tüm geçmiş performans istatistikleri
istatistik - Sinyal ve manuel işlem istatistikleri
ogrenme - Öğrenme motoru verisi
durum - Bot ve servis durumu (VPS, tarama, bağlantı)
sistem - Sistem kaynakları ve çalışma durumu
yardim - Komut listesi ve kullanım
```

Eski normal-metin komutlar (örn. `btc`, `en iyi 5 işlem`) geriye dönük uyumluluk için desteklenir ama slash komutları önerilir.

## Kullanım

Atlas açıldığında komut alanına sembol veya desteklenen komutlardan birini yaz:

| Komut | İşlev |
|---|---|
| `BTC`, `ETH`, `SOL` | İlgili piyasayı 5 strateji + 2 uzmanla analiz eder; tek plan seçer |
| `işlem ver` | Varsayılan taramayı çalıştırır ve uygun kurulum arar |
| `50 analiz et` | 50 piyasayı tarar |
| `100 analiz et` | 100 piyasayı tarar |
| `en iyi 5 işlem` | Tarama sonuçlarından en iyi 5 kurulumu listeler |
| `tüm piyasayı tara` | Desteklenen tüm USDT perpetual piyasalarını tarar |
| `likidite BTC` | BTC likidite seviyelerini gösterir |
| `performans` | Kayıtlı işlem performansını gösterir |
| `öğrenme` | Kayıtlı öğrenme verisini gösterir |
| `yardım` | Komutları listeler |
| `çıkış` | Programdan çıkar |

Tarama süresi piyasa sayısına ve internet bağlantısına göre değişir. Geçerli koşulları sağlayan kurulum yoksa Atlas sinyal üretmeyebilir.

## Order Flow veri akışı

`strategies/orderflow/` altında Order Flow'a özel veri bileşenleri bulunur:

- `gateio_public_stream.py`: Gate.io USDT Futures WebSocket üzerinden public trades, ticker ve `futures.public_liquidates` (`!all`) akışını toplar. `!all` liquidation aboneliği süreç içinde tek bağlantı olarak paylaşılır.
- Order book, OHLCV, ticker ve REST trade verileri Gate.io Futures REST API'den alınır. WebSocket order book sağlamaz; order book kaynağı REST'tir.
- `analytics.py`: gerçekleşen agresör notional'ından CVD ve footprint, REST L2 order book'tan görüntülenen liquidity wall, trade/candle verisinden açıkça proxy olarak etiketlenen absorption kanıtı üretir.
- Trade akışı ve liquidation olayları yalnızca Gate.io'dan gerçekten alındıkları zaman damgalarıyla raporlanır. Geçmiş L2/trade verisi geriye dönük oluşturulamaz.
- WebSocket verisi yoksa Gate.io REST verisi kullanılabilir. Gate.io erişilemezse başka borsaya geçilmez; ilgili feed `UNAVAILABLE` kalır.
- Absorption ve liquidity wall sonuçları kesin emir niyeti değildir: absorption bir çıkarım, wall ise iptal edilebilir görüntülenen derinliktir.

## Canlı SMC ve alt motor ayarları

Canlı taramada yalnız SMC setup üretir. Ortak filtre yön, stop, hedef, tahmini maliyet ve net RR eşiğini (varsayılan 2,0) kontrol eder. Alt motorların desteği bundan sonra değerlendirilir. Eski raporlarda beş stratejinin ayrı sayaçları bulunabilir.

`/motorlar` yeni planlar için etkin hedef sayısını, yön desteği şartını ve çatışma filtresini gösterir. `/istatistik` ve `/motorlar` ortak filtreden geçen fakat motor kontrolünde bekletilen adayları ayrıca sayar. Bu adaylar seçilen işlem sayısına eklenmez.

| Ortam değişkeni | Etkisi |
| --- | --- |
| `ATLAS_SMC_FOUR_TARGETS=1` | Üç yapısal hedefe erken bir kısmi çıkış ekler. Varsayılan üç hedeftir. |
| `ATLAS_SMC_MOTOR_REQUIRE_SUPPORT=1` | SMC yönünde en az bir geçerli motor oyu ister. |
| `ATLAS_SMC_MOTOR_CONFLICT_WAIT=1` | En güçlü karşı oy tabanı geçer veya tabana eşit olur ve en güçlü destekten en az 4 puan yüksekse adayı bekletir. Açıkça kapatılmadıkça yön desteğini de zorunlu kılar. |
| `ATLAS_SMC_MOTOR_GRADUATED_SCORE=1` | Kademeli puanlamayı ve 4 puanlık karşı oy tabanını kullanır. İki motor filtresinden biri açılınca varsayılan olarak etkinleşir. Eski ölçekte taban 8 puandır. |

Her iki motor filtresi de varsayılan olarak kapalıdır. Puan karşılaştırması her yönün en yüksek oyuna dayanır. Ayar değişikliğinden sonra servisi yeniden başlatıp `/motorlar` ile kontrol edin.

Strateji replay'i kronolojik IS/OOS ayrımı ve 5 anchored walk-forward penceresi kullanır; maliyetler ve tarihsel funding verisi mevcut olduğunda aynı yürütme simülatöründen geçirilir. Bunlar gerçek borsa dolumu değildir. Eksik veya kısmi OI/funding verisi açıkça raporlanır; funding geçmişi tam kapsama sahip değilse --persist performans günlüğüne sonuç yazmaz. Order Flow Momentum yalnızca karar zamanından önce arşivlenmiş, taze order-book/trade örnekleri varsa tarihsel olarak ölçülebilir. Liquidation Cascade gerçek likidasyon akışı değil, OI/funding/işlem akışı proxy'sidir. Performans günlüğü aynı kod revizyonu, sembol ve rejim için IS/OOS sonuçlarını ayrı izler. Atlas emir göndermez.

## Backtest

Sanal ortam açıkken proje klasöründe:

```bash
python3 backtest.py --symbol BTC/USDT:USDT --days 7
```

Birden fazla sembol:

```bash
python3 backtest.py --symbols "BTC/USDT:USDT,ETH/USDT:USDT" --days 30
```

Daha büyük veri aralığını parçalara bölerek, eski dönem (IS) ile en yeni dönem (OOS) performansını ayrı ölç:

```bash
python3 backtest.py --symbols "BTC/USDT:USDT,ETH/USDT:USDT" --days 60 --chunk-days 10 --walk-forward
```

Walk-forward raporunda parametreler değiştirilmez. Eski parçalar eğitim/IS, en yeni parçalar dokunulmamış OOS kontrolüdür. Bu bir parametre optimizasyonu değildir. Küçük OOS örneklemi kârlılık kanıtı sayılmaz.

Backtest geçmiş veriyi simüle eder; gerçek piyasa dolumunu veya gelecekteki performansı garanti etmez.

## 5 strateji backtesti

Beş işlem üreticisini ayrı ayrı tarihsel replay ile ölçmek için:

```bash
python3 strategy_backtest.py --symbol BTC/USDT:USDT --days 30 --max-holding-bars 32 --limit-expiry-bars 8
```

Bu replay yalnızca kapanmış mumlarla karar verir; MARKET girişini sonraki 15m açılışında, LIMIT emrini en fazla 8 bar boyunca bekleterek doldurur. Gap-through LIMIT açılışta marketable limit olarak, sınırları içindeki yakın kaçırılmış LIMIT ise aynı kontrollü MARKET fallback kuralıyla ele alınır. Emir dolmadan hedef seviyesi aşılırsa kalan yapısal hedefler yeniden hesaplanır. Dolumdan sonra varsayılan maksimum tutma süresi 32 adet 15m bardır (8 saat); süre dolarsa pozisyon son kapanışta kapatılır. Kısmi TP ağırlıkları yapılandırılabilir; aynı mumda SL ve TP birlikte görülürse SL önce kabul edilir. Komisyon, spread, slippage ve mevcut tarihsel funding maliyeti net R'den düşülür.

Maliyet modeli ve IS/OOS kayıtlarını yerel performans günlüğüne yazmak için açıkça `--persist` ekle:

```bash
python3 strategy_backtest.py --symbol BTC/USDT:USDT --days 30 --persist
```

Performans kayıtları sembol, rejim ve kod revizyonuna göre ayrılır. Kod revizyonu değiştiğinde eski sonuçlar yeni sürümün seçiminde kullanılmaz. Canlı aday seçimini ortak risk filtresi ve merkezi sıralama belirler.

**Tarihsel veri sınırı:** OI ve funding geçmişi Gate.io'in tarihsel uç noktalarından zaman damgasıyla alınır. Veri kapsaması HISTORICAL, PARTIAL veya UNAVAILABLE olarak raporlanır. Funding ödemeleri pozisyon yönüne göre modellenir; olumsuz debiler maliyete yazılır, olumlu krediler muhafazakâr biçimde kazanç sayılmaz. Kısmi funding geçmişiyle sonuç üretilebilir ancak bu sonuç strateji terfisi için kalıcı performans günlüğüne yazılmaz. Geçmiş order-book/taker-trade snapshot'ları geriye dönük üretilemez; Order Flow Momentum yalnızca yerel arşivde karar anından önce mevcut olan taze örneklerle ölçülür.


## Motor katkısı (ablation)

Uzman motorların kararı ve örneklenmiş tek işlem sonucunu nasıl etkilediğini ölçmek için:

```bash
python3 motor_ablation.py --symbol BTC/USDT:USDT --days 14 --samples 3
```

Rapor her motoru aynı karar anlarında tek tek devre dışı bırakır; karar/plan değişimini ve ortak SMC yürütme simülatörüyle hesaplanan örnek net-R farkını gösterir. Bu, tam portföy backtesti veya nedensel kârlılık kanıtı değildir. Varsayılan örnekler yüklenen tarih aralığına eşit yayılır. Sabit aralık istersen --step 96 kullan.

## Güncelleme

```bash
cd ~/Atlas
git pull --ff-only origin main
source venv/bin/activate
python -m pip install -r requirements.txt
```

## Sorun giderme

**`atlas: command not found`**

```bash
cd ~/Atlas
source venv/bin/activate
./atlas
```

**`No module named ...`**

```bash
cd ~/Atlas
source venv/bin/activate
python -m pip install -r requirements.txt
```


## Demo forward doğrulaması

Backtest ve motor ablation raporları gerçek zamanlı forward test yerine geçmez. Atlas otomatik emir göndermez; bu nedenle canlı/demoda gerçekleşen dolum, spread, kayma ve funding sonuçları henüz otomatik olarak doğrulanmış sayılmaz. Mikro yapı arşivi yalnızca Atlas çalışırken yeni snapshot biriktirir; geçmiş L2 verisini geriye dönük oluşturmaz. Strateji terfisi veya gerçek sermaye kullanımı öncesinde demo ortamında yeterli sayıda kapanmış sinyalin gerçek zamanlı takibi ve sonuçlarının maliyet sonrası karşılaştırılması gerekir.

## Güvenlik

- Analiz için borsa API anahtarı girme; Atlas'ın normal kullanımında gerekmez.
- Gerçek API anahtarı, parola veya kişisel erişim bilgilerini depoya yükleme.
- Sinyaller yatırım tavsiyesi değildir ve kâr garantisi vermez.
- Önce demo ortamında doğrula. Kaldıraçlı işlemlerde sermayenin tamamı kaybedilebilir.

## Tarihsel doğrulama, funding ve mikro yapı arşivi

Beş işlem stratejisinin tarihsel karşılaştırması:

```bash
python3 strategy_backtest.py --symbol BTC/USDT:USDT --days 30
```

- Rapor, 5 ardışık test pencereli anchored walk-forward sonuçlarını IS/OOS sonuçlarından ayrı gösterir.
- Gate.io'in tarihsel OI ve funding uç noktaları destekleniyorsa zaman damgalı seriler yüklenir. Funding ödemesi pozisyon yönüne göre net R'ye yansıtılır.
- Funding geçmişi alınamazsa `--persist` sonuçları performans günlüğüne yazmaz. Eksik maliyetli örnekler strateji seçiminde kullanılamaz.
- Canlı order-book ve recent-trade örnekleri yerel olarak `data/microstructure/` altında JSONL arşivine kaydedilir.
- Salt-okunur Relative Strength uzmanı, BTC/ETH beta-adjusted residual alpha kullanır. İsteğe bağlı sektör/peer grubu `ATLAS_SECTOR_PEERS_JSON` ile tanımlanır; örnek: `{"SOL":["AVAX/USDT:USDT","ADA/USDT:USDT"]}`. Bilinmeyen coinlere otomatik sektör etiketi uydurulmaz.
- Order Flow Momentum, agresif alış/satış akışı fiyatı ilerletemediğinde ve karşı tarafta derinlik varsa absorption proxy üretir. Bu, gerçek kuyruk yenilenmesi veya gizli emir kanıtı değildir. Kapatmak için `ATLAS_MICROSTRUCTURE_ARCHIVE_ENABLED=0` ayarlayın.
- Geçmiş order-book verisi geriye dönük üretilemez. Order-flow replay yalnızca karar zamanından önce arşivlenmiş ve tazeliği doğrulanmış örnekleri kullanır. Arşiv oluşana kadar bu motorun tarihsel performansı ölçülmüş sayılmaz.
- Arşiv her sembol için varsayılan 5 MiB ve 7 gün ile sınırlandırılır. İhtiyaca göre ATLAS_MICROSTRUCTURE_ARCHIVE_MAX_BYTES ve ATLAS_MICROSTRUCTURE_ARCHIVE_RETENTION_DAYS ayarlanabilir.
- Salt-okunur Liquidation Cascade uzmanı, gerçek liquidation-event akışı değildir; tarihsel OI/funding ve varsa arşivlenmiş trade-flow ile sınırlı bir proxy'dir.

Komisyon, spread ve slippage hâlâ parametreli yürütme varsayımlarıdır; gerçek emir gerçekleşme fiyatı değildir. Walk-forward çıktısı kârlılık garantisi veya parametre optimizasyonu anlamına gelmez.


### Ortak analiz servisleri

- `shared/analysis_services.py`: OHLCV doğrulama, seri çıkarımı, EMA, Wilder ATR/ADX, RSI, VWAP, Bollinger, yönsel hareket ve mum anatomisi gibi strateji-nötr hesaplamaların tek kaynağıdır.
- `shared/analysis_context.py`: her `SevenStrategyLab.analyze()` çağrısında izole bir memoization bağlamı açar. Aynı kapanmış mum nesneleri ve parametrelerle istenen hesaplamalar stratejiler arasında yeniden kullanılabilir; yeni sembol/snapshot analizinde cache temiz başlar.
- `strategy_lab.py` bu servisleri eski yardımcı adlarıyla dışa aktarmaya devam eder; böylece strateji adaptörlerinin uyumluluğu korunurken hesaplama sahipliği `shared/` katmanına taşınır.

- `shared/market_structure_services.py`: trend structure, displacement, volatility regime, breakout acceptance, statistical deviation and RSI divergence evidence. The SMC package continues to own its SMC-specific submotors; generic structure/displacement evidence is shared.
- `shared/microstructure_services.py`: timestamped CVD, liquidation-event validation, beta stability and relative-volume calculations. The legacy top-level modules remain compatibility re-exports, while strategy generators import the shared implementations through the lab.

## Killzone seans analizi

New York yerel saatine göre Asia, London, NY AM, London Close, NY Lunch ve NY PM
seanslarını izleyen isteğe bağlı SMC genişletmesini açmak için `.env` içinde
`ATLAS_KILLZONE_ENABLED=1` kullan. Varsayılan değer `0`. Canlı akışta
tek setup üreticisi SMC’dir. Killzone etkin seans dışında karar vermez;
normal SMC analizi ve geçmiş seans likiditesi görünümü devam eder.

Saatleri 15 dakikalık mum sınırlarına hizalayarak değiştirebilirsin.

```dotenv
ATLAS_KILLZONE_ENABLED=1
ATLAS_KILLZONE_WINDOWS=ASIA=20:00-00:00,LONDON=02:00-05:00,NY_AM=07:00-10:00,LONDON_CLOSE=10:00-12:00,NY_LUNCH=12:00-13:30,NY_PM=13:30-16:00
ATLAS_KILLZONE_SILVER_WINDOWS=SB_LONDON=03:00-04:00,SB_NY_AM=10:00-11:00,SB_NY_PM=14:00-15:00
```

Telegram'da `/killzone` takvimi, `/killzone BTC` sembolün seans ve likidite
durumunu Türkiye saatiyle gösterir. `/motorlar` ve `/istatistik`, Killzone'u
SMC alt modeli olarak raporlar. İşlem takibi mevcut Telegram komutlarıyla
başlar. Seans ve likidite analizi kapalı 15M mumları kullanır. Model koşulu
bulunursa Atlas Gate.io’dan kapalı 5M mumlarla seans gözlemini doğrular.
Aynı yöndeki seans seviyesi mevcut bir SMC bölgesinin içindeyse, SMC’nin
LIMIT giriş fiyatına karar öncesi katkı verir. Killzone ayrı bir aday, yön,
stop veya hedef üretmez ve risk kontrollerini değiştirmez. Önceki bağımsız
Killzone teklifleri yeni takibe açılmaz; önceden takibe alınan işlemler korunur.
Telegram takibi stopu TP2 sonrasında girişe taşır.

Gate.io 5M ve 15M önbelleğiyle açık ve kapalı ayarları karşılaştır:

```bash
python strategy_backtest.py --symbol BTC/USDT:USDT --compare-killzone-cached 36
```

Veri akışı, alt modeller ve ölçüm sınırlamaları
[güncel mimari belgesinde](docs/CURRENT_ARCHITECTURE.md#killzone-session-context).

[15M ve 5M replay sonuçları](docs/KILLZONE_15M_5M_REPLAY.md)

### SMC yapısal stopu

Normal SMC, POI dışındaki geçerli 15M ve 4H swing seviyelerini veya
doğrulanmış sweep iğnesini korur. Killzone için aynı stop politikası,
5M ve 15M seans yapısına uygulanır. Varsayılan ayarlar
`ATLAS_SMC_MIN_STOP_ATR_MULTIPLIER=1.25` ve
`ATLAS_SMC_STOP_STRUCTURE_BUFFER_ATR=0.30`. Yapısal stop değişirse
hedefler ve net risk/getiri ortak filtrede yeniden değerlendirilir.

### Strateji ve Killzone üretim denetimi

Yerel Gate mum, fiyat adımı ve funding arşiviyle her stratejinin üretim,
eleme ve işlem sonucunu ayrı incelemek için:

```bash
python model_funnel_audit.py --symbol BTC/USDT:USDT --start 2026-07-01 --end 2026-08-01 --samples 84 --cache-dir /path/to/gate-cache --output audit.json
```

Bu komut veri indirmez ve işlem açmaz. `--no-killzone` aynı örneklerde normal
stratejileri çalıştırır. Arşiv dosyaları ve ölçüm sınırlamaları
[model denetim raporunda](docs/MODEL_FUNNEL_AUDIT_2026_11.md) açıklanır.

Killzone kırılım girişinin seans seviyesine göre konum kontrolü ve
[Mayıs bağımsız dönem karşılaştırması](docs/BREAKOUT_ACCEPTANCE_2026_12.md).

[Rejim ve geçmiş performans kanıtı denetimi](docs/REGIME_EVIDENCE_2026_12.md):
yüksek volatilitede trend bağlamı korunur; geçmiş performans puanı için
örneklem dışı sonuçların dağılımı da değerlendirilir. Son bağımsız dönem
incelemesi negatiftir; kârlılık kanıtlanmış değildir.

[Doğrulama sınırları ve stop sonrası fiyat denetimi](docs/VALIDATION_BOUNDARIES_2026_12.md):
dönem sınırını aşan işlemler bağımsız doğrulama ve öğrenmeden ayrılır;
`trade_path_audit.py` stop sonrası hedefe dönüşleri sonucu değiştirmeden ölçer.

Mean Reversion stop düzeltmesinin Mart, Nisan ve Kasım dönemlerindeki işlem bazlı karşılaştırması [fitil ve stop incelemesinde](docs/REJECTION_WICK_AUDIT.md) yer alır.
