# Codex araçlarının OpenChamber karşılıkları (örnek talimat)

Bu dosyayı `runtime.md` adıyla kopyalayıp kendi ortamınıza göre uyarlayabilir ve
`opencode.json` içindeki `instructions` listesine ekleyebilirsiniz.

- OpenChamber'da kullanıcı soruları ve onaylar yerleşik beklemeli form / soru kutusu ile alınır.
  Codex CLI'ye özgü `question_gate.py ask` yalnızca Codex oturumlarında kullanılır.
- Tarayıcı doğrulaması için OpenChamber'ın yerleşik tarayıcı panelini, sohbet içi görselleştirmeler
  için yerleşik render/görsel araçlarını kullanın.
- Codex'in işletim sistemi düzeyindeki sandbox kuralları OpenCode'un araç izinleriyle birebir aynı değildir.
