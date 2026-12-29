# PR #2: İzin kontrolü sırasında tamamlanan düzenlemeler

29 Aralık 2026 · İnceleme düzeltmesi ve doğrulama · `pr2-review-hindsight` · Hooks `feat/hindsight-checks` · başlangıç `700cc3c`

[İnceleme bulgusu](https://github.com/emoculan/hooks/pull/2#discussion_r5089454187): `hindsight_check` izin kontrolü için beklerken bir düzenleme tamamlanırsa eski çağrı, düzenlemenin sıfırladığı belge kararı ile atlama gerekçesini geri yazabiliyordu. Düzenleme sonrasında verilen yeni bir kararı da ezebiliyordu.

[Eklenti](../../../../plugins/hindsight-wrapper/usage-checks.mjs) her kullanıcı mesajı için başarılı düzenlemeleri sayar. Denetim başlarken alınan sayaç değeri, izin kontrolünden sonra karar uygulanmadan önce karşılaştırılır. Arada `patch`, `edit` veya `write` başarılı olmuşsa eski karar reddedilir. Güncel bir karar yoksa mevcut tek telafi devreye girer. Başarısız düzenleme sayacı değiştirmez. [Kullanım belgesi](../../../../plugins/hindsight-wrapper/README.md#opencode-kullanım-denetimi).

[Regresyon testleri](../../../../plugins/hindsight-wrapper/tests/usage-checks.test.mjs) izin yanıtını ilk çağrı için bekletir. Bu sırada düzenleme ve gerektiğinde ikinci karar tamamlanır. Sonra ilk yanıt serbest bırakılır. Test, zamanı tahmin etmeden iki işlemin sırasını belirler.

## Kanıt

Node 26.15.0, OpenCode 2.7.0. `TEST` yukarıdaki regresyon dosyasıdır. İlk iki satır aynı komutu kullanır. İlk çalıştırmada yalnız test dosyası değiştirilmişti.

| Kontrol | Sonuç | Günlük |
|---|---|---|
| `node --test --test-name-pattern='during authorization\|topic approval is bound' "$TEST"` | Önce: üç düzenlemede telafi atlandı, bir güncel karar ezildi. 4 hata, çıkış 1 | [Önce](red.log) |
| Aynı altı senaryo | Sonra: 6/6, çıkış 0 | [Sonra](green.log) |
| `node --test plugins/hindsight-wrapper/tests/*.mjs` | 49/49, çıkış 0 | [Hindsight](hindsight.log) |
| `python3 -IBS hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py --adapter "$ADAPTER" --agent-source hooks/agent-memory/src/agent_memory --hindsight-source plugins/hindsight-wrapper` | 13 grup, çıkış 0 | [Adaptör](adapter.log) |
| `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs` | Önceki adaptör: 10/10, çıkış 0 | [Uyumluluk](legacy.log) |
| `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs --notices` | Bildirimli adaptör: 10/10, çıkış 0 | [Bildirimler](notices.log) |

`ADAPTER` kurulu adaptörün özel kopyasıdır. Testler geçici kullanıcı dizinleri ve yerel yanıtlarla yürütüldü. Canlı bellek bankasına test verisi gönderilmedi. Bu kontrolde OpenChamber arayüzü ve canlı kurulum kapsam dışındadır.
