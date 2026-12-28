# Tek proje bankası ve geçmiş kayıtlar

27 Aralık 2026 · Uygulama ve bağımsız doğrulama · session-memory/project-layout · Tamamlandı

[Geçiş ve doğrulama](../../../../plugins/hindsight-wrapper/project_layout.py) · [Sunucu](../../../../plugins/hindsight-wrapper/memory_api_session.py) · [Hindsight işletim kılavuzu](../../../../plugins/hindsight-wrapper/README.md#tek-proje-bankası-ve-geçmiş-kayıtlar) · [Agent Memory temizliği](../../../../hooks/agent-memory/install/retire-missing-projects.py) · [Agent Memory işletim kılavuzu](../../../../hooks/agent-memory/OPERATIONS.md#kayıp-proje-ve-boş-deneme-kaydını-kaldırma)

| Kontrol | Çıkış ve sonuç | Kanıt |
|---|---|---|
| `python3 -B -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -q` | 0, 67 test | [Python](python.log) |
| `node --test --test-isolation=none plugins/hindsight-wrapper/tests/{record-format.test,session-memory.test,test_panel}.mjs` | 0, 14 test | [Node](node.log) |
| `python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py' -q` ile SHA-256 özeti doğrulanmış yerel CBM_REVIEWED_ORIGINAL | 0, 56 test | [Agent Memory](agent-suite.log) |
| `python3 -B -m unittest discover -s hooks/agent-memory/tests -p test_retire_missing_projects.py -v` | 0, yukarıdaki kümenin 6 testi | [Temizlik senaryoları](agent-memory.log) |
| Yerel `pg_dump`, ayrı veritabanına `pg_restore`, `project_layout.py PLAN --apply`, salt doğrulama tekrarı | 0, proje kimlikleri, belgeler, kaynak bağlantıları ve vektörler denetlendi | [Geçiş](migration.log) |
| `retire-missing-projects.py` önizlemesi, `--apply` ve tekrar önizleme, CBM `list_projects`, yerel MCP, HTTP ve yalıtılmış tarayıcı | 0, iki Agent Memory girdisi kaldırıldı. Eksik CBM yolu yok. Panelde 16 banka | [Canlı denetim](live.log) |

Eski belgeler özel kaynak arşivinde duruyor. Konuşma kayıtlarının ana görünümünde tarih, konu dizini ve bağlı kaynak sayısı bulunuyor. Özgün olgular ve parçalar aranabilir. Tam taramaların eksik kısımları tahminle doldurulmadı. Tam taraması bulunmayan beş proje için yerel belgeler temel alındı. Bu projelerin derlemeleri çalıştırılmadı.

İlk prova, aynı not yeniden kaydedildiğinde parça sayısının değişebildiğini gösterdi. Sunucu artık eşleşen kayıt için mevcut kimliği doğruluyor. Temiz kopyada tekrarla birlikte salt okunur günlük kartı ve erişim sınırları sınandı. Bağımsız denetimin istediği iki ek ilişki tablosu da kapsamda. [Kayıt testleri](../../../../plugins/hindsight-wrapper/tests/test_project_layout.py), [panel testleri](../../../../plugins/hindsight-wrapper/tests/test_panel.py) ve [temizlik testleri](../../../../hooks/agent-memory/tests/test_retire_missing_projects.py) sürümlendi.

Geri alma için önce yeni yazımları ve güncel durumu koruyun. Hindsight dökümünü ayrı veritabanına geri yükleyip hizmet ayarlarıyla birlikte, Agent Memory yedeğini yapılandırma ve görünümlerle birlikte karşılaştırın. Ayrıntılar işletim kılavuzlarında. Dökümler, proje listeleri, özel yollar ve özgün metinler Git'e alınmadı. Fiziksel bilgisayar yeniden başlatılmadı.
