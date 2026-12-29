# Hindsight kullanım denetimi

28 Aralık 2026 · Uygulama, bağımsız inceleme ve doğrulama · `session-memory/hindsight/usage-checks` · `feat/hindsight-checks`

Durum: yerel kurulum etkin. [Denetim eklentisi](../../../../plugins/hindsight-wrapper/usage-checks.mjs), [izin ve sonuç kaydı](../../../../plugins/hindsight-wrapper/usage-policy.mjs), [ortak yönergeler](../../../../plugins/hindsight-wrapper/instructions.mjs) ve [kanca](../../../../plugins/hindsight-wrapper/codex-hook.mjs) sınandı. Canlı hizmetin eklenti listesinde `local.hindsight-checks`, `local.model-context` ve `openchamber` etkin, Hindsight için tek eklenti var. [Kurulum, kullanım ve geri alma](../../../../plugins/hindsight-wrapper/README.md#opencode-kullanım-denetimi).

## Kapsam ve kabul

OpenChamber adaptörünün `hindsight` grubunu ilettiği kullanıcı mesajı denetimi başlatır. Eklenti birincil proje bankasındaki MCP çağrısını izler; `hindsight_check` ile ajanın belge kararını ve gerekirse sabit bir atlama nedenini alır. Başarısız yazım atlama sayılmaz. Eksik adım varsa aynı oturuma tek takip mesajı iletilir. Yerel sonuç `complete`, `late` veya `incomplete` olur. Oturumu zorla kapatma veya engelleme yoktur. Kullanıcı metni, araç çıktısı, sorgu ve belge kimliği sonuç dosyasına yazılmaz.

İlk denemede yalnız hatırlatıcı yüklüyken karar aracı bulunamadı. OpenCode 2.6.7'de Code Mode içindeki MCP olayının kendi çağrı kimliği ve dış çağrıyla aynı asistan mesaj kimliği olduğu gözlendi. `experimental.idle` içinde ayrıca `resume: false` ile bildirim göndermek bir çıkarım daha başlattı. Son sürüm kalan eksik için yalnız yerel durum ve uyarı üretir. [Konak testi](../../../../plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs) takip mesajına yanıt vermeyen senaryoda model istek sayısının ikide kaldığını denetler.

Bağımsız incelemede etkin göreve başka taslağın bağlanması, önceki düzenlemenin yeni kararı silmesi ve telafi iletilmeden ikinci `idle` olayının görevi kapatması bulundu. Üçü de [regresyon testlerinde](../../../../plugins/hindsight-wrapper/tests/usage-checks.test.mjs) önce başarısız oldu. Artık her taslakta mesaj kimliği, düzenleme sonucunda başlangıç çağrısı, ikinci kapanışta telafinin bağlama ulaşması aranıyor. Ayrıca gerçek bir arka plan kabuğunun dönüş bildirimiyle ilk kullanıcı mesajının korunması sınandı.

## Doğrulama

Komutlar depo kökünden çalıştırıldı. Yerel Python ortamı ve pgvector içeren PostgreSQL 18.7 ikilileri kullanıldı. İlk PostgreSQL 17 denemesinde `vector.control` bulunamadığı için iki test çalışmadı; her ikisi de doğru ikililerle geçici, yalnız Unix soketi dinleyen kümelerde geçti. Grafik testi ayrı ağsız ortamda çalıştı.

| Kontrol | Çıkış ve sonuç | Kanıt |
|---|---|---|
| `node --test plugins/hindsight-wrapper/tests/*.mjs` | 0 · 34 geçti. Eksik denetim uyarıları olumsuz testlerden gelir. | [Node](node.log) |
| `SYNC_TEST_PGBIN="$PGBIN" "$VENV/bin/python" -IB -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -v` | 0 · 84 geçti, 1 grafik testi ayrı çalıştı | [Python](python.log) |
| `SYNC_TEST_CBM="$CBM_BINARY" sh plugins/hindsight-wrapper/tests/test-graph-isolated.sh` | 0 · 1 geçti | [Grafik](graph.log) |
| `python3 -B "$ADAPTER/test_adapter.py" -v` | 0 · 19 geçti | [Adaptör](adapter.log) |
| `node "$ADAPTER/test_model_context.mjs"` | 0 · geçti | [Model bağlamı](model-context.log) |
| `node --test plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs` | 0 · 8 geçti | [Kaynak](host-source.log) |
| `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs --installed` | 0 · aynı 8 senaryo geçti | [Kurulu kopya](host-installed.log) |
| Dosya eşliği, izinler ve `opencode api plugin.list` (görev dizini) | 0 · üç eklenti dosyası ve beş yardımcı kaynakla aynı | [Kurulum](installation.log) |
| `git diff --check` | 0 · biçim hatası yok | Bu kayıt |

Konak testi geçici kullanıcı dizininde gerçek OpenCode, kanca adaptörü, model bağlamı eklentisi ve MCP sunucusuyla çalışır. OpenChamber'ın istem iletimi, model ve bellek HTTP yanıtları yerel test düzeninde sağlanır. Sekiz senaryo: onaylı kayıt, gerekçeli atlama, telafi, devam eden eksik, doğrulanmayan yazım, kapalı bellek, eski oturum, izinsiz proje. Kurulum ayrıca iki izinli proje ve bir izinsiz dizinde sınandı. Gerçek yerel Hindsight hizmetine yalnız kalıcı teknik bulgu kaydedildi; `retained: true`, dolu `document_id` ve aynı bankadan geri okuma doğrulandı.

Kurulum yeni bir eklenti dizini ekledi. Hazırlık sırasında, eklenti dizini etkinleşmeden önce, genel `opencode.json` dosyasının özeti değişti. Kurulum bu dosyayı yazmadı ve dış değişikliği geri almadı. Etkinleştirmeden sonra `plugins` ile Hindsight MCP ayarları aynı kaldı. Mevcut adaptör, model bağlamı ve MCP sunucusu korunuyor. Paylaşılan kaynaklarda kişisel ayar veya ham oturum kaydı yok. Upstream, uygulama depoları ve canlı veri hizmetinin kodu kapsam dışında.
