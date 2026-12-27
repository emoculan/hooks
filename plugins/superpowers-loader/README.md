# superpowers-loader (OpenCode V2 yükleyici şablonu)

Codex veya yerel bir klasörde kurulu olan 3. parti **Superpowers** eklentisinin `.opencode/plugins/superpowers.js` dosyasını OpenCode V2 / OpenChamber'a bağlamak için ince bir yükleyicidir.

> **OpenChamber yerleşik Hooks notu:** OpenChamber'ın yerleşik Hooks motoru komut tabanlıdır; Superpowers gibi `ctx.skill.transform` ve oturum kancalarını kullanan eklentilerin birebir karşılığı yoktur. Bu yükleyici **Settings → Plugins** yolunda kalır (OpenCode CLI ve OpenChamber için portatif eklenti). Yerleşik Hooks'ta kanca çalışma sonuçları oturum zaman çizelgesinde (chat canvas) hook notice satırları olarak görünür: hata/blok/zaman aşımı/callback hataları kalın punto ve kırmızı bantta genişletilebilir ayrıntıyla, başarılı `UserPromptSubmit`, `SessionStart`, `Stop`, `PreCompact`, `Interrupt`, `SessionEnd`, `PermissionRequest` çalışmaları gri özet satırı olarak gösterilir; `PreToolUse`/`PostToolUse` başarıları yalnızca hata/blok durumunda görünür. Bu, **Settings → Hooks** sayfasının çalıştırma geçmişi/lastRun görünürlüğü değildir; ayrıntılar [kök README](../../README.md#hook-çalışma-görünürlüğü) bölümünde.

> Superpowers'ın kendi kaynak kodu 3. parti olduğu için bu depoya kopyalanmamıştır.

## Ne işe yarar?

Superpowers'ın OpenCode V2 eklentisini yüklediğinizde:
- Superpowers becerilerini (`skills`) `ctx.skill.transform` ile kaydeder.
- Üst düzey oturumlara `session: context`, `session: compaction` ve `session: generate` kancaları (3 hook) üzerinden önyükleme bağlamı ekler (alt ajan/child oturumları atlar).

## Kurulum (OpenCode / OpenChamber)

`~/.config/opencode/opencode.json` içine yerel `superpowers.js` yolunuzu `options.pluginPath` olarak verin:

```jsonc
{
  "plugins": [
    {
      "package": "<HOOKS_REPO>/plugins/superpowers-loader",
      "options": {
        "pluginPath": "~/.codex/plugins/cache/.../superpowers/<surum>/.opencode/plugins/superpowers.js"
      }
    }
  ]
}
```

Alternatif olarak `SUPERPOWERS_PLUGIN_PATH` ortam değişkenini tanımlayıp `options` olmadan da kullanabilirsiniz.
