# Proje belleği ve kanca teslimi

28 Aralık 2026 · Uygulama, bağımsız inceleme ve doğrulama · session-memory/project-delivery

İnceleme, proje kaydı kaybolduğunda eski sahibin bilgilerinin okunabilmesini ya da bir içe aktarmanın eski kimliğe yazabilmesini ortaya çıkardı. Ayrıca aynı adlı farklı bir veritabanını seçme riski vardı. [Kayıt defteri](../../../plugins/hindsight-wrapper/project_lifecycle.py), [proje okuma ve yazma](../../../hooks/agent-memory/src/agent_memory/store.py), [Hindsight yönlendirmesi](../../../plugins/hindsight-wrapper/memory_api_session.py) ve [geçiş hedefi](../../../plugins/hindsight-wrapper/project_layout.py) için düzeltmeler ve regresyon testleri eklendi. İkinci incelemede bu bulgular kapandı.

[Sonuç günlüğü](tests.log) yalnız kontrol adını ve sonuçlarını içerir. Gerçek kullanıcı kaydı, proje adı, yerel kullanıcı yolu veya hizmet anahtarı kullanılmadı. Eski kanıt metinlerinde özel adlar ayıklandı. Bu kayıtta yalnız yalıtılmış testlerin sonuçları bulunur.

## Boş Git diziniyle eşitleme

[Tarama testi](../../../plugins/hindsight-wrapper/tests/test_project_sync.py) önce kayıt olmadan boş bir `.git` dizinini reddeder. Aynı fiziksel klasöre ait etkin Git dışı kayıtla taramayı tekrarlar. İkinci bir depo da bulunur. Başka sahip, değişen yol, eksik depo, simgesel bağlantı ve aynı adla yeniden oluşturulan klasör önceki sahibin kimliğini devralamaz. Gerçek `git init` sonrasında Git deposu yeniden tanınır.

Aynı modüldeki `test_project_lifecycle` geçici PostgreSQL ve SQLite verileriyle eşitlemeyi uygular. Kayıt dosyası bayt düzeyinde aynı kalır. Agent Memory kimliği, Hindsight bankası ve indeks yolu korunur. Arşiv oluşmaz. Önceki sürümde kayıtlı klasör senaryosu başarısızdı. Düzeltmeden sonra bu iki test de geçti.

## Tekrar doğrulama

Yedi test grubunda toplam 220 test geçti. Depo kökünden, ayrı bir geçici kullanıcı dizini ve geçici dosya alanı kullanın. Hindsight için yerel motorun Python ortamı, pgvector içeren PostgreSQL ikilileri ve SQLite gereklidir. Test kümesi yalnız Unix soketi dinleyen geçici bir PostgreSQL kümesi kurar. Çalışan veritabanını veya kullanıcının bellek dizinlerini test girdisi olarak kullanmayın.

| Komut ve koşul | Sonuç |
|---|---|
| `python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py'` ve yerel, doğrulanmış `CBM_REVIEWED_ORIGINAL` | 59 geçti |
| `python -IB -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py'` ve `SYNC_TEST_PGBIN` | 84 geçti. Ağsız çalışma gerektiren tek test ayrı çalıştırıldı |
| `SYNC_TEST_CBM="$CBM_BINARY" sh plugins/hindsight-wrapper/tests/test-graph-isolated.sh` | 1 geçti. Linux, bubblewrap ve yerel Codebase Memory ikilisi gerekir |
| `node --test --test-isolation=none plugins/hindsight-wrapper/tests/*.test.mjs plugins/hindsight-wrapper/tests/test_panel.mjs` | 16 geçti |
| `node --test --test-isolation=none plugins/learning-bridge/learning.test.mjs` | 3 geçti |
| `python3 -B -m unittest discover -s hooks/question-gate -p 'test_*.py'` | 26 geçti |
| `node --test hooks/repo-guard/*.test.mjs` | Yalıtılmış geçici dosya sisteminde 31 geçti |
| `systemd-analyze --user verify` ile üç `coding-project-sync` birimi | Çıkış 0, hizmet başlatılmadı |
| `detect-secrets scan --no-verify .` ve yerel ad/yol kontrolü | Sekiz eşleşme elle incelendi. Dört dosya özeti ile örnek veya değişken adları. Kimlik bilgisi bulunmadı |

İlk çalışmada sahte Hindsight modülleri sonraki PostgreSQL testlerini etkiledi. Yalnız ilgili testin kapsamına alınarak giderildi. Geçici dosya sisteminin üstündeki dış Git işareti üç Repo Guard senaryosunu etkiledi. Yalıtılmış boş geçici dizinde tüm küme doğrulandı. Kayıt kaybı, izinlerin korunması, kesilen taşıma, yolun yeniden kullanımı, arşivden dönüş ve gerçek kod indeksinin yeniden oluşturulması sınandı. Geçiş hedefi kimlik denetimi sentetik PostgreSQL yanıtlarıyla doğrulandı. Canlı geçiş, canlı temizlik ve hizmetlerin yeniden başlatılması kapsam dışındadır.

Geri alma ve kurulum için [işletim notları](../../../plugins/hindsight-wrapper/README.md#coding-projelerini-otomatik-kaydetme) ve [Agent Memory kılavuzu](../../../hooks/agent-memory/OPERATIONS.md) geçerlidir. Kayıt defteri kaybında eski dizin sahipleri yeniden tahmin edilmez.
