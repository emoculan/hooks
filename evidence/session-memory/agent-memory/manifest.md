# Agent Memory doğrulama kaydı

- Tarih 2026-12-27. Etkin oturum ajanından bilinçli kayıt geçişi, Agent Memory geliştirme ve doğrulama.
- Kapsam `hooks/agent-memory` ve `plugins/learning-bridge`. Codex'in etkin paketindeki projeye özgü okuma ve devir ekleri korunarak altı kaynak dosyası hash kontrolü ve geri alma yedeğiyle güncellendi. Kurulu kod ayrı geçici veri ve kurgusal olaylarla sınandı. Kullanıcının son tam geçiş onayıyla eski Agent Memory systemd kullanıcı worker hizmeti durduruldu ve otomatik başlatması kapatıldı. OpenChamber ortak adaptörü doğrulanmış hash ile yedekli kuruldu. Canlı paket ve adaptör kopyaları izole kurgusal olaylarla sınandı. Gerçek bellek veritabanı ve diğer servisler bu kapsamda değiştirilmedi.

| Komut | Sonuç | Kanıt |
|---|---|---|
| `python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py'` | 39 test, başarılı | [agent-memory-tests.txt](agent-memory-tests.txt) |
| `node plugins/learning-bridge/learning.test.mjs` | 3 alt test, başarılı | [learning-bridge-tests.txt](learning-bridge-tests.txt) |
| `node --test plugins/learning-bridge/learning.test.mjs` | Başarılı | [learning-bridge-runner.txt](learning-bridge-runner.txt) |
| `python3 -B -I` ile yerel yüklü paket için SHA ve import kontrolü | 6 kaynak, başarılı | [live-source-verification.txt](live-source-verification.txt) |
| Kurulu kaynak kullanılarak `python3 -B <temporary-fixture>/test_installed_memory.py` | 7 test, başarılı | [live-source-fixture-tests.txt](live-source-fixture-tests.txt) |
| Adaptörün geçici kopyasında `python3 -B <temporary-fixture>/test_adapter-reviewed.py` | 2 test, başarılı | [adapter-fixture-tests.txt](adapter-fixture-tests.txt) |
| `python3 -B hooks/agent-memory/install/prepare-openchamber-memory.py` | Kurulum öncesi kuru çalışma, başarılı | [adapter-dry-run.txt](adapter-dry-run.txt) |
| Geçici adapter kopyasıyla `prepare-openchamber-memory.py --apply --expected-sha256 <reviewed-sha>` ve hatalı hash kontrolü | Yedek, çıktı ve canlı dosya doğrulandı | [adapter-cutover-fixture.txt](adapter-cutover-fixture.txt) |
| `systemctl --user disable --now agent-memory-worker.service` + `systemctl --user show` ve pasif süreç taraması | Inactive, disabled, PID 0, cgroup yok, yardımcı süreç 0 | [worker-live-cutover.txt](worker-live-cutover.txt) |
| `python3 -B hooks/agent-memory/install/prepare-openchamber-memory.py --apply --expected-sha256 <reviewed-sha>` ve kurulu adapter fixture | Başarılı, 2 test; eski ve yeni SHA doğrulandı | [adapter-live-cutover.txt](adapter-live-cutover.txt) |
| `git diff --check` | Başarılı | [diff-check.txt](diff-check.txt) |

Test girdileri kurgusal, geçici SQLite depoları ve yerel test doubles kullanır. Kontroller bilinçli kayıt ve kaynak ilişkilendirmesi, devirde verilen üst oturum kimliğiyle aynı projede alt ajan kaydı, başka proje reddi, kapalı/izinsiz veya duraklatılmış kapsamlar, geçici onay ve hassas veri reddi, unutma, çakışan paralel değişiklik, otomatik kuyruk oluşmaması, eski kuyruğun korunması, worker/probe/servis girişlerinin kapalı olması ve OpenCode model bağlamında yeni ajan turu oluşturmadan kanca çıktısının kullanılmasıdır.

Geri alma, sadece ayrıca yetkilendirilen bütüncül geçiş iptalinde, adapter için `adapter.py.memory-backup-*` dosyasını ve Codex paketi için `manual-upgrade-backup-*` kaynağını kullanarak yapılabilir. Worker unit dosyası silinmedi; otomatik başlangıç symlink’i kaldırıldı. Eski worker yeniden etkinleştirilirse eski model yolu da geri gelmemelidir.

## İzinli hooks projesinin kayıt geçişi

Kullanıcı yalnız mevcut `hooks` checkout'ını Agent Memory'ye eklemeyi açıkça onayladı. Önce aynı isim/yol/alias ve izin durumu salt okunur doğrulandı. Kurulu CLI `projects add <current project directory> --json` çıkış kodu 0 ile yalnız yeni proje ve kanonik alias satırını ve ilgili allowlist öğesini ekledi. Diğer config alanlarının anlamsal eşitliği ve `memories`, `evidence`, `jobs`, `revisions`, `turns`, `checkpoints`, `tombstones` sayılarının eşitliği doğrulandı. Geçişte gerçek bellek kaydı yazılmadı. Açık sohbetin sonraki gerçek `UserPromptSubmit` veya `SessionStart` hook'u etkin session kaydını oluşturabilir.

- [Kurulu CLI geçici fixture testi](project-allowlist-fixture.txt) idempotent ekleme, başka kayıt/işlerin korunması, session şartı ve yalnız hedef izin kaydının kaldırıldığı geri alma senaryosunu doğrular.
- [Canlı izin geçişi sonucu](project-allowlist-live.txt). Özel config yedeği ve `projects disable <new-project-id> --json` geri alma bilgisi yerel `agent-memory/backups` altında `0600` izinle saklanır; yedek içeriği ve kayıt kimlikleri Git kanıtına alınmaz.
