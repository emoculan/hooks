# Kanca sonuçları: yalıtılmış doğrulama

29 Aralık 2026 · Doğrulama · `hook-notices-verification` · Hooks `379620e398d7e095849f39c5c9e0f45bb6cc0847` · OpenCode 2.7.0 · Node 26.15.0

**Sonuç:** Üç sekizli senaryo paketi ve OpenChamber sunucusuyla veri uyumu geçti. Eski adaptörle yapılan ek eşzamanlı kayıt sınamasında bir sapma var. Bu kayıt [önceki doğrulamayı](../manifest.md) tamamlar. Canlı kurulum, masaüstü arayüzü ve OpenChamber dallarının birlikte çalıştırılması bu testin dışındadır.

## Yalıtım

Testlere yalnız Hooks çalışma ağacı ve özel bir geçici dizin verildi. Makinedeki 12 girdi bu dizine kopyalandı. Her konak kendi geçici kullanıcı klasörü, veritabanı, önbelleği ve işletim sisteminin seçtiği yerel bağlantı noktasında çalıştı. OpenCode `--standalone` kullandı. Model ve bellek yanıtları yerel test verileriydi. Gerçek bankaya deneme verisi yazılmadı. OpenChamber'ın diğer çalışma ağacı, uygulaması ve test süreçleri kullanılmadı.

## Sonuçlar

Komutlar depo kökünden yürütüldü. `ADAPTER` özel kopyadan `prepare-openchamber-hook-outcomes.py --output` ile hazırlanan dosya; `READER`, `CBM_PLUGIN` ve `CBM_REVIEWED_ORIGINAL` yalıtılmış girdilerdir. `HOST` [OpenCode doğrulama betiğidir](../../../../plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs).

| Kontrol | Sonuç | Kanıt |
|---|---|---|
| `node --test plugins/hindsight-wrapper/tests/*.mjs` | 38 geçti, çıkış 0 | [Hindsight](hindsight.log) |
| `python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py' -q` | 59 geçti, çıkış 0 | [Agent Memory](agent-memory.log) |
| `python3 -B -m unittest discover -s hooks/question-gate -p 'test_*.py' -q` | 26 geçti, çıkış 0 | [Soru kapısı](question-gate.log) |
| `python3 -IBS hooks/agent-memory/tests/verify_openchamber_adapter.py --adapter "$ADAPTER" -v` | 19 geçti, çıkış 0 | [Adaptör](adapter.log) |
| `python3 -IBS hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py --adapter "$ADAPTER" --agent-source hooks/agent-memory/src/agent_memory --hindsight-source plugins/hindsight-wrapper` | 13 grup geçti, çıkış 0 | [Sonuçlar](outcomes.log) |
| `node hooks/agent-memory/tests/model-context-acceptance.mjs "$READER" "$CBM_PLUGIN"` | Geçti, çıkış 0 | [Bağlam](context.log) |
| `node "$HOST" --notices` | 8/8, çıkış 0 | [Aday](host-notices.log) |
| `node "$HOST"` | 8/8, çıkış 0 | [Önceki adaptör](host-compat.log) |
| `node "$HOST" --installed --notices` ve geçici `HOME` | 8/8, çıkış 0 | [Geçici kurulum](staged-notices.log) |
| Özel kopyada yanlış özetle ret, yedek, doğru `--apply`, tekrar uygulama, geri alma | 12 girdinin ilk içerikleri doğrulandı, çıkış 0 | [Geri alma](rollback.log) |

## Sunucu sözleşmesi

OpenChamber `cea08d332720288363633780f17fcd7f9337ca9a` commitinden `git show` ile `packages/web/server/lib/hooks/result-notice.ts`, `shared/guards.ts` ve `shared/object-guards.ts` geçici alana alındı. Node ile türler kaldırılıp `readHookResultNotice` çağrıldı. [Gerçek adaptör senaryolarındaki](../../../../hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py) çıkışlardan yalnız `hookSpecificOutput.notice` ve olay adı kullanıldı. 16 olay/bileşen eşleşmesindeki **70/70** sonuç değişmeden okundu. Altı uyarı ve üç engelleme başarı alanı taşımadı. Bilinmeyen alan, yanlış olay/sürüm, geçersiz konu ve eksik kayıt sınamaları geçti. [Sözleşme ölçümü](contract.log), çıkış 0. Bu sınama kartın görünümünü ölçmez.

## Eşzamanlı kayıt

`node --test --test-name-pattern='MCP: saved$' "$HOST"` dört kez ikişer bağımsız süreçte çalıştı. Eski adaptörde [7/8 geçti](repeat-saved.log); toplu çıkış 1. Üçüncü çiftin ilk sürecinde dört sağlayıcı isteğinden sonuncusu telafiydi. Bellek sunucusu sıfır arama ve sıfır yazma isteği aldı. Belge kararı `updated`, arama ve kayıt `missing` kaldı. Kayıt başarısı bildirilmedi.

Özel test kopyasında MCP başlangıcı, araç çağrıları ve HTTP işlem türleri ölçüldü. Düşük öncelikli üçer çiftlik tekrarlar [eski adaptörle 6/6](trace-pairs.log) ve [adayla 6/6](measured-notices.log) geçti, çıkış 0. Her çalışmada bir arama, bir yazma, üç sağlayıcı isteği ve sıfır telafi görüldü. Ek kontrol için aynı test kopyasında MCP sunucu listesi boş bırakıldı. [Eski](negative-compat.log) ve [yeni adaptör](negative-notices.log) aynı eksik sonuçları ve tek telafiyi üretti; iki olumsuz kontrol de geçti, çıkış 0. Bu, araç bulunmadığında görülen davranışı doğruluyor. İlk sapmada araçların neden çağrılmadığı kesinleşmedi.
