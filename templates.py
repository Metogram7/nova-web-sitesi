"""Static HTML pages for shared chat view and room join."""

import html


STORE_URL = "https://play.google.com/store/apps/details?id=com.novawebb.app"


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _intent_url(fallback_url: str) -> str:
    encoded = fallback_url.replace(":", "%3A").replace("/", "%2F").replace("?", "%3F").replace("=", "%3D")
    return f"intent://open#Intent;scheme=novawebb;package=com.novawebb.app;S.browser_fallback_url={encoded};end"


# ============================================================
# YASAL SAYFALAR (Gizlilik / Koşullar / Hesap Silme)
# Play Console politika görevleri için zorunlu sayfalar.
# ============================================================
def _legal_page(title: str, body: str, contact_email: str) -> str:
    t = _esc(title)
    mail = _esc(contact_email)
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{t} — Nova AI</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:#090e1c;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;line-height:1.7}}
.wrap{{max-width:760px;margin:0 auto;padding:32px 20px 70px}}
h1{{font-size:24px;margin-bottom:6px;color:#38bdf8}}
.meta{{font-size:12px;color:#334155;margin-bottom:24px}}
h2{{font-size:16px;margin:26px 0 8px;color:#f1f5f9}}
p,li{{font-size:14px;color:#94a3b8;margin-bottom:8px}}
ul{{padding-left:20px}}
a{{color:#38bdf8}}
.footer{{margin-top:36px;padding-top:16px;border-top:1px solid #1a2744;font-size:13px;color:#475569}}
</style>
</head>
<body>
<div class="wrap">
<h1>{t}</h1>
<div class="meta">Son güncelleme: 17 Aralık 2026 &nbsp;·&nbsp; Nova AI (com.novawebb.app) &nbsp;·&nbsp; Uygulama yayımcısı: <b>Metogram7</b> &nbsp;·&nbsp; <a href="{STORE_URL}">Google Play'de Nova AI</a></div>
<p style="font-size:13px;color:#94a3b8;margin-bottom:18px">Bu sayfa, <b>Nova AI</b> Android uygulaması (<code>com.novawebb.app</code>) tarafından sağlanan resmî hesap silme sayfasıdır. Uygulama yayımcısı: <b>Metogram7</b>.</p>
{body}
<div class="footer">Soruların için: <a href="mailto:{mail}">{mail}</a></div>
</div>
</body>
</html>"""


def privacy_html(contact_email: str) -> str:
    body = """
<h2>Topladığımız bilgiler</h2>
<ul>
<li><b>Profil bilgileri:</b> Kullanıcı adı, görünen isim, avatar (emoji/renk) ve e-posta adresi.</li>
<li><b>Sohbet verileri:</b> Nova AI ile yazışmaların ve sohbet odalarındaki mesajların (uygulama içinde ya da sunucuda saklanır).</li>
<li><b>Cihaz verileri:</b> FCM bildirim token'ı, uygulama sürümü ve reklam kimliği (yalnızca reklam gösterimi için).</li>
<li><b>İzinler:</b> Mikrofon (sesli asistan), kamera (canlı görüşme), bildirim izinleri. Bu izinler yalnızca ilgili özellik kullanılırken istenir.</li>
</ul>
<h2>Bilgilerin kullanımı</h2>
<ul>
<li>Servisin çalışması, sohbetlerin senkronize edilmesi ve bildirim gönderilmesi.</li>
<li>Reklam gösterimi (Google AdMob) ve kullanım istatistikleri.</li>
<li>Güvenlik, kötüye kullanımı önleme ve içerik moderasyonu (şikayetlerin incelenmesi).</li>
</ul>
<h2>Üçüncü taraflar</h2>
<p>Verilerin bir kısmı Firebase (Google), AdMob ve yapay zeka modeli sağlayıcıları tarafından işlenir. Bu tarafların gizlilik politikaları geçerlidir.</p>
<h2>Veri saklama ve silme</h2>
<p>Veriler, hesabın aktif olduğu süre boyunca saklanır. Hesabını sildiğinde profil, sohbet ve yedek verilerin kalıcı olarak silinir. Hesabını uygulamadan silemediğinde <a href="/account/delete">hesap silme talebi</a> sayfasından talep oluşturabilirsin.</p>
<h2>İletişim</h2>
<p>Gizlilikle ilgili soruların için iletişim adresine yazabilirsin.</p>"""
    return _legal_page("Gizlilik Politikası", body, contact_email)


def terms_html(contact_email: str) -> str:
    body = """
<h2>Kabul</h2>
<p>Nova AI'ı kullanarak bu koşulları kabul etmiş olursun. Kabul etmiyorsan uygulamayı kullanmamalısın.</p>
<h2>Kullanıcı içeriği</h2>
<ul>
<li>Sohbet odalarında paylaştığın içeriklerden sen sorumlusun.</li>
<li>Yasa dışı, hakaret içeren, taciz eden, müstehcen veya üçüncü tarafların haklarını ihlal eden içerik paylaşmak yasaktır.</li>
<li>Yapay zeka yanıtlarında rahatsız edici içerik görürsen uygulama içinden bildirebilirsin.</li>
</ul>
<h2>Moderasyon</h2>
<p>Şikayet edilen içerik ve kullanıcılar incelenir; gerekli görülürse içerik kaldırılır, kullanıcı uyarılır veya engellenir.</p>
<h2>Hesap</h2>
<p>Hesabını uygulama içinden (Profil &gt; Hesabını Sil) ya da <a href="/account/delete">hesap silme</a> sayfasından silebilirsin. Silme işlemi geri alınamaz.</p>
<h2>Sorumluluk sınırı</h2>
<p>Uygulama "olduğu gibi" sunulur. Yapay zeka yanıtları hatalı olabilir; önemli konularda doğrulama yapman önerilir.</p>"""
    return _legal_page("Kullanım Koşulları", body, contact_email)


def account_delete_html(contact_email: str) -> str:
    body = """
<h2>Nasıl silebilirim?</h2>
<ul>
<li><b>Uygulama içi (önerilen):</b> Nova AI'da Profil &rarr; <b>Hesabını ve Verilerini Sil</b> bölümüne giderek tüm verilerini kalıcı olarak silebilirsin.</li>
<li><b>Web:</b> Uygulamaya erişemiyorsan aşağıdaki formu doldur. Talebin en geç <b>30 gün</b> içinde işlenir ve silme tamamlandığında sana e-posta ile bilgi verilir.</li>
</ul>
<h2>Silinen veriler</h2>
<p>Hesabını sildiğinde şu veriler kalıcı olarak silinir:</p>
<ul>
<li><b>Profil verileri:</b> Kullanıcı adı, görünen isim, avatar (emoji/renk) ve profil fotoğrafı.</li>
<li><b>Hesap verileri:</b> E-posta adresi ve Firebase hesap kaydı (kimlik doğrulama verisi).</li>
<li><b>Sohbet verileri:</b> Nova AI yazışma geçmişin, sohbet odalarındaki mesajların ve paylaşılan sohbet bağlantıların.</li>
<li><b>Cihaz ve bildirim verileri:</b> Bildirim token'ı, uygulama içi tercihler ve yerel cihaz kopyaları.</li>
<li><b>Katılım verileri:</b> Üyesi olduğun sohbet odalarındaki üyelik, varlık (presence) ve yazıyor bilgisi.</li>
</ul>
<h2>Saklama süreleri</h2>
<ul>
<li><b>Uygulama içi silme:</b> işlem anında başlar, veriler sunucudan ve cihazdan hemen kaldırılır.</li>
<li><b>Web talebi:</b> talebin alınmasından itibaren en geç <b>30 gün</b> içinde tamamlanır.</li>
<li><b>Yedekler:</b> sunucu yedeklerinde kalan kopyalar en fazla <b>35 gün</b> içinde otomatik olarak temizlenir.</li>
<li><b>Yasal saklama:</b> yasal zorunlulukla saklanması gereken hesap veya ödeme kaydı bulunmamaktadır (Google Play satın alma kayıtları Google tarafından tutulur, bizim sunucumuzda barındırılmaz).</li>
</ul>
<form onsubmit="return submitReq(event)">
  <label>E-posta adresin</label><br>
  <input id="email" type="email" required placeholder="ornek@mail.com" style="width:100%;padding:12px;margin:6px 0 14px;border-radius:10px;border:1px solid #1e3a5f;background:#0f172a;color:#e2e8f0"><br>
  <label>Kullanıcı adın (varsa)</label><br>
  <input id="handle" type="text" placeholder="@kullanici_adi" style="width:100%;padding:12px;margin:6px 0 18px;border-radius:10px;border:1px solid #1e3a5f;background:#0f172a;color:#e2e8f0"><br>
  <button type="submit" style="width:100%;padding:14px;border:none;border-radius:12px;background:linear-gradient(135deg,#38bdf8,#0ea5e9);color:#090e1c;font-weight:800;cursor:pointer">Hesabımı Sil</button>
</form>
<p id="result" style="margin-top:14px;color:#38bdf8;display:none"></p>
<script>
async function submitReq(e){{
  e.preventDefault();
  try{{
    const r = await fetch('/api/account_delete_request', {{
      method:'POST', headers:{{'Content-Type':'application/json'}},
      body: JSON.stringify({{email: document.getElementById('email').value, handle: document.getElementById('handle').value}})
    }});
    const d = await r.json();
    const el = document.getElementById('result');
    el.style.display='block';
    el.textContent = d.success
      ? 'Talebin alındı. Silme işlemi en geç 30 gün içinde tamamlanacak.'
      : 'Hata: ' + (d.error || 'Talep gönderilemedi.');
    if(d.success) e.target.reset();
  }}catch(err){{
    const el = document.getElementById('result');
    el.style.display='block';
    el.textContent = 'Bağlantı hatası, tekrar dene.';
  }}
  return false;
}}
</script>"""
    return _legal_page("Hesap Silme", body, contact_email)


def shared_chat_html(share_id: str, data: dict) -> str:
    title = _esc(data.get("title") or "Nova AI Sohbeti")
    created = _esc((data.get("created_at") or "")[:10])
    messages = data.get("messages") or []
    user_name = _esc(data.get("user_name") or "Kullanıcı")
    expires_at = _esc((data.get("expires_at") or "")[:10])

    msgs_html = ""
    for msg in messages:
        sender = msg.get("sender", "user")
        raw_text = msg.get("text")
        if raw_text is None:
            raw_text = msg.get("message", "")
        text = _esc(raw_text).replace("\n", "<br>")
        is_nova = sender in ("bot", "nova")
        bg = "#1a2744" if is_nova else "#151f35"
        border = "#38bdf8" if is_nova else "#8b5cf6"
        label = "🤖 Nova AI" if is_nova else f"👤 {user_name}"
        msgs_html += f"""
        <div style="margin:10px 0;padding:14px 16px;background:{bg};border-left:3px solid {border};border-radius:0 10px 10px 0;">
          <div style="color:{border};font-size:11px;font-weight:bold;margin-bottom:6px;text-transform:uppercase;letter-spacing:1px">{label}</div>
          <div style="color:#e2e8f0;font-size:14px;line-height:1.65;">{text}</div>
        </div>"""

    open_app_url = _intent_url(STORE_URL)
    expiry_note = f" &nbsp;·&nbsp; ⏳ {expires_at} tarihine kadar" if expires_at else ""

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} — Nova AI</title>
<meta property="og:title" content="{title}">
<meta property="og:description" content="Nova AI ile yapılmış sohbeti görüntüle — nova-chat-d50f.onrender.com">
<meta property="og:url" content="https://nova-chat-d50f.onrender.com/share/{_esc(share_id)}">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:#090e1c;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;min-height:100vh}}
.wrap{{max-width:720px;margin:0 auto;padding:20px 16px 70px}}
.hdr{{text-align:center;padding:30px 0 22px;border-bottom:1px solid #1a2744;margin-bottom:22px}}
.logo{{font-size:26px;font-weight:900;color:#38bdf8;letter-spacing:7px;margin-bottom:4px}}
.sub{{font-size:11px;color:#334155;letter-spacing:2px}}
.badge{{display:inline-block;background:#0f2040;color:#38bdf8;padding:4px 12px;border-radius:20px;font-size:10px;font-weight:bold;letter-spacing:2px;margin-bottom:10px}}
.chat-title{{font-size:17px;font-weight:bold;color:#f1f5f9;margin:10px 0 4px}}
.meta{{font-size:11px;color:#334155;margin-bottom:18px}}
.open-app-bar{{position:sticky;top:0;z-index:99;background:#090e1c;border-bottom:1px solid #1e3a5f;
              padding:10px 16px;display:flex;align-items:center;justify-content:space-between;gap:12px}}
.btn-open{{display:inline-block;padding:10px 22px;border-radius:12px;
           background:linear-gradient(135deg,#38bdf8,#0ea5e9);
           color:#090e1c;font-size:14px;font-weight:900;text-decoration:none;
           box-shadow:0 4px 18px rgba(56,189,248,.3);white-space:nowrap}}
.btn-store-sm{{display:inline-block;padding:10px 16px;border-radius:12px;
              border:1.5px solid #1e3a5f;color:#64748b;
              font-size:13px;font-weight:700;text-decoration:none;white-space:nowrap}}
.footer{{text-align:center;margin-top:40px;padding-top:18px;border-top:1px solid #1a2744}}
.footer a{{color:#38bdf8;text-decoration:none;font-weight:bold;font-size:14px}}
</style>
</head>
<body>
<div class="open-app-bar">
  <span style="color:#94a3b8;font-size:13px">Bu sohbet Nova AI'a ait</span>
  <div style="display:flex;gap:8px">
    <a href="{open_app_url}" class="btn-open">📱 Uygulamada Aç</a>
    <a href="{STORE_URL}" class="btn-store-sm">İndir</a>
  </div>
</div>
<div class="wrap">
  <div class="hdr" style="padding-top:20px">
    <div class="logo">NOVA AI</div>
    <div class="sub">NOVA AI</div>
  </div>
  <div class="badge">PAYLAŞILAN SOHBET</div>
  <div class="chat-title">{title}</div>
  <div class="meta">📅 {created} &nbsp;·&nbsp; 👁 {_esc(data.get('view_count', 1))} görüntülenme &nbsp;·&nbsp; 💬 {len(messages)} mesaj{expiry_note}</div>
  {msgs_html}
  <div class="footer">
    <p style="color:#334155;font-size:12px;margin-bottom:14px">Nova AI ile oluşturuldu</p>
    <a href="{STORE_URL}">📱 Nova AI'ı İndir</a>
  </div>
</div>
</body>
</html>"""


def join_room_html(room_code: str) -> str:
    code = _esc((room_code or "").strip().upper())
    fallback = STORE_URL.replace(":", "%3A").replace("/", "%2F").replace("?", "%3F").replace("=", "%3D")
    intent_url = (
        f"intent://join/{code}#Intent;scheme=novawebb;package=com.novawebb.app;"
        f"S.browser_fallback_url={fallback};end"
    )

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nova — Odaya Katıl</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{height:100%}}
body{{background:#090e1c;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
     display:flex;align-items:center;justify-content:center;min-height:100vh;padding:24px}}
.wrap{{max-width:380px;width:100%;text-align:center}}
.logo{{font-size:13px;font-weight:700;color:#334155;letter-spacing:4px;margin-bottom:40px}}
.avatar{{width:80px;height:80px;background:linear-gradient(135deg,#38bdf8,#8b5cf6);
         border-radius:24px;display:flex;align-items:center;justify-content:center;
         font-size:36px;margin:0 auto 20px}}
h1{{font-size:22px;font-weight:800;color:#f1f5f9;margin-bottom:8px}}
.desc{{color:#64748b;font-size:14px;margin-bottom:32px;line-height:1.5}}
.code-box{{background:#0f172a;border:1.5px solid #1e3a5f;border-radius:16px;
           padding:16px 20px;margin-bottom:32px;display:inline-block}}
.code-lbl{{font-size:10px;color:#334155;letter-spacing:3px;margin-bottom:4px}}
.code-val{{font-size:28px;font-weight:900;color:#38bdf8;letter-spacing:6px}}
.btn-join{{display:block;width:100%;padding:18px;border-radius:16px;
           background:linear-gradient(135deg,#38bdf8,#0ea5e9);
           color:#090e1c;font-size:17px;font-weight:900;text-decoration:none;
           box-shadow:0 8px 32px rgba(56,189,248,.35);
           transition:transform .15s,box-shadow .15s;margin-bottom:12px}}
.btn-join:active{{transform:scale(0.97);box-shadow:0 4px 16px rgba(56,189,248,.2)}}
.btn-store{{display:block;width:100%;padding:14px;border-radius:16px;
            border:1.5px solid #1e3a5f;color:#38bdf8;
            font-size:14px;font-weight:700;text-decoration:none;
            transition:border-color .15s}}
.btn-store:active{{border-color:#38bdf8}}
.hint{{font-size:11px;color:#1e3a5f;margin-top:20px}}
</style>
</head>
<body>
<div class="wrap">
  <div class="logo">NOVA AI</div>
  <div class="avatar">💬</div>
  <h1>Sohbet Odası Daveti</h1>
  <p class="desc">Seni bir sohbet odasına davet ettiler.<br>Aşağıdaki butona bas ve odaya katıl.</p>
  <div class="code-box">
    <div class="code-lbl">ODA KODU</div>
    <div class="code-val">{code}</div>
  </div>
  <br>
  <a href="{intent_url}" class="btn-join">
    🚀 Odaya Katıl
  </a>
  <a href="{STORE_URL}" class="btn-store">
    📱 Nova Yüklü Değilse İndir
  </a>
  <p class="hint">Nova yüklüyse "Odaya Katıl"a basınca uygulama otomatik açılır.</p>
</div>
</body>
</html>"""
