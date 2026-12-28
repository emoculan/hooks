# Coding projelerinin ad değişikliği ve arşivlenmesi

27 Aralık 2026 · Uygulama ve doğrulama · session-memory/project-lifecycle · Tamamlandı

[Eşitleme](../../../plugins/hindsight-wrapper/project_lifecycle.py#L329) · [Başlatıcı](../../../plugins/hindsight-wrapper/project_sync.py#L307) · [Hindsight yönlendirmesi](../../../plugins/hindsight-wrapper/memory_api_session.py#L119) · [Agent Memory kimlik denetimi](../../../hooks/agent-memory/src/agent_memory/store.py#L35) · [Kurulum ve durdurma](../../../plugins/hindsight-wrapper/README.md#coding-projelerini-otomatik-kaydetme)

| Denetim | Sonuç | Kanıt |
|---|---|---|
| `python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py' -q` | 56 geçti, çıkış 0 | [SQLite belleği](agent.log) |
| `python3 -B -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -q` | 81 testin 79'u geçti. İki PostgreSQL testi ayrı çalıştırıldı, çıkış 0 | [Python](wrapper.log) |
| Hindsight sanal ortamında `SYNC_TEST_PGBIN` ile `python -IB -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_project_sync.py' -v` | Önceki satırda atlanan iki test dahil 13 test geçti, çıkış 0 | [Yalıtılmış eşitleme](sync.log) |
| `node --test --test-isolation=none plugins/hindsight-wrapper/tests/{record-format.test,session-memory.test,test_panel}.mjs` | 15 geçti, çıkış 0 | [Oturum kancaları](node.log) |
| `project_sync.py --initialize --apply`, kullanıcı hizmeti, yazmasız tekrar kontrolü | 20 bağımsız proje, 20 tekil eşleşme, sıfır bekleyen işlem, çıkış 0 | [Canlı kontroller](live.log) |

[Taşıma testi](../../../plugins/hindsight-wrapper/tests/test_project_sync.py) Unix soketli geçici PostgreSQL, yerel Hindsight motoru, ayrı SQLite ve deneme grafikleri kullanır. İlk ve ikinci kesinti kasıtlı `OSError` üretir. Sonraki çalıştırmalar tekil eşleşmeyi ve eski içeriği doğrular. Erişilemeyen tarama, zaman eşiği, eski adın yeniden kullanımı, arşivden dönüş ve kesintide tekrar taşınma sınandı.

Gerçek Codebase Memory ikilisiyle benzersiz bir geçici dizinde `index_repository`, `manage_adr`, doğrulanmış SQLite kopyaları, `delete_project` ve yeni kökte yeniden indeksleme çalıştırıldı. Karar metni bire bir eşleşti. Yalnızca bu testte oluşturulan indeksler kaldırıldı. Kullanıcının projeleri test amacıyla taşınmadı veya silinmedi.

Kurulum öncesinde özel yerel dizine PostgreSQL dökümü ve 23 doğrulanmış SQLite kopyası alındı. Kurulumdan sonra proje kayıtları, notlar, kanıtlar, unutma kayıtları ve takma adlar SQLite yedeğiyle karşılaştırıldı. Panelde ortak koleksiyon dahil 21 banka görüldü. Dosya adları, özel veriler ve yedekler Git'e alınmadı.

Otomasyonu durdurmak için `systemctl --user disable --now coding-project-sync.path coding-project-sync.timer` çalıştırılır. Geri almada kimlik defteri ve bellekler birlikte değerlendirilir. Sonradan eklenen verilerin üzerine eski yedek yazılmaz. Kaynak dosyaların kurtarılması kapsam dışıdır.
