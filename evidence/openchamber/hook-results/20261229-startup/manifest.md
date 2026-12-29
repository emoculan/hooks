# Hindsight: gecikmiş MCP başlangıcı

29 Aralık 2026 · Uygulama, bağımsız inceleme ve doğrulama · `hindsight-startup-race` · Hooks `feat/hindsight-checks`, başlangıç `fa99b2c` · OpenCode 2.7.0 · Node 26.15.0

**Sonuç:** İki adaptörde de 2,6 saniyelik MCP gecikmesiyle arama ve kaydın atlandığı görüldü. Düzeltmeden sonra aynı senaryoda bir arama, bir kayıt, üç model isteği ve sıfır telafi gerçekleşti. [İlk kesintinin](../20261229-isolated/repeat-saved.log) bağlantı zamanı kaydedilmemişti. O sürümde gecikme eklenmeden tekrarlanan [24 deneme](baseline.log) geçti. Bu nedenle ilk kesintinin de aynı nedenden kaynaklandığı kesinleştirilemedi.

## Bulgular ve düzeltme

OpenCode 2.7.0, [araç listesini](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/core/src/session/context.ts#L212-L251) `context` kancasından önce seçiyor. Bu aşamada [MCP bağlantısını beklemek için](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/core/src/mcp/index.ts#L1474-L1493) bağlantı girişiminin başlangıcından itibaren en fazla iki saniye ayırıyor. [Zaman ölçümünde](timing.log) ilk istek 2041 ms'de gönderildiğinde Hindsight hâlâ `pending` durumundaydı. Dış `execute` tamamlandı, iki iç MCP çağrısı da başlamadı. [Düzeltme öncesi testler](before.log) aynı eksikleri ve dördüncü istekte tek telafiyi gösterdi.

[Denetim eklentisi](../../../../plugins/hindsight-wrapper/usage-checks.mjs) `prompt` aşamasında yalnız `hindsight` bağlantısı beklemedeyken durum olayını izler. Abonelikten sonra durumu yeniden okur. Dört saniyelik üst sınır oturum, bağlantı durumu ve olay beklemelerinin toplamına uygulanır. Süre dolunca veya bağlantı sonuçlanınca abonelik iptal edilir. Eklenti sunucu başlatmaz ve bellek isteği göndermez. [İzin denetimi](../../../../plugins/hindsight-wrapper/usage-policy.mjs) ilk mesajın adaptör dosyası henüz oluşmamışsa yerel durum kontrolüne izin verir; denetimin etkinleşmesi için mesaj izni ve oturum durumu doğrulanmaya devam eder.

Bağımsız incelemede A, B, tekrar A sırasındaki ikinci A'nın beklemeyi atladığı ve yalnız adaptör durumuna kaydedilmiş retlerin gereksiz bekleme doğurduğu saptandı. İki durum testle yeniden üretildi. Bekleme mesaj ve oturum kimliğine bağlandı; kalıcı retler durum sorgusundan önce denetleniyor. [Birim testleri](../../../../plugins/hindsight-wrapper/tests/usage-checks.test.mjs) bağlantı olayının sanal saat ilerletilmeden beklemeyi sonlandırdığını, geciken durum okumasını, izin iptalini ve tek telafiyi de doğruluyor.

## Doğrulama

Komutlar depo kökünden, ayrı geçici kullanıcı dizinleriyle çalıştı. `HOST` [konak testidir](../../../../plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs). `ADAPTER` mevcut adaptörün özel kopyasıdır. OpenCode `--standalone` ve gerçek yerel MCP süreci kullanıldı. Model ve bellek HTTP yanıtları yalnız test sunucusundan geldi. Deneme verisi canlı bankaya yazılmadı. OpenChamber arayüzü, diğer çalışma ağacı ve canlı kurulum kapsam dışındadır.

| Komut | Sonuç | Kanıt |
|---|---|---|
| `node --test plugins/hindsight-wrapper/tests/*.mjs` | 44/44, çıkış 0 | [Birim](unit.log) |
| `node "$HOST"` | 10/10, çıkış 0 | [Eski adaptör](host-old.log) |
| `node "$HOST" --notices` | 10/10, çıkış 0 | [Yeni adaptör](host-new.log) |
| `node "$HOST" --installed --notices` (geçici kurulum) | 10/10, çıkış 0 | [Geçici kurulum](host-installed.log) |
| `python3 -IBS hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py --adapter "$ADAPTER" --agent-source hooks/agent-memory/src/agent_memory --hindsight-source plugins/hindsight-wrapper` | 13 grup, çıkış 0 | [Bildirim sözleşmesi](outcomes.log) |
| `node --test --test-name-pattern="MCP: $CASE$" "$HOST"` ve `node --test-name-pattern="MCP: $CASE$" "$HOST" --notices` | 24/24, çıkış 0 | [Eşzamanlı denemeler](concurrent.log) |
| Canlı dosyaların başlangıçtaki SHA-256 değerleri ve geçici kurulumdaki eklenti dosyalarının kaynakla karşılaştırılması | 10 canlı dosya değişmedi, 3 kurulum dosyası eşleşti, çıkış 0 | [Yalıtım](isolation.log) |

Eşzamanlı denemelerde her adaptör için dörder `saved` çifti ve ikişer `slow-start` çifti çalıştırıldı. Bir çiftte iki ayrı süreç, iki ayrı geçici kullanıcı dizini ve işletim sisteminin belirlediği bağlantı noktaları kullanıldı. Her süreçte tam bir arama, bir yazma ve sıfır telafi doğrulandı.

Ek ölçüm için konak testinin özel kopyasına yalnız olay adları, göreli süreler ve durum kodları kaydeden izleme eklendi. 2,6 ve 3,3 saniyelik gecikmelerde araçlar ilk istekte hazırdı. Altı saniyelik gecikmede ilk istek yaklaşık 4,2 saniyede gönderildi. Bu olumsuz kontrolde sohbet devam etti, tek telafi ile sonuç `incomplete` kaldı, kayıt veya konu gösterilmedi. [Ölçüm](timing.log) eklenti kurulumu başlangıcına göre milisaniye cinsindendir.

Geri alma: [Kurulum yönergesindeki](../../../../plugins/hindsight-wrapper/README.md#opencode-kullanım-denetimi) üç eklenti dosyasını birlikte önceki sürümüne döndürün. Bu test için canlı sistemde geri alma gerekmiyor.
