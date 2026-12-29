# OpenChamber kanca sonuçları

28 Aralık 2026 · Uygulama, bağımsız inceleme ve doğrulama · `hook-result-notices` · Hooks `feat/hindsight-checks`

Kapsam: [kanca sonuçlarını hazırlayan adaptör](../../../hooks/agent-memory/install/openchamber-results.py.inc), [mesaj bağlamı](../../../hooks/agent-memory/install/openchamber-context.py.inc), [yükseltici](../../../hooks/agent-memory/install/prepare-openchamber-hook-outcomes.py), [Hindsight denetimi](../../../plugins/hindsight-wrapper/usage-checks.mjs) ve [geçici sonuç iletimi](../../../plugins/hindsight-wrapper/usage-policy.mjs). [Ortak v1 alanları, kurulum ve geri alma](../../../hooks/agent-memory/OPERATIONS.md#kanca-sonuç-bildirimleri). Arayüz ve kartların yerelleştirilmesi ayrı OpenChamber çalışma ağacındadır.

## Kabul

Önceki sürümde başarılı başlangıç kancasında sonuç alanı bulunmadığı ve aynı kullanıcı mesajına özel kapanış sonucunun oluşmadığı testlerle gösterildi. Yeni sürümde `Stop` kancası yalnız aynı oturum, dizin ve mesaj için geçerli sonucu iletir. Erişim kapatıldığında bilgi taşımaz. Hatalı kayıt, gereksiz kayıt ve doğrulanmış kayıt ayrı durumlardır. Başlığın paylaşılması için başarılı kayıt, güvenli biçim ve ajanın açık işareti birlikte gerekir. Kalıcı rapor başlık, sorgu, belge kimliği veya özet içermez.

Soru kontrolü `pending` değerini doğrular. `PreToolUse` sonuçları veri aktarımı, onay ve engelleme davranışlarını korur. Kapanış için ek çıkarım, otomatik konuşma kaydı veya yeni bir ajan çalıştırılmaz. Kullanıcıya ait canlı ayarlar değiştirilmeden, geçici dizinde kurulum ve geri alma sınandı.

Bağımsız incelemede üç hata bulundu. Başlık onayı beklerken tamamlanan başka bir kayda taşınabiliyordu. Bazı iç içe bellek kapatma ve çatallanma alanları atlanıyordu. Geçersiz dizin girdisi süreç dizinine düşebiliyordu. Üçü de önce yeniden üretildi. Onay belirli kayıt nesnesine bağlandı, kapsam kontrolleri eşleştirildi ve `Stop` girdisinin mutlak dizin doğrulaması öne alındı. [Yarış ve başlık testleri](../../../plugins/hindsight-wrapper/tests/usage-checks.test.mjs) ile [adaptörün geçersiz girdi testleri](../../../hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py) düzeltmelerle geçti.

## Tekrar doğrulama

Komutlar depo kökünden çalıştırıldı. `ADAPTER` mevcut yerel adaptör, `CANDIDATE` özel dizinde `prepare-openchamber-hook-outcomes.py --output` ile hazırlanmış kopyadır. `CBM_REVIEWED_ORIGINAL` testlerde geçerli özgün eklenti yedeğini gösterir. Günlüklerde yalnız sentetik veriler ve test durumları vardır.

| Kontrol | Sonuç | Kanıt |
|---|---|---|
| `python3 -IBS hooks/agent-memory/tests/verify_openchamber_adapter.py --adapter "$CANDIDATE" -v` | 19 geçti, çıkış 0 | [Adaptör](adapter.log) |
| `python3 -IBS hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py --adapter "$ADAPTER" --agent-source hooks/agent-memory/src/agent_memory --hindsight-source plugins/hindsight-wrapper` | 13 kontrol grubu geçti, çıkış 0 | [Sonuç sözleşmesi](outcomes.log) |
| `python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py' -q` | 59 geçti, çıkış 0 | [Agent Memory](agent-memory.log) |
| `python3 -B -m unittest discover -s hooks/question-gate -p 'test_*.py' -q` | 26 geçti, çıkış 0 | [Soru kontrolü](question-gate.log) |
| `node --test plugins/hindsight-wrapper/tests/*.mjs` | 38 geçti, çıkış 0 | [Hindsight](hindsight.log) |
| `node hooks/agent-memory/tests/model-context-acceptance.mjs "$READER" "$CBM_PLUGIN"` | Geçti, çıkış 0 | [Bağlam okuyucusu](context.log) |
| `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs --notices` | 8 geçti, çıkış 0 | [Yeni adaptör](host-notices.log) |
| `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs` | Aynı 8 senaryo eski adaptörle geçti, çıkış 0 | [Uyumluluk](host-compatible.log) |
| İki eski adaptörün çıktısını karşılaştırma, geçici `--apply --expected-sha256`, tekrar uygulama ve geri alma | 5 kontrol geçti, çıkış 0 | [Yükseltme](upgrade.log) |

OpenCode 2.6.7 ile [konak testi](../../../plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs), geçici bir kullanıcı dizininde gerçek OpenCode, model bağlamı eklentisi, adaptör ve MCP sunucusunu çalıştırır. OpenChamber'ın istem ve kapanış iletimini test köprüsü gerçekleştirir. Model ve bellek hizmetinin HTTP yanıtları yerel test sunucusundan gelir. Test, OpenChamber arayüzünü başlatmaz ve gerçek bankaya deneme verisi yazmaz.

Eşzamanlı paket çalıştırmalarından birinde eski adaptörle `saved` senaryosu üç yerine dört model isteği gördü. İlk ölçüm hangi adımın eksik olduğunu ayırt etmiyordu. Teste yalnız durum kodlarını ve istek türlerini içeren hata tanısı eklendi. İki eşzamanlı hedefli denemede ve ardından ayrı çalıştırılan iki tam pakette bu durum tekrarlanmadı. İlk sapmanın nedeni kesinleşmedi.
