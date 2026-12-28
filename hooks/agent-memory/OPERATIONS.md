# Agent Memory işletim notları

Bu sürümde ilgili oturumun ajanı kısa, kalıcı ve doğrulanmış bilgiyi `remember` komutuyla doğrudan yerel depoya kaydeder. Kullanım biçimi ve kapsam kuralları [README.md](README.md) dosyasında.

## Eski bağımsız worker'dan geçiş

1. Eski süreç hâlâ çalışıyorsa önce durdurun ve otomatik başlatmayı kapatın. Yalnız paket dosyalarını değiştirmek zaten yüklenmiş Python sürecini durdurmaz.
2. Mevcut kurulumda ayrı yerel özelleştirmeler varsa kaynakları karşılaştırın. Projeye özel devir kayıtlarını okuyan ekleri ve yerleşik hook adaptörünü koruyun. Kanca komutunun hedefindeki kaynak paketi güncelleyin. Veri klasörünü değiştirmeyin.
3. `memory.sqlite3`, mevcut kayıtlar, revizyonlar, tombstone'lar, proje UUID'leri ve bekleyen eski işler korunur. `learn` artık bilinçli kayıt iznidir; `use` mevcut bellek kullanımını kontrol eder. `[model]` alanları eski yapılandırmanın okunabilirliğini korur.
4. Yeni oturumun `SessionStart` / `UserPromptSubmit` bağlamında kısa `remember` hatırlatması göründüğünü ve `worker status` ile eski sürecin durduğunu kontrol edin.

Linux'ta önceden kurulu kullanıcı servisi için, geçiş onayıyla:

```bash
systemctl --user disable --now agent-memory-worker.service
systemctl --user is-active agent-memory-worker.service
systemctl --user is-enabled agent-memory-worker.service
```

Windows'ta önceden kurulmuş görevi kaldırmak için yönetim CLI'sının `service remove` komutunu kullanın. `worker stop` eski bir manuel sürece durma işareti bırakır. Geçerli eski iş yükünü korumak için geçiş sırasında `tidy --apply`, `forget`, `uninstall --purge-data` kullanmayın.

Yeni `worker run`, `--once`, `--drain` ve `--forever` iş işlemeden sonlanır. `service install`, `install --service`, `doctor --online` ve `doctor --probe` engellenir. `dry-run` eski işin kimliğini ve durumunu gösterir. Eski payload'lar otomatik olarak gönderilmez veya ekrana basılmaz.

## Yerleşik OpenChamber adapter geçişi

Mevcut yerel adapter kaynak dosyasına uygulanabilecek hazırlık, ayrı bir kuru çalışma ile sınırlı tutulabilir. Betik beklenen kaynak yapısını, değişmeyen dosya hash'ini ve Python sözdizimini doğrular; kendi makineye özgü dosyanızı depoya eklemez.

```bash
python3 -B hooks/agent-memory/install/prepare-openchamber-memory.py
python3 -B hooks/agent-memory/install/prepare-openchamber-memory.py --output /tmp/memory-adapter-staged.py
```

Onaylanan kuru çalışmadaki **Original SHA256** değerinden sonra (ve Hindsight'ın bilinçli kayıt wrapper'ı hazırsa) yerel dosyayı yedekli değiştirmek için `--apply --expected-sha256 <değer>` kullanılır. Adapter'ın mevcut model-context iletimi, bootstrap ve repoguard/CBM yolları korunur. Geçiş, eski cevap/transkript yakalama ve turn özeti durumunu ortadan kaldırır; aktif model isteğinin mevcut bağlamına bellek hatırlatması eklenir.

### OpenChamber ve OpenCode arasında mesaj bağlamı

Bu adım, bilinçli bellek kaydına geçirilmiş yerel adaptörü ve mevcut OpenCode okuyucusunu günceller. Hazırlayıcı, [bağlam iletimini](install/openchamber-context.py.inc) ve [kanca sonuçlarını](install/openchamber-results.py.inc) yanındaki dosyalardan okur. Yerel izin kontrollerini korur. Tanınmayan iletim kodunda durur. Önce iki dosyanın özel kopyalarını hazırlayın. Aşağıdaki komutlar Linux'ta depo kökünden çalışır.

```bash
work=$(mktemp -d)
python3 -IBS hooks/agent-memory/install/prepare-openchamber-hook-outcomes.py --output "$work/adapter.py"
python3 -IBS hooks/agent-memory/install/prepare-openchamber-cbm-context.py --output "$work/reader.mjs"
python3 -IBS hooks/agent-memory/tests/verify_openchamber_adapter.py --adapter "$work/adapter.py" -v
python3 -IBS hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py --adapter "$work/adapter.py" --agent-source hooks/agent-memory/src/agent_memory --hindsight-source plugins/hindsight-wrapper
node hooks/agent-memory/tests/model-context-acceptance.mjs "$work/reader.mjs" "$HOME/.config/opencode/plugins/cbm-augment.ts"
```

Kurulum onaylandığında önce okuyucuyu, sonra adaptörü güncelleyin. Her hazırlayıcıya kendi kuru çalışmasından alınan değerle `--apply --expected-sha256 <özgün>` verin. Okuyucu ayrıca `--expected-prepared-sha256 <hazırlanan>` ister. `--output` seçeneğini bu adımda kaldırın. Yedekleri ve makineye özgü adaptörü özel tutun. Açık OpenCode süreçleri eklentinin önceki sürümünü bellekte tutabilir. Yeni sürümü ayrı bir süreçte doğrulayın. Geri alırken güncel dosyaların değişmediğini kontrol edin, önce adaptörü, sonra okuyucuyu kendi yedeklerinden özgün dosya izinleriyle geri yükleyin. Bellek verileri ve oturum geçmişi bu işlemin dışındadır.

- Yalnızca teslim edilmiş son kullanıcı mesajı ile model taslağının kimliği ve oturumun doğrulanmış mutlak dizini eşleştiğinde bağlam eklenir. Boş ve sentetik girdiler ilk gerçek mesaja ait bağlamı tüketmez.
- Adaptör kaynak grubunu her ekle birlikte yazar. Okuyucu her denemede oturumun bellek tercihini ve alt oturum durumunu tekrar denetler. Etiketli kayıt için oturum durumu eksik veya bozuksa ekleme yapılmaz.
- Oturum sıkıştırılırken yeni bağlam eklenmez. `Stop` otomatik konuşma kaydı oluşturmaz. [Test kapsamı ve sonuçlar](../../evidence/openchamber/20261228-adapter/manifest.md) değişikliği ayrıntılandırır.

### Kanca sonuç bildirimleri

Adaptör başarılı komutların tek JSON yanıtına `hookSpecificOutput.notice` ekler. Örneğin `{"version":1,"component":"question","code":"question_clear"}` bekleyen soru bulunmadığını bildirir. Komutun çıkış kodu çalıştırma durumunu anlatır. Bir bellek kaydını doğrulamak için ayrıca kayıt sonucu gerekir. Arayüz metni OpenChamber tarafından yerelleştirilir. Eski istemciler ek alanı yok sayabilir.

| Olay | Bileşen | `code` |
|---|---|---|
| `SessionStart` | `guard`, `graph`, `child`, `hindsight` | `prepared`, `skipped` |
| `SessionStart` | `memory` | `prepared`, `checked`, `skipped` |
| `UserPromptSubmit` | `memory`, `hindsight` | `published`, `skipped` |
| `UserPromptSubmit` | `question` | `checked` |
| `PreToolUse` | `guard` | `checked`, `approval_required` |
| `PreToolUse` | `graph` | `prepared`, `skipped` |
| `PreCompact`, `Interrupt`, `SessionEnd` | `memory` | `checked`, `skipped` |
| `Stop` | `memory` | `no_auto_save` |
| `Stop` | `question` | `question_pending`, `question_clear` |
| `Stop` | `hindsight` | `usage`, `checking`, `unverified`, `skipped` |

`prepared` bir sonraki istek için bağlam hazırlandığını, `published` bu mesaja ait özel bağlam dosyasına eklendiğini bildirir. Hiçbiri ajanın talimatı uyguladığını kanıtlamaz. `checked` ilgili kontrolün çalıştığını, `approval_required` onay gerektiğini bildirir. `PreToolUse` aşamasında gerçek komut henüz çalışmamıştır. `permissionDecision`, `lockInput` ve `additionalContext` kendi alanlarında kalır. Engelleme ve uyarı yolları başarı bildirimi üretmez.

`no_auto_save` yalnız kapanışta otomatik kayıt yapılmadığını anlatır. Ajanın görev sırasında açıkça yaptığı `remember` işlemleri bu kancayla ölçülmez. Soru kancası `stop` işleminden sonra `status` ile `pending` değerini denetler. Yanıta soru, gerekçe veya kart kimliği eklenmez.

Hindsight için OpenChamber `Stop` girdisinde aynı oturumun ve dizinin `UserPromptSubmit` olayındaki asıl `message_id` değerini iletmelidir. [Denetim eklentisi](../../plugins/hindsight-wrapper/README.md#opencode-kullanım-denetimi) ve adaptör `SHA-256(session_id + NUL + cwd + NUL + message_id)` üzerinden eşleşir. `model-context/result-<özet>.json` özel, geçici bir dosyadır. Okuyucu son bir dakikada yazılmış, kullanıcıya ait, en fazla 2048 baytlık normal dosyayı kabul eder. Adaptörün eski bağlam temizliği geçici sonuçları da kapsar. Yanlış görev, bozuk dosya ve eksik doğrulama için `unverified`, bellek kapatıldığında `skipped`, tek telafinin başında `checking` döner. Telafi sonrasında aynı kimlikle gelen `Stop` işlemi son sonucu okuyabilir. Bu iletişim yeni bir model isteği başlatmaz.

`usage` için `recall` (`start`, `late`, `failed`, `missing`), `docs` (`updated`, `current`, `not_applicable`, `missing`) ve `memory` (`retained`, `no_change`, `already_recorded`, `privacy`, `failed`, `missing`) zorunludur. `docs` ajanın beyanıdır. Yalnız `retained` durumunda isteğe bağlı `topic` gelir. Ham özetler, sorgular, araç çıktıları, oturum ve belge kimlikleri bildirimde yer almaz.

Yalıtılmış uçtan uca doğrulama için `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs --notices` çalıştırın. Bu seçenek kaynak sürümden geçici adaptör üretir. `--installed --notices` iki bileşen güncellendikten sonra yerel kurulum kopyalarını sınar. Sonuç kartı için OpenChamber'da v1 desteği de gerekir.

## Proje ve oturum kapsamı

- Kanca ve `remember` kayıtlı bir proje UUID'si ile eşleşen çalışma klasöründe çalışır. `projects.allow`, `mode`, `learn` ve global/proje duraklatma işaretleri her yeni kayıt için kontrol edilir.
- Geçerli kayıtlı oturum, kullanıcı veya izinli alt ajan bağlamını ilişkilendirir. Yerel CLI'ye erişim tek başına yeni yetki sağlamaz. Kaynak `user` olarak bildirildiğinde ilgili kesin kullanıcı beyanının kısa kanıtı gerekir. Tek seferlik onay, sır ve geçici istek reddedilir.
- Aynı konuda eşzamanlı değişikliklerden biri önce yazılırsa eski `replaces` kimliği ile gelen ikinci farklı değişiklik reddedilir. Mevcut kapsam ve kaynak kaydı yeniden okunarak karar verilir.
- Global belleğe yazmak için global kapsam açık olmalı ve kanıt açık global kullanıcı talimatı içermelidir. Unutulmuş anahtarların yeniden kaydı ancak açık `relearn --yes` işlemiyle açılır.

## Yerel teşhis ve veri koruma

```bash
python3 hooks/agent-memory/bin/agent_memory.py doctor --json
python3 hooks/agent-memory/bin/agent_memory.py status
python3 hooks/agent-memory/bin/agent_memory.py worker status
python3 hooks/agent-memory/bin/agent_memory.py preview
```

- Veri kökü `$CODEX_HOME/agent-memory` içinde `memory.sqlite3` ana dosya, `views/` Markdown görünümü ve `backups/` yedek dizinidir. Aktif WAL varken SQLite `.backup` kullanın; yalnız ana dosyayı kopyalamak WAL içeriğini atlayabilir.
- `tidy` kuru çalışmaya izin verir. `tidy --apply` geçmiş temizleme kurallarını kullanır, bekleyen `queued`, `retry`, `leased` işleri bağımsız worker'a teslim etmez.
- `forget` kayıt, revizyon, ilgili kanıt, FTS ve bekleyen işlerdeki eşleşen kopyaları temizler; tombstone bırakır. Önceden paylaşılmış verilerin başka sistemlerdeki kopyaları bu işlemle değişmez.
- Hook günlüklerinde olay, durum, süre ve hata sınıfı bulunur. Ham sohbet metni, kanıt, kimlik bilgisi ve model isteği bu yeni akışta üretilen kanca günlüklerine yazılmaz.
- Model sağlayıcı hata sınıflama/fallback testleri eski uyumluluk mantığını yerel sahte sağlayıcılarla sınar; yeni çalışma girişleri hiçbir sağlayıcı kullanmaz.

## Kabul kontrolleri

```bash
python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py'
node --test plugins/learning-bridge/learning.test.mjs
```

Yerel testler geçici SQLite depoları ve sahte olaylar kullanır. Mevcut kayıtların okunması, yeni kayıt/kanıt işlemi, kapsam kontrolleri, çakışan güncellemeler, eski kuyruğun korunması ve OpenCode model bağlamına yeni ajan turu oluşturmadan ekleme sınanır.

## Kayıp proje ve boş deneme kaydını kaldırma

[Temizlik aracı](install/retire-missing-projects.py) yalnız açıkça belirtilen dizin adlarını kabul eder. Kayıp proje için kaynak dizin, proje kimliği, diğer yollar ve Git ortak dizini bulunmamalıdır. `demo-project` yalnız yerel örnek konumunda ve belleği boşsa işlenir. Proje klasörleri silinmez. Bir projenin az kullanılması tek başına silme gerekçesi değildir.

`python3 -I -B hooks/agent-memory/install/retire-missing-projects.py --coding-root "$HOME/projects" --target missing-example` yalnız önizleme yapar. Kökü ve dizin adını doğrulayın. Birden fazla hedef için `--target` seçeneğini tekrarlayın. Varsayılan silme hedefi yoktur. Otomatik arşivleme için bu aracı kullanmayın. `--apply` seçilen hedefler uygunsa SQLite yedeği, ayarlar ve ilgili oluşturulmuş görünümleri özel yedek dizinine kaydeder. Başka bir bellekle paylaşılan kanıtları korur. İşlem sonrasında önizlemeyi tekrarlayın. Hedefler artık bulunmamalıdır.

Geri alma gerekirse bellek yazımını durdurun. Güncel dosyaları ayrıca yedekleyin. Özel yedekteki veritabanı, ayarlar ve oluşturulmuş görünümleri birlikte karşılaştırın. Sonraki kayıtları ezmeden geri getirin. Ayrı bir oluşturucu dosyayı eşzamanlı değiştirmişse hatada belirtilen yedeğe göre uzlaştırın.
