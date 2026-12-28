# cbm-augment (`codebase-memory-mcp` entegrasyonu ve köprüsü)

> **OpenChamber yerleşik Hooks notu:** `codebase-memory-mcp hook-augment` komutu OpenChamber'da **Settings → OpenCode → Hooks** içine `SessionStart` ve `PreToolUse` (`shell`) olarak doğrudan eklenebilir ve onaylanabilir. Bu klasördeki `cbm-augment.ts` eklentisi özellikle `tool: execute.after` (`Read`/`Grep`/`Glob`) ipuçları ve bağımsız OpenCode CLI kurulumları için hâlâ gereklidir; iki yol birlikte kullanılabilir. Yerleşik Hooks'ta kanca çalışma sonuçları oturum zaman çizelgesinde (chat canvas) hook notice satırları olarak görünür: hata/blok/zaman aşımı/callback hataları kalın punto ve kırmızı bantta genişletilebilir ayrıntıyla, başarılı `UserPromptSubmit`, `SessionStart`, `Stop`, `PreCompact`, `Interrupt`, `SessionEnd`, `PermissionRequest` çalışmaları gri özet satırı olarak gösterilir; `PreToolUse`/`PostToolUse` başarıları yalnızca hata/blok durumunda görünür. Bu, **Settings → Hooks** sayfasının çalıştırma geçmişi/lastRun görünürlüğü değildir; ayrıntılar [kök README](../../README.md#hook-çalışma-görünürlüğü) bölümünde.

## `codebase-memory-mcp` nedir ve neden kullanıyoruz?

[codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp), kod tabanını, dokümantasyonu ve altyapı dosyalarını yerel bir **SQLite bilgi grafiğine** (çağrı grafiği, semboller, sınıflar, rotalar, import/kalıtım ilişkileri, servisler arası bağlantılar) dönüştüren açık kaynaklı (MIT), C ile yazılmış bir MCP sunucusudur.

Başlıca kullanım nedenleri:
- **Yapısal kod sorgulama (17 MCP aracı):** `search_graph`, `trace_path` (çağıran/çağrılan zinciri), `get_code_snippet`, `get_architecture`, `detect_changes` (diff'in etkilediği semboller ve testler), `check_index_coverage` ve `query_graph` (Cypher sorguları) ile büyük kod tabanlarında tüm dosyaları baştan sona okumadan nokta atışı gezinme sağlar.
- **Daha düşük token maliyeti:** Tekrarlı dosya okuma ve geniş metin taramalarını kompakt grafik sorgularıyla azaltır.
- **Tamamen yerel:** Harici sunucu veya API anahtarı gerektirmez; indeksler yerel olarak `~/.cache/codebase-memory-mcp/` altında tutulur.

---

## Hook'ları (`cbm-augment.ts` ve Codex 3 hook'u) ne için kullanıyoruz?

MCP sunucusu araçları zaten modele sunar; ancak ajanlar alışkanlıkla doğrudan `grep`, `glob`, `read` veya `bash` çağırabilir. Kanca katmanı (`codebase-memory-mcp hook-augment`) bu boşluğu kapatır:

- **Oturum / alt ajan başlangıcında (`SessionStart` / `SubagentStart`):** Geçerli klasörün indekslenmiş bir grafik projesiyle eşleşip eşleşmediğini, aktif doğrulama katmanını (Tier 1 Scout / Tier 2 Verify / Tier 3 Auditor) ve `check_index_coverage` kuralını bağlama ekler.
- **`grep` / `glob` sonrasında:** Metin araması yerine ilgili grafik araçlarına (`search_graph`, `trace_path`) yönlendiren kısa ipuçları ekler.
- **`read` sonrasında:** Okunan dosyanın grafik indeks kapsamı durumunu bildirir.
- **Codex'te `PreToolUse` (`Bash`):** Kod arama amaçlı kabuk komutları öncesinde grafik bağlamını hatırlatır.

---

## Adım Adım Kurulum ve Yapılandırma

### 1) `codebase-memory-mcp` ikilisini kurun

**Linux / macOS:**

```bash
curl -fsSL https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/main/install.sh | bash
```

**Windows (PowerShell):**

```powershell
Invoke-WebRequest -Uri https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/main/install.ps1 -OutFile install.ps1
Unblock-File .\install.ps1
.\install.ps1
```

Kurulum doğrulaması:

```bash
codebase-memory-mcp --version
```

> İkili genellikle `~/.local/bin/codebase-memory-mcp` konumuna kurulur. Farklı bir yola kurduysanız `CBM_BIN=/tam/yol/codebase-memory-mcp` ortam değişkenini tanımlayın.

### 2) Arka plan daemon'ını başlatın (önerilir)

`hook-augment` çağrılarının hızlı yanıt vermesi ve grafik bağlamı ekleyebilmesi için sıcak daemon çalıştırın:

```bash
codebase-memory-mcp daemon start
codebase-memory-mcp daemon status
```

*(İsteğe bağlı olarak görsel grafik arayüzü **CBM Lens** için `codebase-memory-mcp daemon start --open --port=9749` kullanabilirsiniz.)*

### 3) OpenCode V2 / OpenChamber yapılandırması

#### A) MCP sunucusunu ekleyin (`~/.config/opencode/opencode.json`)

```jsonc
{
  "mcp": {
    "servers": {
      "codebase-memory-mcp": {
        "type": "local",
        "command": ["codebase-memory-mcp"]
      }
    }
  }
}
```

*(OpenCode'un `PATH`'inde `~/.local/bin` yoksa `"command"` içine tam yolu yazın.)*

#### B) `cbm-augment.ts` kanca eklentisini kurun

```bash
mkdir -p ~/.config/opencode/plugins
cp plugins/cbm-augment/cbm-augment.ts ~/.config/opencode/plugins/cbm-augment.ts
```

- OpenChamber'da **Settings → Plugins** sayfasında otomatik olarak kart hâlinde görünür; buradan durumunu izleyip açıp kapatabilirsiniz.
- [workspace-guard](../workspace-guard/README.md) eklentisi de kuruluysa, oturum açılışında (`SessionStart` / `SubagentStart`) `opencode.json` içindeki `codebase-memory-mcp` komutunu okuyup başlangıç bağlamını otomatik çalıştırır.

> Alternatif olarak `codebase-memory-mcp`'nin kendi kurucusu (`codebase-memory-mcp install --clients=opencode --hooks`) bu ayarları otomatik yazabilir.

### 4) Codex yapılandırması (`~/.codex/config.toml` — MCP + 3 hook)

`~/.codex/config.toml` içine MCP sunucusunu ve 3 kancayı ekleyin (veya `codebase-memory-mcp install --clients=codex --hooks` çalıştırın):

```toml
[mcp_servers.codebase-memory-mcp]
command = "codebase-memory-mcp"
args = []

[[hooks.SessionStart]]
matcher = "startup|resume|clear|compact"
[[hooks.SessionStart.hooks]]
type = "command"
command = "'codebase-memory-mcp' hook-augment"
timeout = 5

[[hooks.SubagentStart]]
matcher = "*"
[[hooks.SubagentStart.hooks]]
type = "command"
command = "'codebase-memory-mcp' hook-augment"
timeout = 5

[[hooks.PreToolUse]]
matcher = "Bash"
[[hooks.PreToolUse.hooks]]
type = "command"
command = "'codebase-memory-mcp' hook-augment"
timeout = 5
```

Ardından Codex'te **Settings → Hooks** (veya `/hooks`) üzerinden 3 kancaya güven onayı verin.

### 5) İlk indeksleme ve doğrulama

Bir proje klasöründe oturum açtıktan sonra ajana **"Bu projeyi indeksle"** (`index_repository`) deyin veya CLI üzerinden kontrol edin:

```bash
codebase-memory-mcp cli list_projects
codebase-memory-mcp daemon status
```

Birleşmiş Git worktree'lerini `hooks/repo-guard` ile temizlediğinizde, eski worktree'nin grafik kaydı için otomatik `pending` hatırlatması oluşturulur (`list_projects` → `delete_project` → `repo-guard.js cleanup --ack <id>`).
