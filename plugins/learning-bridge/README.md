# learning-bridge (OpenCode V2 eklentisi)

Bu portatif eklenti, [agent-memory](../../hooks/agent-memory/README.md) kancasının ürettiği mevcut bellek bağlamını ve bilinçli kayıt hatırlatmasını `session.hook("context")` içindeki mevcut model isteğine ekler. Geçmiş veya canlı konuşma metnini yakalamaz, otomatik öğrenme işi üretmez, yeni kullanıcı veya sentetik ajan turu başlatmaz.

OpenChamber yerleşik Hooks ve model-bağlamı adaptörü etkinse bu eklentiye ayrıca ihtiyaç yoktur. Bağımsız OpenCode V2 kurulumunda portatif alternatif olarak kullanılabilir.

## Kurulum

Önce [agent-memory kurulumunu](../../hooks/agent-memory/README.md) tamamlayın. Yeni oturumlar için bir başlangıç zamanı belirleyin (`node -e "console.log(Date.now())"`). `~/.config/opencode/opencode.json` içine ekleyin:

```jsonc
{
  "plugins": [
    {
      "package": "<HOOKS_REPO>/plugins/learning-bridge",
      "options": {
        "since": 1735689600000,
        "hookScript": "<HOOKS_REPO>/hooks/agent-memory/bin/agent_memory_hook.py"
      }
    }
  ]
}
```

| Seçenek | Varsayılan | Açıklama |
|---|---|---|
| `since` | Gereklidir | Oturumun minimum oluşturulma Unix milisaniyesi. |
| `hookScript` | Paketteki yerel hook | Kanca betiği yolu. |
| `pythonBinary` | `python3` (`python` Windows) | Python yürütülebilir dosyası. |
| `codexHome` | `$CODEX_HOME` veya `~/.codex` | Agent Memory veri kökü. |
| `openchamberOnly` | `true` | Bağımsız OpenCode CLI dahil etmek için `false`. |

Eski, fork edilmiş, alt oturum, başka dizindeki ve `no_memory` işaretli oturumlar otomatik bağlam köprüsüne alınmaz. Yetkili ana oturumun bağlamıyla çalışan alt ajan doğrudan `remember` seçimi yapabilir. Kanca yalnız etkin oturum kimliği ve çalışma diziniyle çağrılır. Var olan kullanıcı mesajına eklenen bağlam metni kayıt gerekip gerekmediği kararını mevcut ajana bırakır.

## Test

```bash
node --test plugins/learning-bridge/learning.test.mjs
```
