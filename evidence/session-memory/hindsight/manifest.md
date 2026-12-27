# Hindsight açık ajan belleği doğrulama kaydı

- Tarih 2026-12-27, rol geliştirici/doğrulayıcı, iş paketi session-memory.
- Kapsam `plugins/hindsight-wrapper/`, Hindsight bölümleriyle sınırlı ortak README ve örnekler, onaylı Codex ve sonrasında açıkça onaylanan yerel Hindsight hizmeti/OpenCode MCP geçişi.
- Önceki Codex ve OpenCode kancaları upstream kodu çağırıyordu. Yeni akış yalnız hatırlatma, açık MCP/CLI retain ve recall ile çalışır.
- Gerçek yerel Hindsight paketi config-only kontrolünde eski sağlayıcı ve failover ortamıyla başlatıldı; sunucu açılmadan etkin no-LLM kontrolü geçti.

| Gate / komut | Çıkış | Kanıt |
|---|---:|---|
| `node --test --test-isolation=none plugins/hindsight-wrapper/tests/session-memory.test.mjs` | 0 | [Node 9 test](node-tests.log) |
| `python3 -B -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -v` | 0 | [Python 28 test](python-tests.log) |
| `bash -n plugins/hindsight-wrapper/start-hindsight.example.sh` | 0 | Bash sözdizimi geçerli |
| `HINDSIGHT_ENV_FILE=/nonexistent-session-memory-fixture HINDSIGHT_API_LLM_PROVIDER=openai-codex HINDSIGHT_API_LLM_1_PROVIDER=openai-codex HINDSIGHT_API_REFLECT_LLM_PROVIDER=openai-codex bash plugins/hindsight-wrapper/start-hindsight.example.sh --check-config` | 0 | [Kurulu paket etkin config kontrolü](config-check.log) |
| `git diff --check` | 0 | Değişiklik biçimi kontrolü |
| Yerel Codex MCP stdio initialize/list, eski reflect reddi, no_memory reddi, hook output testleri | 0 | [Codex dosya geçişi ve smoke](install-smoke.log) |
| Tam hizmet geçişi ve tek izinli gerçek proje retain/recall doğrulaması | 0 | [Canlı hizmet geçişi](live-transition.log) |

Python ASGI testleri gerçek HTTP isteği başlatmadan özel rotaları, ham upstream rotalarının reddini, yanlış proje/banka ve legacy eşleşmesinin reddini, aynı belge kimliğiyle farklı metnin reddini, async ile strateji seçiminin reddini doğrular. Node testleri no-LLM başlığı olmayan sağlıklı eski hizmete veri gövdesi gönderilmediğini, bağlı worktree kapsamını ve opt-out'u sentetik fixture'larla doğrular. Kurulu Hindsight HTTP kaynak kodunda eşzamanlı retain, `api_retain` içinde `retain_batch_async` çağrısını bekler. Bir worker/operation kuyruğu gerektirmez.

Canlı Codex dosya geçişinde mevcut Hindsight hook yolu korunmuş ve yeni kaynaklara yönlendirilmiştir. Yerel hizmet daha sonra ayrı açık kullanıcı onayıyla yedeklenmiş ve değiştirilmiştir. Önceki Hindsight API süreci bekleyen/işlenen operasyon olmadığı doğrulandıktan sonra nazikçe kapatıldı. Eski upstream Hindsight MCP süreçleri sonlandı. Yeni sunucu aynı pg0 veri dizini ve değişmeyen üç eski satır sayısıyla açıldı. Gerçek hizmetin özel politika ve loopback doğrulaması başarılıdır. Yalnız hooks projesi için tek, hassas olmayan kalıcı kararın retain işlemi ve kendi kaydını recall etmesi başarıyla doğrulandı. Özet içeriği loga alınmadı. Satır sayıları yalnız bir banka, bir doküman ve bir memory unit arttı.

Önceki dosyalar ve before/after hash manifestleri yerel 0600 izinli yedeklerde korunur. İlgili istemci süreci MCP kayıtlarını önceden önbelleğe aldıysa bağlanabilmesi için kendi MCP yapılandırmasını yeniden yüklemeli veya yeni oturum açmalıdır. Upstream config otomatik yolları kapalıdır. Yeni servis terminalden bağımsız ayaktadır ve kalıcı başlatıcı no-LLM ile çalışır. Hizmet kapalıysa yeni MCP fail closed döner, güvenli başlatıcı açıkça yeniden çalıştırılabilir. Yeni arka plan ajanı eklenmedi.
