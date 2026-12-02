# Nova Backend

Quart tabanlı Nova AI backend'i. Flutter uygulaması (`D:\Nova_app`) ile konuşur:
SSE sohbet, kullanıcı durumu, Plus aboneliği, gece görevleri (night shift),
sohbet paylaşımı ve oda davet sayfaları.

## Hızlı başlangıç

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # değerleri doldur
python app.py
```

Üretimde:

```powershell
hypercorn app:app --bind 0.0.0.0:$env:PORT
```

> Not: `venv/` klasörü bu depoda eski/bayat olabilir. Yeni bir sanal ortam
> oluşturup `requirements.txt` ile kurulum yapmanız önerilir.

## Uçlar (endpoints)

### Genel
| Metot | Yol | Açıklama |
| --- | --- | --- |
| GET | `/` | Kısa durum metni |
| GET | `/api/health` · `/health` | JSON sağlık kontrolü |
| GET | `/api/min_version` | Zorunlu/güncel uygulama sürümü |
| GET | `/.well-known/assetlinks.json` | Android App Links doğrulaması |

### Sohbet
| Metot | Yol | Açıklama |
| --- | --- | --- |
| POST | `/api/chat` | Sohbet. `stream: true` veya `Accept: text/event-stream` ile SSE |
| GET | `/api/history?userId=&chatId=` | Sunucu tarafı sohbet geçmişi |
| POST | `/api/delete_chat` | Sohbet geçmişini sil |
| GET | `/api/user_status?userId=` | Plan, kota ve limit bilgisi |
| WS | `/ws/chat` | Eski WebSocket sohbet akışı |

`/api/chat` gövdesi:

```json
{
  "userId": "fb_xxx",
  "currentChat": "chat_1",
  "message": "Merhaba",
  "image": "data:image/jpeg;base64,...",
  "history": [{"role": "user", "content": "..."}],
  "stream": true
}
```

SSE olayları:

```
data: {"type":"status","text":"Araştırılıyor..."}
data: {"type":"token","text":"Merhaba"}
data: {"type":"night_shift_created","task":{...}}
data: [DONE]
```

Limit aşıldığında `429` (veya SSE akışında `status` + `token` mesajı) döner ve
`Retry-After`, `X-RateLimit-*` başlıkları eklenir.

### Paylaşım
| Metot | Yol | Açıklama |
| --- | --- | --- |
| POST | `/api/share_chat` | Sohbeti paylaş, link üret |
| GET | `/share/<id>` | HTML paylaşım sayfası (`Accept: application/json` ile JSON) |
| GET | `/join/<oda_kodu>` | Oda davet sayfası (uygulamaya yönlendirir) |

### Gece görevleri
| Metot | Yol | Açıklama |
| --- | --- | --- |
| POST | `/api/night_shift/create` | Doğal dilden görev oluştur |
| GET | `/api/night_shift/list?userId=` | Kullanıcının görevleri |
| GET | `/api/night_shift/status?id=` | Görev detayı |
| POST | `/api/night_shift/cancel` | Görevi iptal et |
| GET | `/api/night_shift/report?id=` | Rapor metni (PDF istemcide üretilir) |
| WS | `/ws/night_shift` | Canlı görev güncellemeleri |

WebSocket istemcileri `?userId=` ile bağlanırsa yalnızca kendi görevlerini alır.
Parametresiz bağlanan eski istemciler geriye dönük uyumluluk için tüm görev
güncellemelerini alır.

### Plus
| Metot | Yol | Açıklama |
| --- | --- | --- |
| GET | `/api/plus/status?userId=` | Plus durumu |
| GET | `/api/admin/plus/list` | Plus listesi (admin) |
| POST | `/api/admin/plus/grant` | Plus ver (admin) |
| POST | `/api/admin/plus/revoke` | Plus kaldır (admin) |

Admin uçları `X-Admin-Token: <ADMIN_TOKEN>` başlığı ister. `ADMIN_TOKEN` boşsa
bu uçlar `503` döner.

Plus verme örneği:

```powershell
curl -X POST https://HOST/api/admin/plus/grant `
  -H "Content-Type: application/json" `
  -H "X-Admin-Token: $env:ADMIN_TOKEN" `
  -d '{"userId":"fb_xxx","days":30}'
```

`days: -1` süresiz Plus demektir. `PLUS_OWNER_IDS` içindeki kullanıcılar her
zaman sınırsızdır.

## Planlar ve limitler

| | Free | Plus | Owner |
| --- | --- | --- | --- |
| Günlük mesaj | 40 | 300 | sınırsız |
| Dakikalık mesaj | 8 | 30 | 8/30 |
| Min. istek aralığı | 0.8 sn | 0.2 sn | — |
| Çıktı token | 800 | 1600 | plana göre |
| Geçmiş mesaj | 8 | 16 | plana göre |
| Gece görevi / gün | 1 | 3 | sınırsız |
| Görsel boyutu | 10 MB | 16 MB | plana göre |

Ek korumalar:

- IP başına 40 istek/dk, 300 istek/gün
- Kullanıcı başına 2, toplam 24 eşzamanlı istek
- Günlük toplam 5000 istek tavanı (`GLOBAL_DAILY_REQUESTS`)
- 10 dakikalık yanıt cache'i (geçmiş + özel talimat + plan anahtara dahil)
- Girdi/geçmiş/görsel boyutu üst sınırları

Tüm değerler ortam değişkenleriyle değiştirilebilir; `.env.example` dosyasına
bakın.

## Kalıcı veri dosyaları

`chat_history.json`, `cache.json`, `tokens.json`, `shared_chats.json`,
`night_shift_tasks.json`, `plus_users.json`, `usage.json`

Bu dosyalar `.gitignore` içindedir. Yedeklerken bunları dahil edin.

## Notlar

- Bildirim/push sistemi backend'den kaldırıldı; bildirimler uygulama içinde
  yönetilir.
- PDF raporu istemci tarafında (`night_shift_service.dart`) üretilir; backend
  yalnızca rapor metnini döner.
- Sohbet yanıtları sırasıyla **DeepSeek → Gemini → ücretsiz yedek sağlayıcı**
  (OpenRouter/Groq; `.env.example`'da `OPENROUTER_API_KEY` / `GROQ_API_KEY`)
  denenir; cache isabetinde API çağrısı yapılmaz. Tüm sağlayıcılar düşerse
  `/api/health` içindeki `model_last_error` alanı sebebi gösterir.
