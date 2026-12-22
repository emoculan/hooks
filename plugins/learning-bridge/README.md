# learning-bridge (OpenCode V2 eklentisi)

OpenCode V2 olay akışını (`ctx.event.subscribe`) dinleyerek [agent-memory](../../hooks/agent-memory/README.md) kancasının beklediği 6 Codex olayına (`SessionStart`, `UserPromptSubmit`, `Stop`, `PreCompact`, `Interrupt`, `SessionEnd`) dönüştüren köprü eklentisi.

## Ne işe yarar?

- 12 OpenCode oturum olayını izler, yalnızca `options.since` zaman damgasından sonra açılan ana oturumları işler.
- Fork'ları, alt ajan (child) oturumlarını, sentetik/iptal edilmiş istemleri ve `no_memory: true` işaretli mesajları dışarıda bırakır.
- Ara araç anlatımlarını değil, yalnızca nihai asistan yanıtını `Stop` olayıyla yerel `agent_memory_hook.py` betiğine aktarır.
- Geçmiş transkriptleri taramaz; yalnızca canlı akıştaki yeni turları yakalar.

## Kurulum (OpenCode / OpenChamber)

1. Önce [agent-memory kurulumunu](../../hooks/agent-memory/README.md) tamamlayın.
2. Başlangıç zaman damgası üretin:
   ```bash
   node -e "console.log(Date.now())"
   ```
3. `~/.config/opencode/opencode.json` (veya OpenChamber **Settings → Plugins → Add plugin → Path**) içine ekleyin:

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

## Seçenekler (`options`)

| Alan | Zorunlu | Varsayılan | Açıklama |
|---|---|---|---|
| `since` | Evet | — | Yalnız bu Unix milisaniye zaman damgasından sonra oluşturulan oturumlar işlenir. |
| `hookScript` | Hayır | `../../hooks/agent-memory/bin/agent_memory_hook.py` | Çalıştırılacak `agent_memory_hook.py` yolu. |
| `pythonBinary` | Hayır | `python3` (Windows'ta `python`) | Python çalıştırılabilir dosyası. |
| `codexHome` | Hayır | `$CODEX_HOME` veya `~/.codex` | `agent-memory` verilerinin tutulduğu kök klasör. |
| `openchamberOnly` | Hayır | `true` | `false` yapılırsa OpenChamber dışındaki OpenCode CLI oturumları da yakalanır. |

## Test

```bash
node --test plugins/learning-bridge/learning.test.mjs
```
