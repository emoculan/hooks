# Hindsight kullanıcı oturumuyla otomatik başlatma

- Tarih 2026-12-27, geliştirici/doğrulayıcı, session-memory/autostart.
- Kapsam `plugins/hindsight-wrapper/start-hindsight.example.sh`, `memory_api_session.py`, `wait-hindsight.py`, `hindsight-session-memory.service`, paket README ve Python testleri; kurulu yerel backend/başlatıcı, doğrulayıcı ve kullanıcı birimi.
- Önceki proje kararı aynı yetkili proje bankasından, doğrulanan yerel no-LLM MCP üzerinden recall ile okundu. İçerik loglanmadı.
- User unit `default.target` ile enabled, active, foreground MainPID'si özel no-LLM/sağlık yanıtındaki PID'yle eşleşir. Linger kapalı kalır, kullanıcı girişinde otomatik açılır.
- Önceki data API no-LLM politikası yürürlüktedir. Yeni boot yolu model, git ingest, worker, reflect, transkript veya başka otomatik bellek yazımı çalıştırmaz.

| Gate / komut | Çıkış | Kanıt |
|---|---:|---|
| `python3 -B -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -v` | 0 | [Python 42 test](python-tests.log) |
| `bash -n plugins/hindsight-wrapper/start-hindsight.example.sh` | 0 | Bash sözdizimi |
| `HINDSIGHT_ENV_FILE=/nonexistent-session-memory-fixture HINDSIGHT_API_LLM_PROVIDER=openai-codex HINDSIGHT_API_LLM_1_PROVIDER=openai-codex bash plugins/hindsight-wrapper/start-hindsight.example.sh --check-config` | 0 | [Etkin no-LLM config](config-check.log) |
| `systemd-analyze --user verify plugins/hindsight-wrapper/hindsight-session-memory.service` ve kurulu birim | 0 | [Canlı kanıt](live.log) |
| İlk stop/start | 1 / sınırlı retry 0 | [Geçici cgroup yardımcısı hatası, güvenli toparlanma](live.log) |
| Cgroup drain düzeltmesi sonrası iki ayrı `systemctl --user restart hindsight-session-memory.service` | 0, 0 | [PID, no-LLM, retry sayaçları, DB ve izinler](live.log) |
| Tek yetkili proje kararının açık retain ve kendi kaydını recall doğrulaması | 0 | [Canlı MCP](live.log) |

Başlangıçta ayrı bir istemci tarafından başka bankaya önceki korumalı yerel API üzerinde eşzamanlı bir yazım görüldü; zaman ve sayılar doğrulandı, kayıt içeriği okunmadı. Bu projenin mevcut bankası değişmemişti. İki kontrollü restart sırasında aynı mevcut veri deposunun kimliği ve kayıt toplamları aynen korundu. Son izinli tek proje kararı, mevcut bankaya bir doküman ve bir memory unit ekledi.

Rollback yedekleri 0700 dizin ve 0600 dosya izinleriyle yereldedir. Kurulum dosyalarının hashleri repo karşılıklarıyla doğrulandı. Reboot gerçekleştirilmedi; birim, kullanıcı girişinde başlatan tek `default.target` bağlantısıyla kalıcıdır. Önceden açılmış uygulamalar mevcut MCP kaydını yeniden yüklemeyi gerektirebilir.
