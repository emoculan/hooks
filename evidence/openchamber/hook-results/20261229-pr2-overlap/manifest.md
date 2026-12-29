# PR #2: Aynı mesajda eşzamanlı Code Mode çağrıları

29 Aralık 2026 · İnceleme düzeltmesi ve doğrulama · `pr2-overlapping-execute` · Hooks `feat/hindsight-checks` · başlangıç `19d8c70`

[İnceleme bulgusu](https://github.com/emoculan/hooks/pull/2#discussion_r5089646421): Aynı asistan mesajında iki `execute` çalıştığında ilk biten çağrı tüm mesajın izlenmesini sonlandırıyordu. İkinci çağrıda sonradan başlatılan ve doğrulanan kayıt gözden kaçıyor, ajan gereksiz telafi istiyordu.

[Denetim eklentisi](../../../../plugins/hindsight-wrapper/usage-checks.mjs) her mesaj için açık çağrı kimliklerini tutar. Bir tamamlanma olayı yalnız kendi kimliğini kaldırır. Tekrarlanan ve tanınmayan olaylar diğer çağrıları kapatmaz. Son çağrı bitince o mesajdan yeni bir iç işlem kabul edilmez. Bu sayede geç bir işlem, daha sonra yapılan geçerli ilk aramayı da `late` olarak işaretleyemez. [Kullanım belgesi](../../../../plugins/hindsight-wrapper/README.md#opencode-kullanım-denetimi).

## Doğrulama

[Testler](../../../../plugins/hindsight-wrapper/tests/usage-checks.test.mjs) çağrıların başlama ve bitiş sırasını doğrudan belirler. Aynı test dosyası önce `19d8c70` kaynaklarının geçici kopyasında, sonra düzeltmeyle çalıştı. `TEST` bu dosyadır. `ADAPTER` kurulu adaptörün özel kopyasıdır. Node 26.15.0 ve OpenCode 2.7.0 kullanıldı.

| Kontrol | Sonuç | Kanıt |
|---|---|---|
| `node --test --test-name-pattern='overlapping execute\|unknown execute\|last execute\|late results and background' "$TEST"` | Önce: 3 hata, çıkış 1 | [Önce](baseline.log) |
| Aynı dört senaryo | Sonra: 4/4, çıkış 0 | [Sonra](green.log) |
| `node --test plugins/hindsight-wrapper/tests/*.mjs` | 52/52, çıkış 0 | [Hindsight](hindsight.log) |
| `python3 -IBS hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py --adapter "$ADAPTER" --agent-source hooks/agent-memory/src/agent_memory --hindsight-source plugins/hindsight-wrapper` | 13 grup, çıkış 0 | [Adaptör](adapter.log) |
| `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs` | Eski adaptör: 10/10, çıkış 0 | [Uyumluluk](legacy.log) |
| `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs --notices` | Bildirimli adaptör: 10/10, çıkış 0 | [Bildirimler](notices.log) |

Eşzamanlı çağrı sıralaması birim testlerinde sınandı. Konak testlerinde model ve bellek yanıtları geçici yerel sunucudan geldi. Canlı kurulum, gerçek bellek bankasına test yazımı ve OpenChamber arayüzü kapsam dışındadır.
