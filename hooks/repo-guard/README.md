# repo-guard

Codex (`PreToolUse` + `SessionStart`) ve OpenCode / OpenChamber (`workspace-guard` eklentisi üzerinden) için sıfır bağımlılıklı, tüm projelere uygulanabilen genel güvenlik koruma kancası.

## Ne işe yarar?

1. **Gizli dosya koruması (`PreToolUse` / `execute.before`):**
   - `.env`, `.env.*`, `*.env`, `*.pem`, `*.jks`, `*.keystore`, `credentials`, `credentials*.json`, `*service-account*.json`, `*client-secret*.json` ve `.aws/credentials` dosyalarının hem dosya araçlarıyla (`Read`/`Write`/`Edit`/`apply_patch`/MCP dosya araçları) hem de kabuk komutlarıyla (`cat`, `grep`, `rg`, `cp`, `git diff`, `base64` vb.) okunmasını veya yazılmasını engeller.
   - Ek proje-özel gizli dosya adları `REPO_GUARD_EXTRA_SECRETS="dosya1.env,gizli.json"` ortam değişkeniyle eklenebilir.
2. **Yıkıcı komut ve `main` dalı koruması:**
   - `git reset --hard`, `git clean -fd`, `git checkout --`, `git branch -D`, `rm -rf`, `Remove-Item -Recurse` komutlarını engeller.
   - `git commit` ve `git push` işlemlerinde çalışma dizinindeki gerçek dalı `git symbolic-ref` ile doğrular; `main` dalına doğrudan commit veya push yapılmasını engeller.
3. **UTF-8 / Mojibake koruması:**
   - `.sql`, `.ts`, `.js`, `.toml` dosyalarına yazılan içerikte Windows-1252 / Latin-1 kaynaklı bozuk UTF-8 dizileri (ör. `Ã§`, `Ä±`, `ÅŸ`) varsa yazmayı durdurur.
4. **Birleşmiş worktree temizliği (`cleanup`) ve oturum hatırlatması (`session`):**
   - `node repo-guard.js cleanup --branch <dal> [--apply]` birleştiği (`main` veya `origin/main` altında) doğrulanan worktree'yi, derleme çıktılarının klasörlerini ve ilgili süreçleri temizler; `codebase-memory-mcp` indeksi için bekleyen temizlik kaydı bırakır.
   - `node repo-guard.js session` oturum açılışında bekleyen `codebase-memory-mcp` temizlik kayıtlarını bağlama ekler.

## Kurulum

### Codex (`~/.codex/config.toml`)

```toml
[[hooks.PreToolUse]]
matcher = "Bash|apply_patch|Read|Edit|Write|MultiEdit|NotebookEdit|mcp__fs__.*|mcp__filesystem__.*"
[[hooks.PreToolUse.hooks]]
type = "command"
command = "node '<HOOKS_REPO>/hooks/repo-guard/repo-guard.js'"
timeout = 10
statusMessage = "Global repo-guard kontrol ediliyor"

[[hooks.SessionStart]]
matcher = "startup|resume|clear|compact|fork"
[[hooks.SessionStart.hooks]]
type = "command"
command = "node '<HOOKS_REPO>/hooks/repo-guard/repo-guard.js' session"
timeout = 5
additionalContextLimit = 2500
```

Ardından Codex'te **Settings → Hooks** (veya CLI'da `/hooks`) üzerinden güven onayı verin.

### OpenCode / OpenChamber

Doğrudan `plugins/workspace-guard` eklentisini kurun; `workspace-guard` her `tool: execute.before` ve `session: context` olayında bu scripti otomatik çağırır. Ayrıntı için [workspace-guard README](../../plugins/workspace-guard/README.md) dosyasına bakın.

## Worktree temizleme komutları

```bash
# 1) Kuru çalışma (hiçbir şey silmez)
node hooks/repo-guard/repo-guard.js cleanup --branch feat/ornek --json

# 2) Birleşmiş worktree'yi uygula ve temizle
node hooks/repo-guard/repo-guard.js cleanup --branch feat/ornek --apply

# 3) Tüm birleşmiş worktree'leri tara
node hooks/repo-guard/repo-guard.js cleanup --scan

# 4) codebase-memory kaydı silindikten sonra bekleyen kaydı kapat
node hooks/repo-guard/repo-guard.js cleanup --ack <id>
```

## Doğrulama testi

```bash
node --test hooks/repo-guard/repo-guard.test.mjs
```
