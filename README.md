# Codex ve OpenCode / OpenChamber Hook Koleksiyonu

Codex ve OpenCode V2 / OpenChamber oturumlarında **güvenlik koruması**, **soru kartı kapısı**, **yerel SQLite bellek öğrenimi** ve **kapsamlı uzun süreli bellek entegrasyonu** sağlayan, anonimleştirilmiş ve paylaşıma hazır hook/eklenti koleksiyonu.

> Bu depoda hiçbir kişisel bilgi, kullanıcı adı, yerel dosya yolu, özel proje adı, API anahtarı veya özel sağlayıcı uç noktası yer almaz. Tüm yollar ve model ayarları yapılandırılabilir.

---

## 16 Hook Mimarisi (Codex ↔ OpenChamber / OpenCode Karşılıkları)

Codex'te her yaşam döngüsü olayı `~/.codex/config.toml` içinde ayrı bir `[[hooks.<Olay>]]` kaydı olarak tanımlanır (**5 grup = 16 hook**). OpenCode V2 / OpenChamber'da ise aynı işlevler **Settings → Plugins** altındaki eklentilerle sağlanır:

| Grup | Codex Hook (16) | OpenCode V2 / OpenChamber Karşılığı | Sahiplik | Görevi |
|---|---|---|---|---|
| **[repo-guard](hooks/repo-guard/README.md)** | 2 (`PreToolUse`, `SessionStart`) | **[workspace-guard](plugins/workspace-guard/README.md)** (`tool: execute.before`, `session: context`) | Bu depo (MIT) | Gizli dosya koruması, `main` dalı koruması, yıkıcı komut engeli, mojibake kontrolü ve birleşmiş worktree temizliği |
| **[question-gate](hooks/question-gate/README.md)** | 2 (`UserPromptSubmit`, `Stop`) | OpenChamber'da gerekmez *(yerleşik beklemeli kart)* | Bu depo (MIT) | Codex'te asenkron soru kartı yanıtlanmadan turun kapanmasını önler |
| **[agent-memory](hooks/agent-memory/README.md)** | 6 (`SessionStart`, `UserPromptSubmit`, `Stop`, `SessionEnd`, `PreCompact`, `Interrupt`) | **[learning-bridge](plugins/learning-bridge/README.md)** (`event.subscribe`) | Bu depo (MIT) | Yerel SQLite + maskelenmiş kanıt + bağımsız worker ile tercih ve proje kararlarını öğrenir |
| **[hindsight-wrapper](plugins/hindsight-wrapper/README.md)** | 3 (`SessionStart`, `UserPromptSubmit`, `Stop`) | **[hindsight-wrapper](plugins/hindsight-wrapper/README.md)** (`session: context`, `session: prompt`, `event.subscribe`) | Sarmalayıcı bu depo (MIT) · Motor 3. parti | Hindsight belleğini yalnızca izinli proje klasörlerine ve yeni oturumlara sınırlar, servisi otomatik başlatır |
| **[cbm-augment](plugins/cbm-augment/README.md)** (`codebase-memory-mcp`) | 3 (`SessionStart`, `SubagentStart`, `PreToolUse`) | **[cbm-augment](plugins/cbm-augment/README.md)** (`tool: execute.after`) + `workspace-guard` | Köprü şablonu bu depo · İkili 3. parti | Kod grafiği indeks kapsamı ve araç sonrası yönlendirme notları ekler |

Ek olarak OpenCode tarafında isteğe bağlı [superpowers-loader](plugins/superpowers-loader/README.md) yükleyici şablonu ve 3. parti OpenChamber uzantılarının kurulum rehberi ([docs/ucuncu-parti-araclar.md](docs/ucuncu-parti-araclar.md)) yer alır.

---

## Bileşenler Ne İçin Kullanılır ve Nasıl Yapılandırılır?

### 1) `repo-guard` ve `workspace-guard` — Güvenlik ve Git Koruması
- **Ne için?** Gizli anahtar/kimlik dosyalarını (`.env`, `*.pem`, `*.keystore`, `credentials*.json`), yıkıcı komutları (`rm -rf`, `git reset --hard`, `git clean -fd`), `main` dalına doğrudan commit/push işlemlerini ve UTF-8 mojibake bozulmalarını engeller; birleşmiş worktree'leri temizler.
- **Yapılandırma:** Codex için [hooks/repo-guard/README.md](hooks/repo-guard/README.md), OpenCode / OpenChamber için [plugins/workspace-guard/README.md](plugins/workspace-guard/README.md).

### 2) `question-gate` — Codex Bekleyen Soru Kapısı
- **Ne için?** Codex'te asenkron soru kartı yanıtlanmadan ajanın turu kapatmasını `Stop` kancasıyla engeller, kullanıcı yanıt verdiğinde `UserPromptSubmit` ile kaydı temizler. *(OpenChamber'da yerleşik soru kartı zaten turu beklettiği için gerekmez.)*
- **Yapılandırma:** [hooks/question-gate/README.md](hooks/question-gate/README.md).

### 3) `agent-memory` ve `learning-bridge` — Yerel SQLite Tercih/Karar Belleği
- **Ne için?** İzinli projelerdeki oturumlardan açık kullanıcı tercihlerini ve onaylanmış kararları maskelenmiş kanıtla SQLite kuyruğuna alır; ayrı çalışan worker seçtiğiniz OpenAI-uyumlu modelle deterministik olarak filtreleyip kalıcılaştırır.
- **Yapılandırma:** Codex ve worker için [hooks/agent-memory/README.md](hooks/agent-memory/README.md), OpenCode / OpenChamber olay köprüsü için [plugins/learning-bridge/README.md](plugins/learning-bridge/README.md).

### 4) `hindsight-wrapper` — Uzun Süreli Proje Belleği Sarmalayıcısı
- **Ne için?** [Hindsight](https://github.com/vectorize-io/hindsight) motoru git geçmişi ve geçmiş sohbetlerdeki mimari kararları sürekli güncellenen bellek sayfalarına (`pages`) ve `hindsight_reflect` / `hindsight_search_pages` araçlarına dönüştürür. **`hindsight-wrapper`** ise upstream eklentiyi doğrudan çalıştırmak yerine üç koruma ekler:
  1. Yalnızca izin verdiğiniz proje köklerinde (`approvedDirs` + bağlı Git worktree'leri) etkinleşir.
  2. Yalnızca `since` zaman damgasından sonra açılan, fork edilmemiş üst düzey oturumları belleğe alır.
  3. Yerel Hindsight sunucusu (`127.0.0.1:8888/health`) kapalıysa oturum başında `flock` kilidiyle otomatik başlatır.
- **Yapılandırma özeti:** Önce `npx @vectorize-io/hindsight-coding-agents install opencode2` (ve/veya `codex`) kurun; yerel sunucu için `start-hindsight.example.sh` → `start-hindsight.sh` ve `chmod 600 ~/.config/hindsight/env` hazırlayın; ardından OpenCode'da `options.approvedDirs` + `options.since`, Codex'te `HINDSIGHT_APPROVED_DIRS` + `new-sessions-since.txt` + 3 hook + `[mcp_servers.hindsight]` ile bağlayın. Ayrıntılı rehber: [plugins/hindsight-wrapper/README.md](plugins/hindsight-wrapper/README.md).

### 5) `codebase-memory-mcp` ve `cbm-augment` — Yerel Kod Bilgi Grafiği
- **Ne için?** [codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp), kaynak kodu, belgeleri ve altyapı yapılandırmasını yerel SQLite bilgi grafiğine indeksleyerek 17 MCP aracı (`search_graph`, `trace_path`, `get_architecture`, `detect_changes`, `check_index_coverage` vb.) sunar; gereksiz tam dosya okumalarını ve token maliyetini azaltır. **Kanca katmanı (`cbm-augment.ts` ve Codex'teki 3 hook)** ise oturum başlangıcında ve `Read`/`Grep`/`Glob`/`Bash` çağrılarında proje indeks durumu ile kapsam uyarılarını otomatik olarak ajana enjekte eder.
- **Yapılandırma özeti:** `codebase-memory-mcp` ikilisini kurup `codebase-memory-mcp daemon start` ile sıcak daemon'ı başlatın; MCP sunucusunu `opencode.json` veya `~/.codex/config.toml` içine ekleyin; OpenCode için `plugins/cbm-augment/cbm-augment.ts` dosyasını `~/.config/opencode/plugins/` altına kopyalayın, Codex için 3 `hook-augment` bloğunu ekleyip `/hooks` ile onaylayın. Ayrıntılı rehber: [plugins/cbm-augment/README.md](plugins/cbm-augment/README.md).

---

## Dizin Yapısı

```text
.
├── README.md                          # Genel bakış ve hızlı başlangıç
├── LICENSE                            # MIT lisansı
├── .gitignore                         # Gizli dosyalar, yerel yapılandırmalar ve DB'ler hariç
├── docs/
│   └── ucuncu-parti-araclar.md        # 3. parti motorlar, OpenChamber uzantıları ve dahili eklentiler
├── examples/
│   ├── codex.hooks.example.toml       # Codex için 16 hook'luk örnek ~/.codex/config.toml bloğu
│   └── opencode.plugins.example.jsonc # OpenCode V2 / OpenChamber için örnek opencode.json bloğu
├── hooks/
│   ├── repo-guard/                    # Güvenlik, git/main ve birleşmiş worktree temizlik kancası
│   ├── question-gate/                 # Codex asenkron soru kartı Stop kapısı
│   └── agent-memory/                  # Yerel SQLite bellek kancaları, CLI ve bağımsız worker
└── plugins/
    ├── workspace-guard/               # OpenCode V2: repo-guard + proje MCP/ajan/skill köprüsü
    ├── learning-bridge/               # OpenCode V2: oturum olayları -> agent-memory köprüsü
    ├── hindsight-wrapper/             # Codex + OpenCode V2: kapsamlı Hindsight sarmalayıcısı
    ├── cbm-augment/                   # OpenCode V1/V2: codebase-memory-mcp köprü şablonu
    └── superpowers-loader/            # OpenCode V2: yerel Superpowers yükleyici şablonu
```

---

## OpenChamber İçinde Hook'lar Nereden Yönetilir?

OpenChamber'da ayrı bir **"Hooks"** sekmesi yoktur; bileşen türüne göre şu ekranlar kullanılır:

- **OpenCode kanca eklentileri (`plugins/`):** **Settings → Plugins** (*OpenCode* grubu). Kart üzerinden yüklenme durumunu görebilir, anlık açıp kapatabilir, `options` JSON ayarlarını düzenleyebilir veya tekil `.ts`/`.js` dosyası ekleyebilirsiniz.
- **OpenChamber uzantıları (`guard-extension`, `mcp-console`, `worktree-decisions`):** **Settings → Extensions**.
- **Dış servis webhook'ları:** **Workflows** paneli (*Settings → General → OpenChamber Tools* altında etkinse).
- **Worktree kurulum/temizlik komutları:** **Settings → Projects → Worktree**.

---

## Hızlı Başlangıç

### Gereksinimler

- **Node.js 20+** (`repo-guard`, OpenCode V2 eklentileri ve `hindsight-wrapper` için)
- **Python 3.11+** (`question-gate` ve `agent-memory` için; ek pip paketi gerekmez)
- **Git**

### 1) Depoyu klonlayın

```bash
git clone https://github.com/emoculan/hooks.git ~/hooks
cd ~/hooks
```

### 2) OpenCode / OpenChamber kurulumu

1. [examples/opencode.plugins.example.jsonc](examples/opencode.plugins.example.jsonc) dosyasını referans alarak kullanmak istediğiniz eklentileri `~/.config/opencode/opencode.json` içindeki `"plugins"` dizisine ekleyin (veya OpenChamber'da **Settings → Plugins → Add plugin** ekranını kullanın).
2. `workspace-guard` içinde proje bazlı MCP/ajan tanımlamak isterseniz:
   ```bash
   cp plugins/workspace-guard/projects.example.json plugins/workspace-guard/projects.json
   ```
3. `codebase-memory-mcp` kullanıyorsanız tekil dosya eklentisini kopyalayın:
   ```bash
   mkdir -p ~/.config/opencode/plugins
   cp plugins/cbm-augment/cbm-augment.ts ~/.config/opencode/plugins/cbm-augment.ts
   ```
4. OpenCode V2 yapılandırma dosyalarını izlediği için değişiklikler yeniden başlatma gerekmeden birkaç saniye içinde yüklenir.

### 3) Codex kurulumu (16 hook)

1. `agent-memory` kurulumu (6 hook'u `~/.codex/config.toml` içine otomatik birleştirir ve yedek alır):
   ```bash
   python3 hooks/agent-memory/bin/agent_memory.py install --mode observe --project /yol/projeniz
   ```
2. Kalan kancalar (`repo-guard`, `question-gate`, `codebase-memory-mcp`, `hindsight-wrapper`) için [examples/codex.hooks.example.toml](examples/codex.hooks.example.toml) içindeki ilgili blokları `~/.codex/config.toml` dosyanıza kopyalayıp `<HOOKS_REPO>` yolunu güncelleyin.
3. Codex masaüstünde **Settings → Hooks** veya CLI'da `/hooks` komutuyla yeni kancalara güven onayı verin.

---

## Doğrulama ve Testler

Kurulumdan önce veya değişiklik yaptıktan sonra tüm yerel testleri çalıştırabilirsiniz:

```bash
# repo-guard güvenlik testleri
node --test hooks/repo-guard/repo-guard.test.mjs

# learning-bridge olay köprüsü testleri
node --test plugins/learning-bridge/learning.test.mjs

# Python sözdizimi doğrulaması
python3 -m py_compile hooks/question-gate/question_gate.py hooks/agent-memory/bin/*.py hooks/agent-memory/src/agent_memory/*.py
```

---

## Güvenlik ve Gizlilik Notları

- `projects.json`, `new-sessions-since.txt`, `start-hindsight.sh`, `.env*` ve çalışma zamanı SQLite/günlük dosyaları `.gitignore` ile sürüm dışındadır.
- API anahtarlarını hiçbir zaman yapılandırma veya kod içine yazmayın; yalnızca ortam değişkeni (`AGENT_MEMORY_API_KEY`, `HINDSIGHT_API_LLM_API_KEY` vb.) veya `chmod 600` izinli yerel gizli dosyalar kullanın.
- Her kancanın ayrıntılı kurulum ve çalışma sözleşmesi için kendi klasöründeki `README.md` dosyasına bakın.

## Lisans

Bu depodaki özgün kod ve belgeler [MIT Lisansı](LICENSE) ile lisanslanmıştır. Üçüncü parti araçlar ve uzantılar kendi depolarındaki lisanslara tabidir.
