# Hindsight kayıt biçimi

27 Aralık 2026 · Uygulama ve doğrulama · session-memory/record-format · Biçim doğrulandı

[Belge düzeni](../../../../plugins/hindsight-wrapper/README.md#hindsight-kayıt-düzeni) · [Ajan talimatı](../../../../plugins/hindsight-wrapper/instructions.mjs) · [MCP](../../../../plugins/hindsight-wrapper/mcp-server.mjs) · [İstemci](../../../../plugins/hindsight-wrapper/memory-client.mjs) · [Yerel kayıt hizmeti](../../../../plugins/hindsight-wrapper/memory_api_session.py)

Kullanıcının seçtiği örneğin asıl belgesindeki dokuz bölüm ve dosya adı düzeni incelendi. Örnek metin ve özel dizinler aktarılmadı. Yeni proje taraması aynı bölüm sırasıyla bir kez kaydedildi. Eski belgelerde geriye dönük değişiklik yapılmadı. Tekil notlar ilgili bölümlerle sınırlı tutuldu.

| Doğrulama | Çıkış ve sonuç | Kayıt |
|---|---|---|
| `python3 -B -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -q` | 0, 56 test | [Python](python.log) |
| `node --test --test-isolation=none plugins/hindsight-wrapper/tests/{record-format.test,session-memory.test,test_panel}.mjs` | 0, 14 test | [Node](node.log) |
| `systemctl --user restart hindsight-session-memory.service`, yerel MCP retain ve recall, panelde belge okuma ve tarayıcı kontrolü | 0, iki hizmet etkin, belge adı görünür ve dokuz bölüm doğru sırada | [Kurulu ortam](live.log) |

[Biçim testleri](../../../../plugins/hindsight-wrapper/tests/test_record_format.py) eksik, yinelenen ve boş alanlar ile eşzamanlı yazımları sınar. [MCP testleri](../../../../plugins/hindsight-wrapper/tests/record-format.test.mjs) hata mesajı, kanca ve dönen belge kimliğini denetler. Yönetim paneli belgeyi açarken kapalı LLM günlükleri için yardımcı bir istek de gönderdi. Bu istek HTTP 500 aldı. Belge ve proje listesi okunabildi. Model günlüklerine erişim açılmadı.

Geri alma için bu geçişin özel yerel yedeğinden veri hizmeti, istemci, MCP ve talimat dosyalarını geri yükleyip kullanıcı veri hizmetini yeniden başlatın. Oluşmuş belgeler korunur.
