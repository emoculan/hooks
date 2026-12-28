# repo-guard

Codex (`PreToolUse` + `SessionStart`), OpenChamber yerleşik Hooks (`Settings → OpenCode → Hooks`) ve portatif `workspace-guard` eklentisi için sıfır bağımlılıklı, tüm projelere uygulanabilen genel güvenlik koruma kancası.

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

## Görev kapsamı ve teslim güvenliği

Kurulumda `repo-guard.js`, `repo-guard-scope.js`, `repo-guard-session.js`, `repo-guard-cleanup.js` ve [çalışma akışını](repo-guard-workflow.md) birlikte güncelleyin. Git kuralını ayrı koruyun. Proje işaretleri varsa Android gate, emülatör, paket, çıkarılmış dosya ve Supabase sözleşme denetimleri de uygulanır. Tek başına soru kaydı kullanıcı izni sağlamaz.

Oturum kimliğiyle eşleşen kapsam yerel Codex dizininde tutulur. Kalıcı hedef verilene kadar kayıt açık checkout ile sınırlıdır. Yeni görevde eski izinler taşınmaz. Kabuk çözümleyicisi görünür yazmaları inceler. Gizli alt süreçleri güvenli kabul etmeyin. Eksik veya çelişkili kapsamda kullanıcı isteğini doğrulayın.

`echo metin>dosya` ve `echo metin >> dosya` gibi yönlendirmelerde kanca her çıktı yolunu kabuğun çalışma dizinine göre denetler. Tırnak içindeki veya kaçışlı `>` işaretleri metindir. `2>&1` gibi dosya tanımlayıcı yönlendirmeleri dosya açmaz.

`scope bind --path` ile dosya sınırı koyduğunuzda `git commit` için çalışma ağacının varsayılan indeksini kullanın. Komutta veya kancanın ortamında `GIT_INDEX_FILE` tanımlıysa kanca bu commit’i engeller. Yol sınırı yoksa mevcut dal ve çalışma ağacı kontrolleri geçerlidir.

Önizleme kayıt yazmaz. Başarısız veya atlanan hedef sıfır dışı kod döndürür. Ana dal, eksik checkout, korunması gereken ignored dosyalar ve değişen kanıt temizliği durdurur. Otomatik temizlik yalnız birleşme geçmişi doğrulanabildiğinde yapılır. Squash durumunda bu doğrulama sağlanamayabilir.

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

### Betiklerden gelen commit’ler için Git kurulumu

`PreToolUse` dış komutu inceler. `env`, `GIT_INDEX_FILE=…`, `command`, `sh -c` ve `bash -lc` gibi çağrılarda görünür Git yazmalarını denetler. Bir Python veya Node betiği ise çalışma anında farklı bir depoyu seçebilir. Bu yüzden **Git kancasını da kurun**. Bu katman, Git'in gerçek çalışma ağacında devreye girer.

Yapılandırma tabanlı kancaları ve `git hook list` komutunu destekleyen Git gerekir. Önce kuracağınız [kuralı](repo-guard.gitconfig) inceleyin. Aşağıdaki komutları deponun kökünden çalıştırın. `includeIf` koşulu kuralı yalnız `main` dalında yükler. Dosyayı koşulsuz `include.path` ile eklemeyin.

```sh
git hook list pre-commit
policy="$HOME/.codex/hooks/repo-guard.gitconfig"
install -d -m 700 "$HOME/.codex/hooks"
install -m 600 hooks/repo-guard/repo-guard.gitconfig "$policy"
git config --global --fixed-value --replace-all includeIf.onbranch:main.path "$policy" "$policy"
```

- `CODEX_THREAD_ID`, `CODEX_SESSION_ID` veya `OPENCODE` doluysa `pre-commit` işlemi durdurur. `prepare-commit-msg` ikinci kontrolü yapar ve `--no-verify` ile de çalışır. [Git kancaları](https://git-scm.com/docs/githooks) ve [kanca yapılandırması](https://git-scm.com/docs/git-hook) bu iki aşamayı açıklar.
- Kural `core.hooksPath` değerini ve proje kancalarını değiştirmez. Ajan işaretlerini taşımayan terminal oturumları, görev dalındaki commit’ler ve uzaktaki birleşimin `--ff-only` ile alınması devam eder.
- `main` açık bir çalışma ağacında `git hook list --show-scope pre-commit` ve `git hook list --show-scope prepare-commit-msg` çıktılarında `repo-guard-main` görünmelidir. Aynı kurulumu tekrarlamak ikinci bir kayıt oluşturmaz.
- Kural, kullanıcının Git yapılandırmasını ve oturum işaretlerini devralan Git süreçlerinde geçerlidir. Özel bir Git yapılandırması kullanan, ortamı temizleyen veya Git kancalarını çalıştırmayan araçlar bu denetimin dışında kalabilir. Uzak depoda PR zorunluluğu ayrıca dal korumasıyla uygulanır.
- Kaldırmak için `git config --global --fixed-value --unset-all includeIf.onbranch:main.path "$HOME/.codex/hooks/repo-guard.gitconfig"` çalıştırın. Bu işlem yalnızca eklenen dosyanın kaydını kaldırır.

### OpenCode / OpenChamber

OpenChamber'da iki yol vardır:

- **Yerleşik Hooks:** **Settings → OpenCode → Hooks** içine `PreToolUse` (`shell`, `read`, `edit`, `write`, `patch`, `mcp__fs__.*` araç adlarını eşleyen bir regex) ve `SessionStart` kancası olarak `repo-guard.js` komutunu ekleyip onaylayın. OpenCode araç adları (`shell`, `read`, `edit`, `write`, `patch`) ve olay alanları Codex adlarından farklı olduğundan ince bir adaptör komutu gerekir. Yerleşik Hooks'ta kanca çalışma sonuçları oturum zaman çizelgesinde (chat canvas) hook notice satırları olarak görünür: hata/blok/zaman aşımı/callback hataları kalın punto ve kırmızı bantta genişletilebilir ayrıntıyla, başarılı `UserPromptSubmit`, `SessionStart`, `Stop`, `PreCompact`, `Interrupt`, `SessionEnd`, `PermissionRequest` çalışmaları gri özet satırı olarak gösterilir; `PreToolUse`/`PostToolUse` başarıları yalnızca hata/blok durumunda görünür. Bu, **Settings → Hooks** sayfasının çalıştırma geçmişi/lastRun görünürlüğü değildir; ayrıntılar [kök README](../../README.md#hook-çalışma-görünürlüğü) bölümünde.
- **Portatif eklenti:** Bağımsız OpenCode CLI veya mevcut kurulumlar için `plugins/workspace-guard` eklentisini kurun; `workspace-guard` her `tool: execute.before` ve `session: context` olayında bu scripti otomatik çağırır. Ayrıntı için [workspace-guard README](../../plugins/workspace-guard/README.md) dosyasına bakın.

## Worktree temizleme komutları

```bash
# 1) Kuru çalışma (hiçbir şey silmez)
node hooks/repo-guard/repo-guard.js cleanup --branch feat/ornek --evidence evidence/result.md --json

# 2) Birleşmiş worktree'yi uygula ve temizle
node hooks/repo-guard/repo-guard.js cleanup --branch feat/ornek --evidence evidence/result.md --expect-head "<önizleme-head>" --apply --json

# 3) Tüm birleşmiş worktree'leri tara
node hooks/repo-guard/repo-guard.js cleanup --scan

# 4) codebase-memory kaydı silindikten sonra bekleyen kaydı kapat
node hooks/repo-guard/repo-guard.js cleanup --ack <id>
```

## Doğrulama testi

Node.js, Python 3 ve yapılandırma tabanlı kancaları destekleyen Git gerekir. Testler geçici depolar, ayrı çalışma ağaçları ve geçici bir Git yapılandırması kullanır.

```bash
node --test hooks/repo-guard/*.test.mjs
```
