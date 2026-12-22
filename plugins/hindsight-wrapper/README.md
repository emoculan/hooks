# hindsight-wrapper (Codex + OpenCode V2 sarmalayıcısı)

## Hindsight nedir ve neden kullanıyoruz?

[Hindsight](https://github.com/vectorize-io/hindsight) (`@vectorize-io/hindsight-coding-agents`), kodlama ajanları için proje bazlı **uzun süreli bellek** sistemidir. Sadece kaynak koda bakarak anlaşılamayan geçmiş mimari kararları, iş kurallarını, git geçmişindeki gerekçeleri ve önceki oturumlarda verilen tercihleri proje bazlı bellek bankasında toplar; bunları sürekli güncellenen **sayfalar (`pages`)** ve otomatik bağlam enjeksiyonuyla yeni oturumların önüne getirir.

Başlıca kazançları:
- **Daha az düzeltme turu:** Ajan önceki oturumlarda kararlaştırılan kuralları unutmadığı için aynı açıklamaları tekrar etmenize gerek kalmaz.
- **Küratörlü proje sayfaları:** Ajan oturum içinde `hindsight_list_pages`, `hindsight_read_page`, `hindsight_search_pages`, `hindsight_reflect`, `hindsight_capture_initiative` ve `hindsight_ingest_document` araçlarını kullanabilir.
- **Otomatik arka plan sindirimi:** Git geçmişi ve tamamlanan oturumlar arka planda proje bankasına işlenir.

> **`agent-memory` ile farkı:** `hooks/agent-memory` tamamen yerel SQLite üzerinde kısa, kullanıcı onaylı tercih/karar kurallarını tutar; **Hindsight** ise git geçmişi, mimari sayfalar, devam eden inisiyatifler ve semantik/derin bellek sentezi (`reflect`) sunar. İkisi birbirini tamamlayabilir veya tek başına kullanılabilir.

---

## Neden doğrudan upstream eklenti yerine `hindsight-wrapper` kullanıyoruz?

Upstream `@vectorize-io/hindsight-coding-agents` paketi kurulduğu makinedeki tüm klasörlerde ve mevcut oturumlarda devreye girebilir. Bu sarmalayıcı araya 3 koruma ve kolaylık katmanı ekler:

1. **İzinli klasör filtresi (`session-start.mjs`):** Yalnızca izin verdiğiniz proje kökleri (ör. `~/projects`) ve bu depolara bağlı Git worktree'leri içinde etkinleşir. Ev dizini, geçici klasörler veya ilgisiz dizinlerde sessizce atlar.
2. **Yeni oturum sınırı (`new-sessions.mjs`):** Yalnızca belirlediğiniz `since` (Unix ms) zaman damgasından sonra açılan, **fork edilmemiş** ve **üst düzey** oturumları işler. Eski sohbet kayıtlarının, alt ajan (subagent) oturumlarının veya fork edilmiş turların belleğe karışmasını önler.
3. **Otomatik servis başlatma (`session-start.mjs`):** Oturum başladığında yerel Hindsight API sunucusu (`127.0.0.1:8888/health`) kapalıysa `start-hindsight.sh` betiğini tekil kilit (`flock`) ile arka planda başlatır ve sağlığı gelene kadar kısa süre bekler.

---

## Adım Adım Kurulum ve Yapılandırma

### 1) Upstream Hindsight paketini ve sunucusunu kurun

Önce resmi [vectorize-io/hindsight](https://github.com/vectorize-io/hindsight) paketini kurup bellek sunucusu kipinizi (`cloud`, `self-hosted` veya yerel `daemon`) seçin:

```bash
# Kullanacağınız istemciler için resmi kurulum (örnek: opencode2 ve codex)
npx @vectorize-io/hindsight-coding-agents install opencode2
npx @vectorize-io/hindsight-coding-agents install codex
```

> Resmi kurulum tamamlandıktan sonra istemci yapılandırmasındaki doğrudan Hindsight eklenti/hook yolunu aşağıdaki gibi **bu sarmalayıcıya** yönlendirin ki izinli klasör ve yeni-oturum filtresi devreye girsin.

### 2) Zaman damgası ve yerel servis başlatıcısını hazırlayın

```bash
# Yalnızca şu andan sonra açılacak oturumlar belleğe alınsın:
node -e "console.log(Date.now())" > plugins/hindsight-wrapper/new-sessions-since.txt
```

Yerel bir Hindsight API sunucusu çalıştırıyorsanız otomatik başlatıcıyı ve gizli anahtar dosyasını hazırlayın:

```bash
cp plugins/hindsight-wrapper/start-hindsight.example.sh plugins/hindsight-wrapper/start-hindsight.sh
chmod +x plugins/hindsight-wrapper/start-hindsight.sh

mkdir -p ~/.config/hindsight
cat > ~/.config/hindsight/env <<'EOF'
HINDSIGHT_API_LLM_PROVIDER=openai
HINDSIGHT_API_LLM_BASE_URL=https://api.openai.com/v1
HINDSIGHT_API_LLM_MODEL=gpt-4o-mini
HINDSIGHT_API_LLM_API_KEY=BURAYA_API_ANAHTARINIZ
EOF
chmod 600 ~/.config/hindsight/env
```

> `start-hindsight.sh` betiği `~/.config/hindsight/env` dosyasının `600` veya `400` iznine sahip olmasını zorunlu kılar; daha gevşek izin varsa başlatmayı reddeder. `new-sessions-since.txt` ve `start-hindsight.sh` dosyaları `.gitignore` içindedir.

### 3) OpenCode V2 / OpenChamber yapılandırması

OpenCode V2'de Hindsight araçları yerel plugin API'si üzerinden eklenir (ayrı MCP kaydı gerekmez). `~/.config/opencode/opencode.json` içine (veya OpenChamber **Settings → Plugins → Add plugin → Path** üzerinden) ekleyin:

```jsonc
{
  "plugins": [
    {
      "package": "<HOOKS_REPO>/plugins/hindsight-wrapper",
      "options": {
        "approvedDirs": ["~/projects"],
        "since": 1735689600000,
        "healthUrl": "http://127.0.0.1:8888/health",
        "startScript": "<HOOKS_REPO>/plugins/hindsight-wrapper/start-hindsight.sh"
      }
    }
  ]
}
```

#### OpenCode `options` alanları

| Alan | Varsayılan | Açıklama |
|---|---|---|
| `approvedDirs` | `["~/projects"]` | Hindsight'ın etkin olacağı proje kök klasörleri (worktree'ler `git-common-dir` ile otomatik tanınır). |
| `since` | `HINDSIGHT_SINCE_MS` veya `new-sessions-since.txt` | Yalnız bu Unix milisaniye zaman damgasından sonra açılan oturumlar işlenir. |
| `healthUrl` | `http://127.0.0.1:8888/health` | Servis sağlık kontrolü adresi. |
| `startScript` | `./start-hindsight.sh` | Servis kapalıysa çalıştırılacak başlatma betiği (uzak/cloud sunucuda boş bırakabilirsiniz). |
| `upstreamEntry` | `~/.local/share/hindsight/...` veya `@vectorize-io/hindsight-coding-agents` | Upstream `hindsight-coding-agents/index.js` dosyasının tam yolu. |

### 4) Codex yapılandırması (`~/.codex/config.toml` — MCP + 3 hook)

Codex tarafında hem MCP sunucusu hem de 3 yaşam döngüsü kancası (`SessionStart`, `UserPromptSubmit`, `Stop`) tanımlanır:

```toml
[mcp_servers.hindsight]
command = "node"
args = ["~/.hindsight/coding-agents/dist/mcp-server.js"]

[mcp_servers.hindsight.env]
HINDSIGHT_MCP_HARNESS = "codex"

[[hooks.SessionStart]]
[[hooks.SessionStart.hooks]]
type = "command"
command = "node '<HOOKS_REPO>/plugins/hindsight-wrapper/codex-hook.mjs'"
timeout = 30

[[hooks.UserPromptSubmit]]
[[hooks.UserPromptSubmit.hooks]]
type = "command"
command = "node '<HOOKS_REPO>/plugins/hindsight-wrapper/codex-hook.mjs'"
timeout = 30

[[hooks.Stop]]
[[hooks.Stop.hooks]]
type = "command"
command = "node '<HOOKS_REPO>/plugins/hindsight-wrapper/codex-hook.mjs'"
timeout = 60
```

Ardından Codex'te **Settings → Hooks** (veya CLI'da `/hooks`) ile 3 kancaya güven onayı verin.

> Codex `codex-hook.mjs` ortam değişkenleriyle yönetilir; birden fazla proje kökü için `HINDSIGHT_APPROVED_DIRS="~/projects:~/work"` tanımlayabilirsiniz.

### 5) Ortam değişkenleri

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `HINDSIGHT_APPROVED_DIRS` | `~/projects` | İzinli proje kökleri (`:` ile ayrılmış, Windows'ta `;`). |
| `HINDSIGHT_SINCE_MS` | `new-sessions-since.txt` | Unix milisaniye eşik zamanı. |
| `HINDSIGHT_HEALTH_URL` | `http://127.0.0.1:8888/health` | Sağlık kontrolü adresi. |
| `HINDSIGHT_START_SCRIPT` | `./start-hindsight.sh` | Otomatik başlatma betiği yolu. |
| `HINDSIGHT_UPSTREAM_ENTRY` | `~/.local/share/hindsight/...` | OpenCode için upstream `index.js` yolu. |
| `HINDSIGHT_CODING_AGENTS_DIST` | `~/.hindsight/coding-agents/dist` | Codex kancaları için upstream `dist` klasörü. |

## Doğrulama

```bash
# Yerel Hindsight sunucusunun sağlığını kontrol et
curl -fsS http://127.0.0.1:8888/health
```

İzinli bir proje klasöründe yeni oturum açtığınızda ajandan `hindsight_diagnose` veya `hindsight_sync_status` aracını çalıştırmasını isteyerek banka bağlantısının ve senkronizasyon durumunun sağlıklı olduğunu doğrulayabilirsiniz.
