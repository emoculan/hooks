# workspace-guard (OpenCode V2 eklentisi)

OpenCode V2 ve OpenChamber oturumlarına `repo-guard` koruma kancasını, oturum başlangıç bağlamını ve isteğe bağlı proje-bazlı MCP/ajan/skill kayıtlarını bağlayan portatif eklenti.

> **OpenChamber yerleşik Hooks notu:** OpenChamber artık **Settings → OpenCode → Hooks** üzerinden Codex benzeri komut kancaları çalıştırır. `repo-guard` komutları OpenCode araç adları/olay alanları için ince bir adaptörle doğrudan **Settings → Hooks** içine eklenebilir. Bu eklenti bağımsız OpenCode CLI oturumları, proje bazlı MCP/ajan/skill kaydı ve mevcut kurulumların geçişi için alternatif yol olarak kalır. Yerleşik Hooks'ta kanca çalışma sonuçları oturum zaman çizelgesinde (chat canvas) hook notice satırları olarak görünür: hata/blok/zaman aşımı/callback hataları kalın punto ve kırmızı bantta genişletilebilir ayrıntıyla, başarılı `UserPromptSubmit`, `SessionStart`, `Stop`, `PreCompact`, `Interrupt`, `SessionEnd`, `PermissionRequest` çalışmaları gri özet satırı olarak gösterilir; `PreToolUse`/`PostToolUse` başarıları yalnızca hata/blok durumunda görünür. Bu, **Settings → Hooks** sayfasının çalıştırma geçmişi/lastRun görünürlüğü değildir; ayrıntılar [kök README](../../README.md#hook-çalışma-görünürlüğü) bölümünde.

## Kayıtlı hook'lar (2)

| Hook | Ne yapar? |
|---|---|
| `tool: execute.before` | `shell`, `read`, `edit`, `write`, `patch` ve MCP dosya aracı çağrılarını `repo-guard.js` (ve proje içinde `.codex/hooks/repo-guard.js` varsa yerel koruma scripti) üzerinden geçirir. |
| `session: context` | Oturumun ilk çağrısında (`SessionStart` / alt ajanlarda `SubagentStart`) `repo-guard.js session` ve kuruluysa `codebase-memory-mcp hook-augment` çıktısını sistem bağlamına ekler. |

## Kurulum (OpenCode / OpenChamber)

1. İsteğe bağlı olarak proje-özel MCP/ajan tanımlamak isterseniz şablonu kopyalayın:
   ```bash
   cp plugins/workspace-guard/projects.example.json plugins/workspace-guard/projects.json
   ```
   > `projects.json` dosyası `.gitignore` içindedir; kişisel proje yollarınız Git'e eklenmez.
2. OpenChamber'da **Settings → Plugins → Add plugin → Path** yolunu izleyerek veya `~/.config/opencode/opencode.json` içine aşağıdaki kaydı ekleyerek etkinleştirin:

```jsonc
{
  "plugins": [
    {
      "package": "<HOOKS_REPO>/plugins/workspace-guard",
      "options": {
        "guardScript": "<HOOKS_REPO>/hooks/repo-guard/repo-guard.js"
      }
    }
  ]
}
```

## Seçenekler (`options`)

| Alan | Varsayılan | Açıklama |
|---|---|---|
| `guardScript` | `../../hooks/repo-guard/repo-guard.js` | Çalıştırılacak genel `repo-guard.js` yolu. |
| `projectsFile` | `./projects.json` | Proje bazlı MCP, alt ajan ve ek skill klasörü tanımlarını içeren JSON dosyası. |
| `localGuardRelPath` | `.codex/hooks/repo-guard.js` | Proje kökünde bu dosya varsa genel kancadan sonra otomatik çalıştırılır. |
| `nodeBinary` | `process.execPath` | Node.js çalıştırılabilir dosya yolu. |
| `codebaseMemoryBin` | `opencode.json` içindeki MCP komutu | Kuruluysa başlangıçta `hook-augment` çalıştırılacak `codebase-memory-mcp` yolu. |
