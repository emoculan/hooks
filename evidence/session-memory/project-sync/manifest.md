# Coding için otomatik proje kaydı

27 Aralık 2026 · Uygulama ve doğrulama · session-memory/project-sync

[Eşitleme](../../../plugins/hindsight-wrapper/project_sync.py) · [Kullanıcı hizmeti](../../../plugins/hindsight-wrapper/coding-project-sync.service) · [Dizin izleyicisi](../../../plugins/hindsight-wrapper/coding-project-sync.path) · [Zamanlayıcı](../../../plugins/hindsight-wrapper/coding-project-sync.timer) · [Oturum hatırlatması](../../../plugins/hindsight-wrapper/instructions.mjs) · [Kurulum ve geri alma](../../../plugins/hindsight-wrapper/README.md#coding-projelerini-otomatik-kaydetme)

| Denetim | Sonuç | Kanıt |
|---|---|---|
| `python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py' -q` | 56 test, çıkış 0. Yerel adaptörün gözden geçirilmiş önceki sürümü kullanıldı. | [Agent Memory](agent.log) |
| `python3 -B -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -q` | 79 testten 78'i geçti. Ayrı PostgreSQL testi aşağıdaki ortamda çalıştırıldı. Çıkış 0. | [Python](wrapper.log) |
| Hindsight sanal ortamı ve `SYNC_TEST_PGBIN` ile `python -IB -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_project_sync.py' -v` | 12 eşitleme testi geçti, çıkış 0. Önceki satırdaki 11 test de buna dahildir. | [Eşitleme](sync.log) |
| `node --test --test-isolation=none plugins/hindsight-wrapper/tests/{record-format.test,session-memory.test,test_panel}.mjs` | 15 test geçti, çıkış 0. | [Node](node.log) |

Yalıtılmış Agent Memory deposunda gerçek CLI ile boş proje kaydı, Git kimliğine geçiş ve izin kapatma doğrulandı. Yerel Unix soketli geçici PostgreSQL ve kurulu Hindsight motoru iki geçişte aynı bankaları korudu. Yeni bankanın üç vektör indeksi oluştu. Bellek satırı oluşmadı.

Codebase Memory aynı kullanıcıdaki ikinci önbelleği kabul etmedi. Ad çakışması ve eşzamanlı indeksleme senaryolarında test verisi kullanıldı. Gerçek yerel `index_repository` komutu bu deponun mevcut indeksini yeniledi. Kök eşleşmesi tek kaldı. Canlı koleksiyona deneme projesi eklenmedi.

Kurulum ve canlı doğrulama tamamlandı. [Yerel denetim kaydı](live.log) kimlik ve içerik bilgilerini dışarıda bırakır. Yedekler ve veritabanı dökümleri yalnız yerel özel dizinde tutulur.

- Kurulu dosyalar kaynaklarıyla karşılaştırıldı. `systemd-analyze --user verify` ve `systemctl --user enable --now coding-project-sync.path coding-project-sync.timer` çıkış 0. Dizin tetikleyicisi geçici gizli klasör ile doğrulandı. Kilit tutulurken ikinci çalıştırma `busy` döndürdü.
- Zamanlayıcının otomatik çalışması ve iki bağımsız yeni proje olayı kullanıcı hizmetinin günlüğünden doğrulandı. Her yeni projede üç sistemde de birer ekleme gerçekleşti. Yeni projelerin kod indeksleri MCP üzerinden hazır bulundu. Agent Memory notları ve Hindsight belgeleri boş kaldı.
- `systemctl --user start coding-project-sync.service` ile tekrar çalıştırma ve kurulu `project_sync.py` ile yazmasız kontrol çıkış 0. Dizin taraması, PostgreSQL banka adresi ve birincil ad, SQLite proje kimliği ve izin listesi, Codebase Memory gerçek kök karşılaştırması 20 bağımsız projede bire bir eşleşti. Ek koleksiyon bankası ve iki bağlantılı çalışma dizini indeksi korundu. Önceki sayıya sabitlenen doğrulama, dizin değişince güncel kökler üzerinden tekrarlandı.
- Yeniden başlatma yapılmadı. Her iki tetikleyicinin kullanıcı oturumu için etkinleştirildiği kontrol edildi. Eski API işçisi kapalı. Hindsight ve panel çalışıyor. Devre dışı bırakma adımı kurulum belgesinde bulunur.
