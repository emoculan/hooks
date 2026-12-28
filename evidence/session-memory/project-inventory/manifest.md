# Üç yerel belleğin proje envanteri

27 Aralık 2026 · Uygulama ve doğrulama · session-memory/project-inventory · Tamamlandı

[Doğrulama sonuçları](verified.log) · [Banka eşlemesi](../../../plugins/hindsight-wrapper/README.md#tek-proje-bankası-ve-geçmiş-kayıtlar) · [Proje kimliği](../../../hooks/agent-memory/src/agent_memory/identity.py) · [Agent Memory yönetimi](../../../hooks/agent-memory/src/agent_memory/cli.py)

Önceki envanter temizliği eksik proje oluşturmuyordu. Karşılaştırma bu kez kayıt sayıları yerine temel proje yolları üzerinden yapıldı. Bağımsız Git depoları ayrı sayıldı. Bağlı çalışma dizinleri ortak Git diziniyle eşlendi. Kişisel proje listesi, rapor ve yedekler yerelde tutuldu.

| Kontrol | Sonuç |
|---|---|
| Dizin taraması, Git ortak dizinleri ve `list_projects` | 18 bağımsız proje doğrulandı |
| Codebase Memory `index_repository`, durum ve `index_status` | Eksik beş indeks tamamlandı. 18 proje hazır, iki ek çalışma dizini korundu |
| Agent Memory `projects add`, proje eşlemeli `import` önizlemesi ve uygulaması, `preview` | Önce yedek kopyada, sonra canlıda çıkış 0. Yedi kaynaklı not doğru proje bağlamında görüldü |
| SQLite yedekleme, bütünlük ve satır karşılaştırması | Çıkış 0. Önceki kayıtlar ve adaylar korundu |
| Hindsight yerel `pg_dump -Fc`, MCP retain ve recall, birincil ad eşlemesi | Çıkış 0. İlk adlandırma kontrolü yanlış sayım alanını okuyunca işlem geri alındı. Sayımlar ve içerik özeti ayrı doğrulandıktan sonra tamamlandı |
| 18 yol için yerel API ve üç yeni belge için tarayıcı kontrolü | Çıkış 0. Her proje için bir dokuz bölümlü tarama bulundu |

Bu çalışma envanterdeki eksikleri giderdi. Mevcut grafiklerin tüm kaynak satırlarını yeniden indeksleme ve sürekli eşitleme kapsam dışı. Geri alma gerekirse önceki ve güncel durumu ayrı kopyalarda karşılaştırın. Sonradan oluşturulan kayıtları koruyun. Özel PostgreSQL ve SQLite yedekleri Git'e eklenmedi.
