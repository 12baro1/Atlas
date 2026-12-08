# Gate gerçekleşen işlemleri gösterme

`/gercekislemler` yalnızca botla birebir Telegram sohbetinde çalışır. Hesabı sorguladığında Gate'teki USDT perpetual açık pozisyonlarını, bekleyen normal emirleri ve son 10 gerçekleşen dolumu okur. Alış/satışların açılış veya kapanış olduğuna Gate'in doldurduğu alanlarla karar verir; bilinmiyorsa açılış/kapanış diye etiketlemez. Komisyon, Gate'in döndürdüğü doluma ait değerdir. Koşullu emirler ve fonlama bu görünümde yoktur. Hesap verileri Atlas sinyal sonuçlarına veya kazanma oranına eklenmez ve yalnız sembol benziyor diye setupla ilişkilendirilmez.

## Kurulum (yalnızca canlı VPS'te)

1. Gate API v4 yönetiminden ayrı bir anahtar oluştur. Yalnızca **Perpetual Contract: Read-only** seç. Diğer izinleri kapalı tut, anahtarı VPS'in dış IP adresiyle sınırla. [Gate izin ve imza açıklaması](https://www.gate.com/docs/developers/apiv4/en/#apiv4-permissions).
2. Atlas'ın mevcut Telegram grubuyla olan bağlantısını değiştirme. Botla birebir sohbet aç ve bir mesaj gönder. Özel sohbet kimliğini bilmiyorsan bu mesajın ardından VPS'te `journalctl --user -u atlas.service --since '1 minute ago' --no-pager -o cat | grep 'Telegram update received'` çıktısında kendi yeni özel mesajın için pozitif, birbirine eşit `chat_id` ve `sender_id` değerini kontrol et.
3. `~/Atlas/.env` dosyasında aşağıdaki anahtarları birer kez ayarla. Dosya yalnız servis hesabı tarafından okunabilsin (`chmod 600 ~/Atlas/.env`). Değerleri hiçbir sohbete, komut satırı argümanına veya Git'e koyma.

```dotenv
ATLAS_GATE_READ_ENABLED=1
ATLAS_GATE_READ_CHAT_ID=<pozitif özel sohbet kimliğin>
ATLAS_GATE_READ_KEY=<Gate sadece-okuma anahtarı>
ATLAS_GATE_READ_SECRET=<Gate sadece-okuma secret>
```

4. `systemctl --user restart atlas.service` sonrasında Telegram'da botla birebir sohbette `/gercekislemler` yaz. Grup veya başka kullanıcılar bu komutla hesabı sorgulayamaz. `/islemler` mevcut Atlas sinyal takibi olarak kalır.

Sadece sabit Gate HTTPS adresine GET çağrıları yapılır. Mod varsayılan olarak kapalıdır; hiçbir emir yazma veya para transferi işlevi yoktur. Kapatmak için `ATLAS_GATE_READ_ENABLED=0` yapıp servisi yeniden başlat. Artık kullanmayacaksan anahtarı Gate ekranından iptal et.

### Kapanan pozisyon maliyeti
`GET /futures/usdt/position_close`, Gate'in kapattığı pozisyonlar için `pnl_fee`
ve `pnl_fund` değerlerini ayrı okur. Bunlar işaretli PnL bileşenleridir; net
komisyon + fonlama maliyeti ikisinin toplamının ters işaretidir. Pozitif maliyet
masrafı, negatif maliyet net iadeyi/geliri gösterir. İkisinden biri eksikse toplam
doğrulanmamış gösterilir. Gate'in net PnL değeri olduğu gibi kalır, masraf tekrar
düşülmez. Kayıtlar Atlas sinyalleriyle eşleştirilmez; dolum fiyatının etkisi
komisyon veya fonlamadan ayrıdır ve ek tahmini spread/kayma yazılmaz.
