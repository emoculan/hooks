# Üçüncü Parti Araçlar, OpenChamber Uzantıları ve Dahili Eklentiler

Bu depoda yalnızca açık kaynaklı olarak paylaşılabilen özel kancalar ve OpenCode V2 köprüleri yer alır. Aşağıdaki üçüncü parti araçların ve OpenChamber uzantılarının kaynak kodları lisans/sahiplik sınırlarına saygı gereği kopyalanmamıştır; her biri kendi resmi deposundan kurulur.

> OpenChamber artık **Settings → OpenCode → Hooks** sayfası ve yerleşik bir Hooks motoru içerir (`feat/hook-management`): Codex benzeri stdin/çıkış sözleşmeli, parmak izi onaylı, sunucu taraflı çalıştırıcılı ve `openchamber-hooks` eklentisiyle köprülenen 11 olaylı (v1) bir sistem. Aşağıdaki kanca motorlarının komutları OpenChamber'da doğrudan **Settings → Hooks** üzerinden de tanımlanabilir (alan adı/araç adı farkları için ince adaptör gerekebilir); `plugins/` altındaki sarmalayıcılar bağımsız OpenCode CLI ve eklenti gerektiren yetenekler için portatif/alternatif yol olarak kalır. Hook çalışma görünürlüğü (oturum zaman çizelgesi hook notice satırları) için bkz. [README](../README.md#hook-çalışma-görünürlüğü).

---

## 1. Üçüncü parti kanca motorları (15 hook ekosisteminin parçaları)

### `codebase-memory-mcp` (Codex'te 3 hook · OpenChamber'da Settings → Hooks veya `cbm-augment.ts`)
- **Resmi depo:** [DeusData/codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) (MIT)
- **Ne için kullanılır?** Kod tabanını, belgeleri ve altyapı dosyalarını yerel bir SQLite bilgi grafiğine indeksler; 17 MCP aracı (`search_graph`, `trace_path`, `get_code_snippet`, `get_architecture`, `detect_changes`, `check_index_coverage` vb.) ile ajanın gereksiz tam dosya okuması yapmadan yapısal kod analizi yapmasını sağlar. Tamamen yerel çalışır, API anahtarı gerektirmez.
- **Kanca katmanı ne yapar?** `SessionStart`, `SubagentStart`, `PreToolUse` (`Bash`) ve OpenCode'da `tool: execute.after` (`Read`/`Grep`/`Glob`) üzerinden proje indeks durumunu, doğrulama katmanını ve indeks kapsamı uyarılarını ajanın bağlamına enjekte eder. OpenChamber'ın yerleşik Hooks v1 kataloğunda `SubagentStart` yoktur; alt oturumlar `SessionStart` ile gelir.
- **Yapılandırma özeti:**
  1. İkiliyi kurun (`install.sh` / `install.ps1`) ve sıcak daemon'ı açın: `codebase-memory-mcp daemon start`.
  2. MCP sunucusunu `opencode.json` (`mcp.servers.codebase-memory-mcp`) veya `~/.codex/config.toml` (`[mcp_servers.codebase-memory-mcp]`) içine ekleyin.
  3. OpenChamber'da `hook-augment` komutunu **Settings → Hooks** içine `SessionStart` ve `PreToolUse` (`shell`) olarak ekleyip onaylayın; araç sonrası bağlam ipuçları için `cbm-augment.ts` eklentisini kullanın. Ayrıntılı adımlar: [plugins/cbm-augment/README.md](../plugins/cbm-augment/README.md).

### Hindsight (Codex'te 2 hook · OpenChamber'da Settings → Hooks veya `hindsight-wrapper`)
- **Resmi depo:** [vectorize-io/hindsight](https://github.com/vectorize-io/hindsight)
- **Ne için kullanılır?** Kaynak koda yazılmayan, oturumdaki ana veya alt ajanın açıkça seçtiği doğrulanmış proje kararlarını ve bulguları yerel bellek bankalarında saklar. MCP/CLI ile retain ve recall yapılır.
- **Sarmalayıcı ne yapar?** İzinli proje köklerinde bağlam hatırlatması verir. Yalnız doğrulanmış no-LLM yerel hizmet üzerinden açık ajan erişimi gerçekleştirir, bağlı Git worktree'lerini aynı banka kimliğine bağlar.
- **Kurulum:** Var olan yerel Hindsight Python ortamı, `memory_api_session.py`, `start-hindsight.example.sh` ve yeni MCP/CLI araçlarını bağlayın. Eski bankalara salt okunur recall erişimi için proje sahipliği eşlemesini açıkça doğrulayın. [Ayrıntılı rehber](../plugins/hindsight-wrapper/README.md).

### Superpowers (OpenCode'da 3 oturum hook'u)
- **Ne için kullanılır?** Beceri (`skill`) odaklı iş akışı önyüklemesini üst düzey oturumların `context`, `compaction` ve `generate` aşamalarına enjekte eder (alt ajan oturumlarını atlar).
- **Yapılandırma:** Yerel Superpowers eklentisini OpenCode V2 / OpenChamber'a bağlamak için [plugins/superpowers-loader/README.md](../plugins/superpowers-loader/README.md) yükleyicisini kullanın. Bu bir eklenti/skill yükleyicisidir; yerleşik Hooks v1 ile birebir karşılığı yoktur, **Settings → Plugins** yolunda kalır.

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

OpenChamber, yönettiği yerel OpenCode V2 sunucusunu başlatırken kendi çalışma dizininde (`~/.config/openchamber/run/instances/.../opencode.managed.json`) aşağıdaki 6 temel dahili eklentiyi otomatik üretir (limit failover yapılandırılmışsa koşullu olarak `openchamber-limit-failover` da eklenir). Bunlar OpenChamber'ın çekirdek parçalarıdır; kullanıcı tarafından ayrıca kurulmaz veya taşınmaz:

- `openchamber-agent-tool` — OpenChamber araçları, kullanıcı bekletme/sıkıştırma ve alt ajan yönlendirme kancaları
- `openchamber-permission-hook` — İzin modu ve güvenlik ağı (`permission: evaluate`) değerlendirmesi
- `openchamber-hooks` — Yerleşik Hooks motorunun OpenCode köprüsü; onaylı kanca tanımlarını sunucudan okuyup olayları `/api/openchamber/hooks/event` rotasına iletir (yönetilen kopya `<instance>/hooks/openchamber-hooks`, aynı kurulum harici eklenti köprüsünde de gömülüdür)
- `openchamber-session-title` — Oturum başlığı üretimi ve özel inceleme kancaları
- `openchamber-agent-shell-env` — Proje kabuk ortam değişkenleri (`shell: create.before`)
- `openchamber-shell-description` — Kabuk açıklaması temizliği (`tool: execute.before`)
- `openchamber-limit-failover` *(koşullu)* — Limit failover yapılandırıldığında üretilen model/sağlayıcı yönlendirme eklentisi

Kullanıcı kanca tanımları global olarak kullanıcı veri dizinindeki `hooks.json`, proje kapsamında `.openchamber/project.json` (`hooks` anahtarı) ve onaylar `hook-approvals.json` dosyasında tutulur; bunlar dahili eklentiler değildir ve kullanıcı tarafından **Settings → OpenCode → Hooks** üzerinden yönetilir. Kanca çalışma sonuçları oturum zaman çizelgesinde (chat canvas) hook notice satırları olarak görünür: hata/blok/zaman aşımı/callback hataları kalın punto ve kırmızı bantta genişletilebilir ayrıntıyla, başarılı `UserPromptSubmit`, `SessionStart`, `Stop`, `PreCompact`, `Interrupt`, `SessionEnd`, `PermissionRequest` çalışmaları gri özet satırı olarak gösterilir; `PreToolUse`/`PostToolUse` başarıları yalnızca hata/blok durumunda görünür, `ModelRequest`/`ModelResolve` dâhil diğer olayların başarıları gösterilmez. Bu, **Settings → OpenCode → Hooks** sayfasının çalıştırma geçmişi/lastRun görünürlüğü değildir; Settings sayfasında çalıştırma geçmişi ve son çalıştırma bilgisi henüz gösterilmez.
