# Üçüncü Parti Araçlar, OpenChamber Uzantıları ve Dahili Eklentiler

Bu depoda yalnızca açık kaynaklı olarak paylaşılabilen özel kancalar ve OpenCode V2 köprüleri yer alır. Aşağıdaki üçüncü parti araçların ve OpenChamber uzantılarının kaynak kodları lisans/sahiplik sınırlarına saygı gereği kopyalanmamıştır; her biri kendi resmi deposundan kurulur.

---

## 1. Üçüncü parti kanca motorları (16 hook ekosisteminin parçaları)

### `codebase-memory-mcp` (Codex'te 3 hook · OpenCode'da `cbm-augment.ts`)
- **Resmi depo:** [DeusData/codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) (MIT)
- **Ne için kullanılır?** Kod tabanını, belgeleri ve altyapı dosyalarını yerel bir SQLite bilgi grafiğine indeksler; 17 MCP aracı (`search_graph`, `trace_path`, `get_code_snippet`, `get_architecture`, `detect_changes`, `check_index_coverage` vb.) ile ajanın gereksiz tam dosya okuması yapmadan yapısal kod analizi yapmasını sağlar. Tamamen yerel çalışır, API anahtarı gerektirmez.
- **Kanca katmanı ne yapar?** `SessionStart`, `SubagentStart`, `PreToolUse` (`Bash`) ve OpenCode'da `tool: execute.after` (`Read`/`Grep`/`Glob`) üzerinden proje indeks durumunu, doğrulama katmanını ve indeks kapsamı uyarılarını ajanın bağlamına enjekte eder.
- **Yapılandırma özeti:**
  1. İkiliyi kurun (`install.sh` / `install.ps1`) ve sıcak daemon'ı açın: `codebase-memory-mcp daemon start`.
  2. MCP sunucusunu `opencode.json` (`mcp.servers.codebase-memory-mcp`) veya `~/.codex/config.toml` (`[mcp_servers.codebase-memory-mcp]`) içine ekleyin.
  3. Kanca entegrasyonu ve ayrıntılı kurulum adımları için [plugins/cbm-augment/README.md](../plugins/cbm-augment/README.md) dosyasına bakın.

### Hindsight (`@vectorize-io/hindsight-coding-agents`) (Codex'te 3 hook · OpenCode'da `hindsight-wrapper`)
- **Resmi depo:** [vectorize-io/hindsight](https://github.com/vectorize-io/hindsight)
- **Ne için kullanılır?** Kaynak koda yazılmayan geçmiş proje kararlarını, iş kurallarını ve önceki oturumlardan öğrenilen mimari bilgileri proje bazlı uzun süreli bellek bankasında toplar; sürekli güncellenen bellek sayfaları (`pages`), otomatik recall ve `hindsight_reflect` / `hindsight_search_pages` araçları sunar.
- **Sarmalayıcı (`hindsight-wrapper`) ne yapar?** Upstream eklentiyi yalnızca izin verdiğiniz proje klasörlerine (`approvedDirs` + bağlı Git worktree'leri) ve belirlenen `since` zamanından sonra açılan yeni üst düzey oturumlara sınırlar; yerel Hindsight API kapalıysa oturum başında otomatik başlatır.
- **Yapılandırma özeti:**
  1. `npx @vectorize-io/hindsight-coding-agents install opencode2` / `codex` ile upstream paketi ve sunucu kipini (`cloud` / `self-hosted` / `daemon`) kurun.
  2. Yerel sunucu kullanıyorsanız `~/.config/hindsight/env` (`chmod 600`) ve `start-hindsight.sh` dosyasını hazırlayın.
  3. `approvedDirs`, `since` ve kanca/plugin bağlantısı için ayrıntılı adımlara [plugins/hindsight-wrapper/README.md](../plugins/hindsight-wrapper/README.md) dosyasından ulaşın.

### Superpowers (OpenCode'da 3 oturum hook'u)
- **Ne için kullanılır?** Beceri (`skill`) odaklı iş akışı önyüklemesini üst düzey oturumların `context`, `compaction` ve `generate` aşamalarına enjekte eder (alt ajan oturumlarını atlar).
- **Yapılandırma:** Yerel Superpowers eklentisini OpenCode V2 / OpenChamber'a bağlamak için [plugins/superpowers-loader/README.md](../plugins/superpowers-loader/README.md) yükleyicisini kullanın.

---

## 2. OpenChamber uzantıları (`Settings → Extensions`)

OpenChamber uzantıları kendi panelini, yerel servisini ve gerektiğinde gömülü OpenCode V2 plugin'ini birlikte taşır. OpenChamber arayüzünde **Settings → Extensions → Add by URL** üzerinden kurulurlar:

| Uzantı | Resmi Depo | Eklediği Hook / Olay | Ne işe yarar? |
|---|---|---|---|
| **Guard Extension** | [fsodano/openchamber-guard-extension](https://github.com/fsodano/openchamber-guard-extension) | `permission: evaluate`, `tool: execute.before`, `event.subscribe` | Doğal dille tanımlanan kurallarla (ör. git commit veya `.env` düzenleme engeli) oturum/istek bazlı koruma uygular. *(Not: Depo `UNLICENSED` olduğundan kaynak kodu kopyalanmamıştır.)* |
| **MCP Console** | [erropix/openchamber-mcp-console](https://github.com/erropix/openchamber-mcp-console) | `tool: execute.before`, `tool: execute.after` | Çalışan MCP sunucularını, araç şemalarını ve ajanın yaptığı MCP çağrılarını sağ panelde izlemenizi ve test etmenizi sağlar. |
| **Worktree Decisions** | [btriapitsyn/openchamber-extension-worktree-decisions](https://github.com/btriapitsyn/openchamber-extension-worktree-decisions) | OpenChamber `sessionEvents` (`session-created`, `turn-started`) | Her Git worktree için kısa mimari karar günlüğü (ADR) tutar ve ajanlara aktarır. |

---

## 3. OpenChamber'ın dahili (managed) sistem eklentileri

OpenChamber, yönettiği yerel OpenCode V2 sunucusunu başlatırken kendi çalışma dizininde (`~/.config/openchamber/run/instances/.../opencode.managed.json`) aşağıdaki 5 dahili eklentiyi otomatik üretir. Bunlar OpenChamber'ın çekirdek parçalarıdır; kullanıcı tarafından ayrıca kurulmaz veya taşınmaz:

- `openchamber-agent-tool` — OpenChamber araçları, kullanıcı bekletme/sıkıştırma ve alt ajan yönlendirme kancaları
- `openchamber-session-title` — Oturum başlığı üretimi ve özel inceleme kancaları
- `openchamber-permission-hook` — İzin modu ve güvenlik ağı (`permission: evaluate`) değerlendirmesi
- `openchamber-agent-shell-env` — Proje kabuk ortam değişkenleri (`shell: create.before`)
- `openchamber-shell-description` — Kabuk açıklaması temizliği (`tool: execute.before`)
