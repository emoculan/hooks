# agent-memory (Codex + OpenCode yerel bellek kancaları)

Codex ve OpenCode / OpenChamber oturumları arasında açık kullanıcı tercihlerini ve onaylanmış proje kararlarını taşıyan, yalnızca Python standart kütüphanesini kullanan yerel ve kanıt tabanlı bellek sistemi.

## Ne işe yarar?

- **6 yaşam döngüsü kancası:** `SessionStart`, `UserPromptSubmit`, `Stop`, `SessionEnd`, `PreCompact`, `Interrupt`.
- **Hızlı ve yerel kanca çalışması:** Kancalar asla canlı model çağırmaz; yalnızca maskelenmiş kanıt kaydeder, idempotent işi SQLite kuyruğuna (`$CODEX_HOME/agent-memory/memory.sqlite3`) ekler ve izinli projelerde sınırlı bağlam döndürür.
- **Bağımsız öğrenme worker'ı:** Ayrı süreç olarak çalışan `agent-memory worker run` kuyruktan iş çeker, yapılandırdığınız OpenAI-uyumlu Chat Completions uç noktasından yapısal JSON adaylar çıkarır ve deterministik politika (`policy.py`) ile filtreler:
  - Geçici istekleri (*"bu cevapta"*, *"şimdilik"*, *"just this once"*) ve tek seferlik işlem onaylarını (*"evet, push et"*) asla kalıcılaştırmaz.
  - Gizli anahtar, token, JWT, e-posta ve Luhn geçerli kart numaralarını API'ye gitmeden önce maskeler (`masking.py`).
  - Proje kayıtlarını `git-common-dir` üzerinden izole eder (aynı deponun worktree'leri belleği paylaşır, farklı projeler birbirine sızmaz).
  - `forget` / `forget-topic` ile kayıtları, kanıtları, bekleyen iş kopyalarını ve FTS indeksini temizleyip tombstone bırakır.
- **İsteğe bağlı Markdown kasa yansıması:** `[vault]` bölümü açılırsa etkin kayıtları salt okunur Markdown notları olarak mevcut bir kasa klasörüne yansıtır.

## Mimari

```text
Codex hook'ları (6 olay) veya OpenCode learning-bridge
  -> olay doğrulama + gizli veri maskeleme + SQLite kuyruğa ekleme
  -> SessionStart / UserPromptSubmit: izinli proje + global bağlam enjeksiyonu

agent-memory worker run (ayrı süreç)
  -> kuyruktan iş al (lease / retry / günlük çağrı bütçesi)
  -> OpenAI-uyumlu Chat Completions (/chat/completions, json_schema)
  -> deterministik politika (kanıt alıntısı, kapsam, çelişki, tombstone)
  -> SQLite commit + Markdown görünüm
```

## Kurulum

### 1) Kuru çalışma ve kurulum

```bash
# Önizleme (dosya veya veritabanı yazmaz)
python3 hooks/agent-memory/bin/agent_memory.py install --mode observe --demo --dry-run

# Kurulum (~/.codex/agent-memory/config.toml oluşturur, ~/.codex/config.toml'a 6 hook bloğunu yedek alarak ekler)
python3 hooks/agent-memory/bin/agent_memory.py install --mode observe --project /yol/projeniz
```

Windows PowerShell için:

```powershell
python hooks\agent-memory\bin\agent_memory.py install --mode observe --project C:\yol\projeniz
```

### 2) Model ve API anahtarını yapılandırın

Kurulumla oluşan `~/.codex/agent-memory/config.toml` içindeki `[model]` bölümünü kendi OpenAI-uyumlu sağlayıcınıza göre düzenleyin:

```toml
[model]
name = "gpt-4o-mini"
base_url = "https://api.openai.com/v1"
fallback_models = []
api_key_env = "AGENT_MEMORY_API_KEY"
api_key_file = ""
```

API anahtarını ortam değişkeni olarak tanımlayın (dosyaya veya Git'e yazmayın):

```bash
export AGENT_MEMORY_API_KEY="sk-..."
```

### 3) Hook güven onayı ve etkinleştirme

- **Codex'te:** Masaüstünde **Settings → Hooks**, CLI'da `/hooks` komutuyla yeni 6 kancayı onaylayın.
- **OpenCode / OpenChamber'da:** [learning-bridge](../../plugins/learning-bridge/README.md) eklentisini kurun.
- Bağlam enjeksiyonunu açmak için `observe` kipinden `active` kipine geçin:

```bash
python3 hooks/agent-memory/bin/agent_memory.py install --mode active
```

### 4) Worker'ı çalıştırın ve durumu kontrol edin

```bash
# Kurulum, veritabanı, hook güveni ve anahtar kontrolü
python3 hooks/agent-memory/bin/agent_memory.py doctor

# Kuyruğu sürekli işle (ayrı terminalde)
python3 hooks/agent-memory/bin/agent_memory.py worker run

# Tek iş işle / kuyruğu boşalt
python3 hooks/agent-memory/bin/agent_memory.py worker run --once
python3 hooks/agent-memory/bin/agent_memory.py worker run --drain
```

## Temel CLI komutları

| Komut | İşlev |
|---|---|
| `doctor [--online] [--probe]` | Kurulum, SQLite bütünlüğü, hook güveni, worker ve model erişimini denetler |
| `status` | Kip, geçerli proje, bellek/kuyruk sayıları ve günlük bütçe |
| `projects list/add/remove/enable/disable` | Proje allowlist yönetimi |
| `list`, `show <id>`, `search <sorgu>` | Bellek kayıtlarını ve kanıtlarını inceler |
| `candidates`, `conflicts`, `confirm <id>` | Aday ve çelişen kayıtları yönetir |
| `edit <id>` | Kaydı yeni revizyon olarak günceller |
| `forget <id>`, `forget-topic <key>`, `relearn <key>` | Kalıcı unutma ve açık yeniden öğrenme |
| `pause`, `resume` | Global veya proje düzeyinde öğrenmeyi duraklatır |
| `preview`, `dry-run` | Enjekte edilecek bağlamı veya API'ye gidecek maskeli yükü gösterir |
| `promote <id>` | `AGENTS.md` için taslak diff üretir (dosyayı doğrudan değiştirmez) |
| `export`, `import` | JSON yedekleme / aktarma |
| `tidy [--apply]` | Eski aday, iş ve yetim kanıt temizliği |
| `uninstall [--service] [--purge-data --yes]` | Hook bloğunu (ve istenirse veriyi) kaldırır |

## Kaldırma

```bash
python3 hooks/agent-memory/bin/agent_memory.py uninstall
```

Bu komut yalnızca `~/.codex/config.toml` içindeki yönetilen 6 kanca bloğunu kaldırır; bellek veritabanı korunur. Veriyi de silmek için `--purge-data --yes` ekleyin.
