# Codex ve OpenCode / OpenChamber Hook Koleksiyonu

Codex ve OpenCode V2 / OpenChamber oturumlarında **güvenlik koruması**, **soru kartı kapısı**, **yerel SQLite bellek öğrenimi** ve **kapsamlı uzun süreli bellek entegrasyonu** sağlayan, anonimleştirilmiş ve paylaşıma hazır hook/eklenti koleksiyonu.

> Bu depoda hiçbir kişisel bilgi, kullanıcı adı, yerel dosya yolu, özel proje adı, API anahtarı veya özel sağlayıcı uç noktası yer almaz. Tüm yollar ve model ayarları yapılandırılabilir.

---

## 16 Hook Mimarisi (Codex ↔ OpenChamber / OpenCode Karşılıkları)

Codex'te her yaşam döngüsü olayı `~/.codex/config.toml` içinde ayrı bir `[[hooks.<Olay>]]` kaydı olarak tanımlanır (**5 grup = 15 hook**). OpenChamber artık yerleşik bir **Hooks** motoru ve **Settings → OpenCode → Hooks** (kısaca **Settings → Hooks**) sayfası içerir (`feat/hook-management`): Codex benzeri stdin/çıkış sözleşmesi, kapsam başına **parmak izi onayı**, sunucu taraflı komut çalıştırıcı, yönetilen `openchamber-hooks` eklentisi ve harici eklenti köprüsü. v1 olay kataloğu 11 olaydır: `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PermissionRequest`, `PreCompact`, `SessionStart`, `Interrupt`, `SessionEnd`, `Stop`, `ModelRequest`, `ModelResolve`. Önceki **Settings → Plugins** tabanlı kanca eklentileri bağımsız/taşınabilir alternatif ve geçiş yolu olarak durur (özellikle OpenChamber dışı OpenCode CLI ve eklenti gerektiren yetenekler için):

| Grup | Codex Hook (15) | OpenChamber yerleşik Hooks (v1) · portatif eklenti alternatifi | Sahiplik | Görevi |
|---|---|---|---|---|
| **[repo-guard](hooks/repo-guard/README.md)** | 2 (`PreToolUse`, `SessionStart`) | **Settings → Hooks:** `PreToolUse` + `SessionStart` (OpenCode araç adları için ince adaptör gerekir) · portatif alternatif: **[workspace-guard](plugins/workspace-guard/README.md)** (`tool: execute.before`, `session: context`) | Bu depo (MIT) | Gizli dosya koruması, `main` dalı koruması, yıkıcı komut engeli, mojibake kontrolü ve birleşmiş worktree temizliği |
| **[question-gate](hooks/question-gate/README.md)** | 2 (`UserPromptSubmit`, `Stop`) | OpenChamber'da gerekmez *(yerleşik beklemeli kart)*; yerleşik `Stop` yalnızca gözlemdir ve turu bloklayamaz | Bu depo (MIT) | Codex'te asenkron soru kartı yanıtlanmadan turun kapanmasını önler |
| **[agent-memory](hooks/agent-memory/README.md)** | 6 (`SessionStart`, `UserPromptSubmit`, `Stop`, `SessionEnd`, `PreCompact`, `Interrupt`) | **Settings → Hooks:** aynı olay adları (OpenCode yükü için adaptörle) · portatif alternatif: **[learning-bridge](plugins/learning-bridge/README.md)** (`session: context`) | Bu depo (MIT) | Etkin oturum ajanı, yerel SQLite belleğe bilinçli kayıt ekler |
| **[hindsight-wrapper](plugins/hindsight-wrapper/README.md)** | 2 (`SessionStart`, `UserPromptSubmit`) | **Settings → Hooks:** aynı 2 olay (adaptörle) · portatif alternatif: **[hindsight-wrapper](plugins/hindsight-wrapper/README.md)** (`session: context`) | Sarmalayıcı bu depo (MIT) · Motor 3. parti | Oturum ajanının açıkça seçtiği proje bilgisini yerel LLM’siz MCP/CLI üzerinden saklar ve arar |
| **[cbm-augment](plugins/cbm-augment/README.md)** (`codebase-memory-mcp`) | 3 (`SessionStart`, `SubagentStart`, `PreToolUse`) | **Settings → Hooks:** `SessionStart` + `PreToolUse` (`shell` eşleyicisi) · portatif alternatif: **[cbm-augment](plugins/cbm-augment/README.md)** (`tool: execute.after`) + `workspace-guard` | Köprü şablonu bu depo · İkili 3. parti | Kod grafiği indeks kapsamı ve araç sonrası yönlendirme notları ekler |

Ek olarak OpenCode tarafında isteğe bağlı [superpowers-loader](plugins/superpowers-loader/README.md) yükleyici şablonu ve 3. parti OpenChamber uzantılarının kurulum rehberi ([docs/ucuncu-parti-araclar.md](docs/ucuncu-parti-araclar.md)) yer alır. `superpowers-loader` bir kanca motoru değildir; upstream eklentinin skill/oturum kancalarını yüklediği için eklenti yolunda kalır.

> **Yerleşik Hooks sınırları:** v1'de `SubagentStart` ayrı bir olay değildir (alt oturumlar `SessionStart` ile `parent_id` taşıyarak gelir); `Stop`, turu bloklayamaz ve kararları yok sayılır; `PreCompact`, `SessionStart`, `Interrupt`, `SessionEnd`, `Stop`, `ModelRequest`, `ModelResolve` deneysel/gözlem ağırlıklıdır. Engelleyici olaylar `UserPromptSubmit`, `PreToolUse` ve `PermissionRequest`'tir ve hata/zaman aşımında kapalı kalır (fail closed). Proje kanca tanımları `.openchamber/project.json` içinde, onay kayıtları ise depo dışındaki kullanıcı veri dizininde tutulur; kanca tanımındaki herhangi bir alan (komut, ad, olay, eşleyici, zaman aşımı veya `enabled`) değişince onay yeniden istenir.

---

## Bileşenler Ne İçin Kullanılır ve Nasıl Yapılandırılır?

### 1) `repo-guard` ve `workspace-guard` — Güvenlik ve Git Koruması
- **Ne için?** Gizli anahtar/kimlik dosyalarını (`.env`, `*.pem`, `*.keystore`, `credentials*.json`), yıkıcı komutları (`rm -rf`, `git reset --hard`, `git clean -fd`), `main` dalına doğrudan commit/push işlemlerini ve UTF-8 mojibake bozulmalarını engeller; birleşmiş worktree'leri temizler.
- **Yapılandırma:** Codex için [hooks/repo-guard/README.md](hooks/repo-guard/README.md). OpenChamber'da **Settings → Hooks** üzerinden `PreToolUse` + `SessionStart` komutları olarak bağlanabilir (OpenCode araç adları ve olay alanları için ince bir adaptör gerekir); bağımsız OpenCode veya ek proje MCP/ajan/skill kaydı için [plugins/workspace-guard/README.md](plugins/workspace-guard/README.md) portatif alternatif olarak kalır.

### 2) `question-gate` — Codex Bekleyen Soru Kapısı
- **Ne için?** Codex'te asenkron soru kartı yanıtlanmadan ajanın turu kapatmasını `Stop` kancasıyla engeller, kullanıcı yanıt verdiğinde `UserPromptSubmit` ile kaydı temizler. *(OpenChamber'da yerleşik soru kartı zaten turu beklettiği için gerekmez.)*
- **Yapılandırma:** [hooks/question-gate/README.md](hooks/question-gate/README.md).

### 3) `agent-memory` ve `learning-bridge` — Yerel SQLite Tercih/Karar Belleği
- **Ne için?** İzinli projelerde açık kullanıcı tercihlerini, onaylanmış kararları ve doğrulanmış bilgileri mevcut ana veya alt ajan `remember` komutuyla seçip yerel SQLite bellekte saklar. Hook mevcut ajana kayıt hatırlatması döndürür; bağımsız worker ve model çağrısı kaldırılmıştır. Ayrıntılar [hooks/agent-memory/OPERATIONS.md](hooks/agent-memory/OPERATIONS.md) dosyasındadır.
- **Yapılandırma:** Codex ve bilinçli kayıt için [hooks/agent-memory/README.md](hooks/agent-memory/README.md). OpenChamber'da **Settings → Hooks** aynı olay adlarıyla komut çalıştırabilir (OpenCode yükü için adaptörle); bağımsız OpenCode / taşınabilir olay köprüsü için [plugins/learning-bridge/README.md](plugins/learning-bridge/README.md).

### 4) `hindsight-wrapper` — Uzun Süreli Proje Belleği Sarmalayıcısı
- **Ne için?** [Hindsight](https://github.com/vectorize-io/hindsight) motoru yerel, semantik proje belleği sağlar. Ana veya alt ajan kalıcı özeti açıkça `hindsight_retain` aracıyla yazar ve ilgili bilgiyi `hindsight_recall` ile arar. Bağlı Git worktree'leri aynı proje bankasını kullanır, aynı adlı farklı projeler ayrılır.
- **Yapılandırma:** `memory_api_session.py` ve `start-hindsight.example.sh` yerel chunks/ONNX kipi kullanır. Kancalar sabit bağlam hatırlatması sağlar, MCP/CLI doğrulanmış no-LLM özel uç noktalarıyla konuşur. Taşınan projelerde Hindsight takma adları eski ve yeni kayıtları tek bankada birleştirir. Panelde **Documents** bölümünden tarihli taramalara ve konu notlarına erişilir. [Kurulum ve geçiş rehberi](plugins/hindsight-wrapper/README.md).

### 5) `codebase-memory-mcp` ve `cbm-augment` — Yerel Kod Bilgi Grafiği
- **Ne için?** [codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp), kaynak kodu, belgeleri ve altyapı yapılandırmasını yerel SQLite bilgi grafiğine indeksleyerek 17 MCP aracı (`search_graph`, `trace_path`, `get_architecture`, `detect_changes`, `check_index_coverage` vb.) sunar; gereksiz tam dosya okumalarını ve token maliyetini azaltır. **Kanca katmanı (`cbm-augment.ts` ve Codex'teki 3 hook)** ise oturum başlangıcında ve `Read`/`Grep`/`Glob`/`Bash` çağrılarında proje indeks durumu ile kapsam uyarılarını otomatik olarak ajana enjekte eder.
- **Yapılandırma özeti:** `codebase-memory-mcp` ikilisini kurup `codebase-memory-mcp daemon start` ile sıcak daemon'ı başlatın; MCP sunucusunu `opencode.json` veya `~/.codex/config.toml` içine ekleyin; OpenChamber'da **Settings → Hooks** üzerinden `SessionStart` + `PreToolUse` (`shell` eşleyicisi) olarak `hook-augment` komutunu tanımlayabilirsiniz; araç sonrası bağlam ipuçları için `plugins/cbm-augment/cbm-augment.ts` dosyasını `~/.config/opencode/plugins/` altına kopyalayın veya **Settings → Plugins** ile ekleyin; Codex için 3 `hook-augment` bloğunu ekleyip `/hooks` ile onaylayın. Ayrıntılı rehber: [plugins/cbm-augment/README.md](plugins/cbm-augment/README.md).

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
│   ├── codex.hooks.example.toml       # Codex için 15 hook'luk örnek ~/.codex/config.toml bloğu
│   └── opencode.plugins.example.jsonc # OpenCode V2 / OpenChamber için örnek opencode.json bloğu
├── hooks/
│   ├── repo-guard/                    # Güvenlik, git/main ve birleşmiş worktree temizlik kancası
│   ├── question-gate/                 # Codex asenkron soru kartı Stop kapısı
│   └── agent-memory/                  # Yerel SQLite bellek kancaları, CLI ve OPERATIONS.md
└── plugins/
    ├── workspace-guard/               # Portatif OpenCode V2: repo-guard + proje MCP/ajan/skill köprüsü
    ├── learning-bridge/               # Portatif OpenCode V2: oturum olayları -> agent-memory köprüsü
    ├── hindsight-wrapper/             # Codex + OpenCode V2: kapsamlı Hindsight sarmalayıcısı ve sunucu örnekleri
    ├── cbm-augment/                   # OpenCode V1/V2: codebase-memory-mcp köprü şablonu
    └── superpowers-loader/            # OpenCode V2: yerel Superpowers yükleyici şablonu
```

---

## OpenChamber İçinde Hook'lar Nereden Yönetilir?

OpenChamber artık kanca tanımlarını yerleşik **Hooks** motoruyla yönetir. Bileşen türüne göre ekranlar şunlardır:

- **Yerleşik kancalar (önerilen):** **Settings → OpenCode → Hooks** (*Settings → Hooks*). Global (User) ve proje kapsamı ayrı yönetilir; kancalar paket/özel gruba göre listelenir. Yeni kanca ekleyin, düzenleyin, açıp kapatın, onaylayın veya silin. Bir kanca yalnızca **etkin** ve güncel **parmak izi** bu kapsam için onaylıysa çalışır; komut dâhil herhangi bir alanın değişmesi onayı geçersiz kılar. Komut proje kökünde, stdin'de tek JSON olay ve `OPENCHAMBER_HOOK_EVENT`, `OPENCHAMBER_HOOK_ID`, `OPENCHAMBER_HOOK_NAME` ortam değişkenleriyle çalışır. Çıkış `0` devam eder, `2` bloklar (gerekçe `stderr`/JSON); `UserPromptSubmit`, `PreToolUse`, `PermissionRequest` dışındaki olaylar deneysel/gözlemdir. Kanca adını `Paket (Olay)` biçiminde verirseniz — parantez içi geçerli bir kanca olayı olmak koşuluyla — listede paket grubunda toplanır. Proje tanımları `.openchamber/project.json` içine yazılır; onaylar depo dışında kullanıcı veri dizininde tutulur.
- **Portatif/bağımsız OpenCode eklentileri (`plugins/`):** **Settings → Plugins** (*OpenCode* grubu) veya `~/.config/opencode/opencode.json`. OpenChamber dışı OpenCode CLI oturumları, proje bazlı MCP/ajan/skill kaydı (`workspace-guard`), skill/oturum kancaları (`superpowers-loader`), Hindsight yerel ajan bellek hatırlatması ve araç sonrası bağlam ipuçları (`cbm-augment.ts`) gibi yerleşik Hooks'un kapsamadığı yetenekler için hâlâ kullanılır. Kanca olaylarını yalnızca taşıyan eklentiler (`workspace-guard`, `learning-bridge` gibi) bağımsız/taşınabilir alternatif veya geçiş yolu olarak korunabilir; OpenChamber'da aynı kancalar **Settings → Hooks** içine Codex uyumlu komut + gerekirse ince adaptörle doğrudan eklenebilir.
- **OpenChamber uzantıları (`guard-extension`, `mcp-console`, `worktree-decisions`):** **Settings → Extensions**.
- **Dış servis webhook'ları:** **Workflows** paneli (*Settings → General → OpenChamber Tools* altında etkinse).
- **Worktree kurulum/temizlik komutları:** **Settings → Projects → Worktree**.

### Hook çalışma görünürlüğü

OpenChamber (`feat/hook-management`) kanca çalışma sonuçlarını oturum zaman çizelgesinde (chat canvas) **hook notice** satırları olarak gösterir:

- **Hata, blok, zaman aşımı ve callback hataları** kalın punto ve kırmızı bant içinde, genişletilebilir ayrıntıyla gösterilir.
- **Başarılı çalışmalardan** yalnızca `UserPromptSubmit`, `SessionStart`, `Stop`, `PreCompact`, `Interrupt`, `SessionEnd` ve `PermissionRequest` olayları gri özet satırı olarak görünür. `PreToolUse` ve `PostToolUse` başarıları yalnızca hata/blok durumunda görünür; `ModelRequest`/`ModelResolve` dâhil diğer olayların başarıları gösterilmez.
- Bu satırlar **Settings → OpenCode → Hooks** sayfasının çalıştırma geçmişi/lastRun görünürlüğü **değildir**; sohbet zaman çizelgesine özgüdür. Hooks sayfasındaki onay/etkin durumu bir kancanın **çalıştırılmaya uygun** olduğunu gösterir; çalıştırma geçmişi ve son çalıştırma (`lastRun`) bilgisi henüz o sayfada gösterilmez.
- Genişletilebilir ayrıntıda olay, durum, kanca adı/kapsamı/kimliği, çıkış kodu, zaman aşımı ve gerekçe yer alır. Engelleyici olaylarda hata/blok gerekçesi komutun `stderr` çıktısından veya JSON kararından da izlenebilir; eklenti tabanlı eski yolda ilgili eklentinin `console.warn` mesajları kullanılır.

Kanca komutlarınızı eklerken hataları görünür kılmak için kendi günlük dosyanıza yazın veya engelleyici olaylarda `stderr`'e anlamlı gerekçe basın.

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

**A) Yerleşik Hooks ile (OpenChamber, önerilen):**

1. `agent-memory` gibi komut tabanlı kancaların kurulumunu kendi README'sinden yapın (ör. `agent_memory.py install` ve oturumdan `remember` kaydı).
2. OpenChamber'da **Settings → OpenCode → Hooks** sayfasını açın; `User` veya `Project` kapsamını seçin.
3. **Add hook** ile ad, olay, eşleyici (regex), komut ve zaman aşımını girin. OpenCode araç adları (`shell`, `read`, `edit`, `patch` vb.) ile Codex uyumlu scriptlerin beklediği alanlar farklıysa ince bir adaptör komutu kullanın. Kaydederken/etkinleştirirken onay isteyin; dışarıdan değiştirilen kanca yeniden onay ister.
4. Komut yolu yerine `<HOOKS_REPO>` gibi yer tutucuları kendi klon yolunuzla değiştirin; kişisel yolları veya anahtarları komut dosyasına yazmayın.

**B) Portatif/bağımsız eklentilerle (OpenCode CLI ve eklenti yetenekleri için):**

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

### 3) Codex kurulumu (15 hook)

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
python3 -m py_compile hooks/question-gate/question_gate.py hooks/agent-memory/bin/*.py hooks/agent-memory/src/agent_memory/*.py plugins/hindsight-wrapper/*.py

# agent-memory birim testleri (bilinçli kayıt, kapsam, geçmiş sağlayıcı uyumluluğu)
python3 -m unittest discover -s hooks/agent-memory/tests -p 'test_*.py'

# Hindsight failover örneği testi
python3 -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py'
node --test plugins/hindsight-wrapper/tests/session-memory.test.mjs

# Hindsight başlatma betiği sözdizimi
bash -n plugins/hindsight-wrapper/start-hindsight.example.sh
```

---

## Güvenlik ve Gizlilik Notları

- `projects.json`, `start-hindsight.sh`, `.env*` ve çalışma zamanı SQLite/günlük dosyaları `.gitignore` ile sürüm dışındadır.
- API anahtarlarını hiçbir zaman yapılandırma veya kod içine yazmayın; yalnızca ortam değişkeni (`AGENT_MEMORY_API_KEY`, `HINDSIGHT_API_LLM_API_KEY` vb.) veya `chmod 600` izinli yerel gizli dosyalar kullanın.
- Her kancanın ayrıntılı kurulum ve çalışma sözleşmesi için kendi klasöründeki `README.md` dosyasına bakın.

## Lisans

Bu depodaki özgün kod ve belgeler [MIT Lisansı](LICENSE) ile lisanslanmıştır. Üçüncü parti araçlar ve uzantılar kendi depolarındaki lisanslara tabidir.
