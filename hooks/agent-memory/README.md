# agent-memory (Codex + OpenCode yerel bellek kancaları)

Codex ve OpenCode / OpenChamber oturumlarının açık kullanıcı tercihlerini, proje kararlarını ve doğrulanmış teknik bilgisini yerel SQLite bellekte saklar. Bellek kaydını ilgili oturumda çalışan ana veya alt ajan seçer. Python standart kütüphanesi yeterlidir.

## Çalışma biçimi

- `SessionStart` ve `UserPromptSubmit` izinli projede mevcut bellek bağlamı ve bilinçli kayıt hatırlatması döndürür. `Stop`, `SessionEnd`, `PreCompact` ve `Interrupt` yaşam döngüsüyle uyumlu kalır. Oturum metni ve transkript otomatik olarak yakalanmaz veya kuyruğa alınmaz.
- Oturum ajanı gerekli gördüğü kalıcı bilgiyi kısa kaynak kanıtıyla `remember` komutuna verir. Komut SQLite kayıtlarını ve revizyonlarını işlem içinde günceller; dış model, API anahtarı veya bağımsız worker gerekmez.
- `projects.allow` ve `scopes.global` kayıt ve bağlam kapsamını sınırlar. Git'te `git-common-dir` üzerinden aynı deponun worktree'leri tek UUID'yi paylaşır. Ayrı klonlar ayrı projedir.
- Geçici talimatlar, tek seferlik izinler, sırlar, kişisel veri ve sohbet dökümü kalıcı kayıt konusu olamaz. `forget` ve `forget-topic` kayıtları ve kopyalarını temizler ve tombstone bırakır.
- `[vault]` açıkken mevcut Markdown kasasına etkin kayıtların yansıması sürer.

| Ayar | Davranış |
|---|---|
| `mode = "off"` | Bellek kancaları ve yeni `remember` kayıtları kapalı. |
| `mode = "observe"` | `learn = true` ise bilinçli kayıt hatırlatması ve kayıt izni açık. |
| `mode = "active"` | `use = true` ise mevcut kayıtlar bağlama eklenir. |
| `learn = true` | Oturum ajanının bilinçli kayıt yapmasına izin verir. |
| `learn = false` | Yeni bilinçli kayıt kapalı. |
| `use = false` | Mevcut bellek kayıtlarının otomatik bağlama eklenmesi kapalı. |

## Kurulum

```bash
# Kuru çalışma
python3 hooks/agent-memory/bin/agent_memory.py install --mode active --project /yol/projeniz --dry-run

# Kurulum (varsa yönetilen hook bloğu yedeklenir)
python3 hooks/agent-memory/bin/agent_memory.py install --mode active --project /yol/projeniz
```

Windows'ta aynı komutu `python` ve Windows dosya yollarıyla kullanın. Codex'te Settings → Hooks veya `/hooks` ile yeni tanımların güven durumunu inceleyin. OpenChamber'da yerleşik Hook + model bağlamı adaptörünü kullanabilirsiniz. Bağımsız OpenCode V2 için [learning-bridge](../../plugins/learning-bridge/README.md) isteğe bağlı bir portatif alternatiftir.

Kurulumdan sonra `doctor` ve `status` komutları yerel durumu gösterir. Eski `[model]` ayarları okunabilen uyumluluk verisidir; yeni öğrenme yolunun model çağrısı yoktur. Var olan kurulumun arka plan servisini kapatma adımları [OPERATIONS.md](OPERATIONS.md) dosyasında.

## Oturum ajanıyla bilinçli kayıt

Kancanın bildirdiği oturum kimliğiyle, çalışma klasörü geçerli izinli proje iken kısa bir JSON seçimi stdin üzerinden verilir. Codex `CODEX_THREAD_ID` tanımlıysa `--session-id` verilmesi gerekmeyebilir. Ana ajan, aynı proje için yetki verdiği alt ajana kayıt bağlamını ve etkin üst oturum kimliğini aktarabilir. Alt ajan kendi `CODEX_THREAD_ID` değeri olsa bile verilen üst oturum kimliğini açık `--session-id` ile kullanır. Örnek devir talimatı: “Bu projedeki doğrulanmış test bulgusunu `SESSION_ID` oturumu için `source: repo` ve kanıt dosya yolu ile kaydet.” Bu kimlik yalnız kayıt kapsamını bağlar, kullanıcı onayı sağlamaz. Kanıtı seçen ana veya alt ajan kaynak türünü belirtir; kayıt, kullanıcı olayı yerine ajan seçimi olarak görünür. İzinli ikinci projeden aynı oturum kimliği ile yazma reddedilir.

```bash
python3 hooks/agent-memory/bin/agent_memory.py remember --session-id SESSION_ID --json <<'JSON'
{
  "key": "testing.focused-suite",
  "title": "Odaklı test komutu",
  "statement": "İlgili doğrulama için focused test suite kullanılır.",
  "kind": "procedure",
  "source": "repo",
  "evidence": "README.md içindeki test komutu doğrulandı."
}
JSON
```

- `key` aynı konu için ayırt edici, kararlı küçük ASCII anahtar olmalı. `kind`: `preference`, `decision`, `fact`, `procedure` veya `pitfall`.
- `source` seçimin dayandığı kanıt türüdür (`user`, `repo`, `tool`, `web`). `evidence` yalnız gerekli kısa kaynak kanıtını içerir. SQLite kaynağı seçimi sunan ajan olarak işaretler. Oturum kimliği kullanıcı onayına denk değildir. Tercih veya karar kaydında kaynağın açık kullanıcı beyanı olması gerekir.
- Varsayılan kapsam `project`. `scope: "global"` açık global kullanıcı talimatını içeren kısa kanıt ve `scopes.global = true` gerektirir.
- Aynı kayıt tekrar gönderildiğinde içerik çoğalmaz. Farklı içerik aynı etkin anahtarı değiştirecekse mevcut `id` değerini kontrol edip `replaces` alanında verin. Kayıt arada değişmişse komut reddeder.
- Belirsiz veya geçici bilgileri kaydetmeyin. Verilen oturum geçerli proje kaydına bağlı ve etkin olmalıdır; proje veya global bellek duraklatılmışsa kayıt reddedilir.

## CLI

| Komut | İşlev |
|---|---|
| `doctor`, `status` | Kurulum, SQLite bütünlüğü, güven ve bellek durumu |
| `projects list/add/remove/enable/disable` | Proje allowlist yönetimi |
| `remember --session-id <id>` | stdin JSON ile kasıtlı, yerel kayıt |
| `list`, `show <id>`, `search <sorgu>` | Bellek kayıtlarını ve kanıtlarını inceler |
| `candidates`, `conflicts`, `confirm <id>` | Eski aday ve çelişen kayıtları yönetir |
| `edit <id>` | Mevcut kaydı yeni sürüm olarak düzenler |
| `forget <id>`, `forget-topic <key>`, `relearn <key> --yes` | Unutma ve yalnız açık kullanıcı izniyle yeniden kayıt |
| `pause`, `resume` | Global veya proje düzeyinde kayıtları duraklatır |
| `preview`, `dry-run` | Bellek bağlamı veya korunmuş eski kuyruk işinin durumu |
| `promote <id>` | `AGENTS.md` için taslak diff |
| `export`, `import` | JSON yedekleme / aktarma |
| `tidy [--apply]` | Eski aday, iş ve yetim kanıt temizliği |
| `worker status/stop`, `service status/remove` | Eski kurulumun durumunu inceleme veya kaldırma |
| `uninstall [--service] [--purge-data --yes]` | Hook bloğunu ve isteğe bağlı veriyi kaldırır |

## Test

```bash
python3 -B -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py'
```
