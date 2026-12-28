# Tüm Hindsight bankalarını görüntüleme ve masaüstünde açılış

27 Aralık 2026 · Uygulama ve doğrulama · session-memory/control-plane · Geçti

[Panel kurulumu ve geri alma](../../../../plugins/hindsight-wrapper/README.md#tüm-projeler-için-yerel-yönetim-paneli) · [Veri erişimi](../../../../plugins/hindsight-wrapper/memory_api_session.py) · [Başlatıcı](../../../../plugins/hindsight-wrapper/session-panel.mjs) · [Kullanıcı birimi](../../../../plugins/hindsight-wrapper/hindsight-control-plane.service) · [Masaüstü girişi](../../../../plugins/hindsight-wrapper/hindsight-panel.desktop) · [Hazırlık kontrolü](../../../../plugins/hindsight-wrapper/open-hindsight-panel.py)

Önceki geçici görünüm tek bir bankadaki iki anahtarla sınırlıydı. Kalıcı panel Hindsight 1.3.2 ve aynı yerel veritabanını kullanır. Eski ve yeni bankaların kimlikleri değişmedi. Kayıtlar taşınmadı veya birleştirilmedi. İlk kontrolde 21 banka, 166 belge ve 5.657 bellek birimi vardı. Yeni proje kararı MCP üzerinden bir kez kaydedilip geri okundu. Aynı karar yalnızca bu projenin Agent Memory kaydına eklendi.

| Kontrol | Sonuç | Kanıt |
| --- | --- | --- |
| `python3 -B -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -q` | 0, 50 test | [Python](python.log) |
| `node --test plugins/hindsight-wrapper/tests/test_panel.mjs plugins/hindsight-wrapper/tests/session-memory.test.mjs` | 0, iki test dosyası | [Node](node.log) |
| `systemd-analyze --user verify`, `desktop-file-validate` ve `systemctl --user restart hindsight-control-plane.service` | 0, yeni süreç, otomatik tekrar yok | [Canlı doğrulama](live.log) |
| Kurulu masaüstü girişinin `--open` yolu, gerçek hazırlık denetimi ve yakalanan tek `xdg-open` çağrısı | 0, gerçek kullanıcı oturumu kapatılmadı | [Canlı doğrulama](live.log) |
| Salt okunur PostgreSQL bankaları ve banka başına sayılar ile panelin `/api/banks`, `/api/stats`, `/api/list` ve `/api/documents` yanıtlarını karşılaştırma | 0, 21/21 banka, 167 belge, 5.658 birim | [Canlı doğrulama](live.log) |
| Yalıtılmış tarayıcıda `/dashboard` ve eski/yeni örnek banka tabloları | 0, 21 bağlantı, iki tablo açıldı. Bu oturumun kararları yalnızca kendi bankasında görüldü | [Canlı doğrulama](live.log) |

Anahtarlar, oturum ve banka kimlikleri, içerikler, yerel yedekler ve dağıtım paketi depoya alınmadı. Yönetim ekranı salt okunur ve yerel. Panel üzerinden model çağrıları ve kayıt değişiklikleri kapalı. Kullanıcı girişi yapılandırması ve panelin yeniden başlatılması doğrulandı. Fiziksel yeniden başlatma yapılmadı.
