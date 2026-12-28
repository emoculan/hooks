# Kanca kapsamı ve oturum bağlamı

27 Aralık 2026 · Yerel uygulama ve doğrulama · Kanca ve bellek testleri geçti.

[Repo Guard](../../../hooks/repo-guard/repo-guard.js#L270) görünür yazma hedeflerini [oturumdaki Git kökü, çalışma ağacı, dal ve varsa dosya sınırıyla](../../../hooks/repo-guard/repo-guard-scope.js#L98) karşılaştırır. `scope finish --task` yalnız belirtilen görevin hedeflerini kapatır. Aynı oturumdaki eşzamanlı güncellemelerde eski kayıt yenisinin üzerine yazılmaz. [Temizlik denetimi](../../../hooks/repo-guard/repo-guard-cleanup.js#L273) riskli kopyaları atlar ve sıfırdan farklı kod döndürür. Tarama yalnız önizleme yapar. [İş akışı](../../../hooks/repo-guard/repo-guard-workflow.md) tek hedef, önizlemedeki HEAD ve teslimdeki her kanıt için doğrulama gerektirir. Kanca betiklerin içindeki her yazmayı göremez. Git ana dal kuralı ve ayrı onaylar geçerlidir.

[Hindsight](../../../plugins/hindsight-wrapper/codex-hook.mjs#L18) oturum açılırken ayrıntılı yönerge verir. Her mesajdaki metin 1605 karakterden 261'e indi. Kayıt biçimi araç şemasında korunur. Kısaltma sırasında tarama yönergesi kaybolursa kanca oturum başında `key=project-scan` bilgisini ekler. [OpenChamber testi](../../../hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py#L31) kapsam dosyasını da geçici dizine kopyalar.

| Kontrol | Çıkış ve sonuç |
|---|---|
| `node --test --test-reporter=spec hooks/repo-guard/*.test.mjs plugins/hindsight-wrapper/tests/*.test.mjs` ve örnek proje yapılandırması | 0 · 31 koruma, 15 Hindsight ve 2 yapılandırma testi geçti |
| Kurulu kancaların birebir kopyasıyla aynı koruma paketi | 0 · 31 test geçti |
| `python3 -IBS -m unittest discover -s hooks/question-gate -p 'test_question_gate*.py' -v` | 0 · 26 test geçti |
| `python3 -IBS hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py --adapter <önceki-kopya> --agent-source hooks/agent-memory/src/agent_memory --hindsight-source plugins/hindsight-wrapper` | Eksik test bağımlılığıyla 1, düzeltmeden sonra 0 · 11 kontrol geçti |
| Kurulu Hindsight girişinde `python3 -IBS -m unittest discover -s plugins/hindsight-wrapper/tests -p test_hook_warning.py -v` | 0 · uyarı ve gizlilik kontrolü geçti |
| İçerik karşılaştırması ve `git diff --check` | 0 · ilk kurulumda kaynakla aynı, boşluk hatası yok |
| Önceden stage edilmiş değişiklikler hariç aynı Node komutuyla kanca testleri | 1 · tarama anahtarı eksikti. Kancada korunduktan sonra 0 · 31 koruma ve 14 Hindsight testi geçti |

[Temizlenmiş test günlüğü](tests.log) yalnız test adları ve sonuçları içerir. Değişiklik öncesi kopyalar ve özetler Codex kullanıcı dizinindeki özel yedektedir. Geri almada yedekleri son güncellemeden başlayarak incele. Dosya güncel özetle eşleşirse ilgili sürümü geri yükle. Önceden var olan yerel düzenlemeleri koru. Oturum, izin ve bekleyen temizlik kayıtlarını koru. Gerçek worktree kaldırma, bellek indeksi silme, uzak işlem ve Windows çalıştırması yapılmadı.
