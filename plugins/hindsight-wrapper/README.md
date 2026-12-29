# Hindsight proje belleği (Codex ve OpenCode)

Hindsight burada yerel, arama yapılabilir bir proje belleğidir. Neyi kaydedeceğine ve özetin metnine oturumdaki ajan karar verir. Kancalar kullanım zamanı ve gizlilik kurallarını hatırlatır. OpenChamber ile çalışan ayrı [OpenCode denetim eklentisi](#opencode-kullanım-denetimi) eksik adımları izler.

- Codex `SessionStart` olayında ayrıntılı yönergeyi, `UserPromptSubmit` olayında kısa hatırlatmayı iletir. OpenChamber adaptörü de uygun oturumlarda bu iki metni kullanır. Bağımsız `opencode-plugin.mjs` aynı yönergeyi kayıt biçimiyle birlikte `session: context` olayında iletir. Eski Codex `Stop` kaydı sessizce tamamlanır.
- Hiçbir kanca upstream eklentiyi çalıştırmaz, sohbet geçmişine/transkripte erişmez, sunucu başlatmaz veya Hindsight'a otomatik istek göndermez.
- MCP yalnız `hindsight_retain` ve `hindsight_recall` araçlarını sunar. Aynı araçlara komut satırından açıkça erişilebilir.
- Yerel sunucu `none` LLM sağlayıcısını, `chunks` retain kipini, önbellekteki ONNX embedding/reranker modellerini kullanır. Otomatik consolidation/observations, eski worker kuyruğu, failover, reflect, sayfa üretimi ve doğrudan upstream MCP devre dışıdır. Mevcut bankaların eski extraction stratejilerine çalışma anında uyulmaz, kayıtlı banka ayarları silinmez.

## Kurulum ve geçiş

Kurulu Hindsight Python ortamınızın ve yerel veritabanının yedeğini alın. Var olan upstream kancaları/MCP hedefleri yerine aşağıdaki yolları kullanın. Eski hizmeti veya bekleyen işlemleri durdurmadan önce gerçekten hangi sürecin 8888 portunda çalıştığını doğrulayın. Bir sağlık yanıtı tek başına LLM yapılandırmasını kanıtlamaz.

1. Bu klasördeki başlatıcı, mevcut yerel Hindsight sanal ortamını kullanır. Önce yapılandırmayı hizmeti açmadan kontrol edin:

   ```bash
   bash plugins/hindsight-wrapper/start-hindsight.example.sh --check-config
   ```

2. Eski hizmet kontrollü biçimde kapatıldıktan sonra yeni yerel hizmeti açıkça başlatın:

   ```bash
   bash plugins/hindsight-wrapper/start-hindsight.example.sh
   ```

   Kalıcı kullanım için aşağıdaki systemd kullanıcı hizmetini kurabilirsiniz. Böylece bilgisayar yeniden açıldığında kullanıcı oturumuyla birlikte yerel bellek hizmeti de açılır. Oturum kancası ve MCP süreç başlatmaz. Hizmet doğrulanamazsa bellek erişimi hata verir ve normal sohbet devam eder.

   Betik varsayılan olarak `~/.config/hindsight/env` dosyasını (izin `600` veya `400`) okur. Yerel veritabanı bağlantısını ve ONNX model seçimini korur, eski LLM sağlayıcılarını ve operasyon bazlı/failover üyelerini temizler. Modellerin önceden yerel önbellekte bulunması gerekir. Eksik model varsa işlem hata verir, indirme açılmaz. Betik çalışan başka hizmeti sonlandırmaz.

3. Codex yapılandırmasına (`~/.codex/config.toml`) mevcut Hindsight MCP kaydının yerine şunu ekleyin:

   ```toml
   [mcp_servers.hindsight]
   command = "node"
   args = ["<HOOKS_REPO>/plugins/hindsight-wrapper/mcp-server.mjs"]

   [mcp_servers.hindsight.env]
   HINDSIGHT_APPROVED_DIRS = "/absolute/approved/projects"
   # Yalnız eski bankası doğrulanmış proje kökleri (isteğe bağlı).
   HINDSIGHT_LEGACY_PROJECTS = "/absolute/approved/projects/project-a"

   [[hooks.SessionStart]]
   [[hooks.SessionStart.hooks]]
   type = "command"
   command = "node '<HOOKS_REPO>/plugins/hindsight-wrapper/codex-hook.mjs'"
   timeout = 5

   [[hooks.UserPromptSubmit]]
   [[hooks.UserPromptSubmit.hooks]]
   type = "command"
   command = "node '<HOOKS_REPO>/plugins/hindsight-wrapper/codex-hook.mjs'"
   timeout = 5
   ```

   Hook, MCP ve yerel sunucu aynı izinli proje listesini kullanmalıdır. Sunucu için bu değişkenleri başlatıcının okuduğu yerel env dosyasına, Codex/OpenCode araçları için MCP ortamına ekleyin. `HINDSIGHT_APPROVED_DIRS` verilmezse mevcut `~/.hindsight/coding-agent.json` dosyasındaki etkin opt-in yolları kullanılır, yoksa varsayılan `~/projects` yoludur. Eski `hindsight-coding-agents` MCP sürecinin bağlı kaldığı istemci oturumunu yeniden açın. Hook yolunu değiştirdiyseniz Codex'in hook güven onayı geçerlidir.

4. Bağımsız OpenCode V2 hatırlatıcısı için (OpenChamber adaptörü zaten hatırlatıyorsa bu adımı atlayın):

   ```json
   {
     "package": "<HOOKS_REPO>/plugins/hindsight-wrapper",
     "options": {"approvedDirs": ["/absolute/approved/projects"]}
   }
   ```

   OpenCode'un yerel MCP kaydını da `node <HOOKS_REPO>/plugins/hindsight-wrapper/mcp-server.mjs` komutuna yöneltin. OpenChamber yerleşik hook adaptörü yalnız `SessionStart` ve `UserPromptSubmit` olaylarını yukarıdaki Codex kancasına iletmelidir. `Stop` için veri toplamayı bırakın.

Kurulumda mevcut upstream eklenti yapılandırmasını ayrıca saklayabilirsiniz. Yeni entegrasyon, upstream betiklerini veya eski session/kanca zaman eşiğini kullanmaz. Önceden çalışan upstream MCP istemci süreçleri dosya değişikliğini kendiliğinden kullanmaz. İlgili istemciyi kontrollü yeniden açın. Yeni MCP, eski API çalışıyorken yazım ve recall isteğini yerel no-LLM kanıtı alınamadığı için engeller.

### OpenCode kullanım denetimi

`local.hindsight-checks` her izinli projede OpenChamber adaptörünün **o kullanıcı mesajı için** ilettiği `hindsight` grubuyla etkinleşir. Oturum kimliği, mesaj kimliği, dizin ve Git deposunun bankası eşleşmelidir. İlk teslimde `model-context` kaydı en fazla 30 dakikalık olmalıdır. Uzun görevlerde adaptörün `state` dosyası ve güncel oturum bilgileri yeniden kontrol edilir. Belleği kapatılan, eski, alt ajan ve çatallanmış oturumlar kapsam dışıdır. Adaptörün olumlu kararı yoksa denetim açılmaz. Bu nedenle yalın CLI ve Codex'te mevcut hatırlatıcıların davranışı korunur.

**İlk kurulum.** Önce yerel `hindsight` MCP sunucusunu `mcp-server.mjs` ile yapılandırın. OpenChamber adaptörünün etiketli bağlam kaydı ve `model-context.js` yüklü olmalıdır. Aşağıdaki işlem yalnızca yeni eklenti dizinini ekler. Mevcut bir kurulum varsa önce onu eklenti dizininin dışında yedekleyin. Güncellemede `index.js`, `usage-policy.mjs` ve `session-start.mjs` dosyalarını aynı sürümden alın.

```bash
(
  set -eu
  src=plugins/hindsight-wrapper
  config="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
  dest="$config/plugins/hindsight-checks"
  test ! -e "$dest"
  install -d -m 700 "$config/plugins"
  stage=$(mktemp -d "$config/.hindsight-checks.XXXXXX")
  install -m 600 "$src/usage-checks.mjs" "$stage/index.js"
  install -m 600 "$src"/{usage-policy,session-start}.mjs "$stage/"
  mv -T "$stage" "$dest"
)
```

OpenCode eklenti dizinini otomatik yükler. Aynı modülü `plugins` listesine tekrar eklemeyin. Geri almak için `hindsight-checks` klasörünü `plugins` dizininin dışına taşıyın. Hatırlatıcı, MCP, yerel veritabanı ve diğer eklentiler yerinde kalır.

**Yavaş MCP başlangıcı.** OpenCode 2.7.0 ilk araç listesini `context` kancasından önce seçer. Hindsight bağlantısı o sırada kuruluyorsa arama ve kayıt araçları ilk istekte eksik kalabilir. Bu yüzden eklenti, izinli proje ve uygun oturumlarda `prompt` sırasında OpenCode'un yerel bağlantı durumunu kontrol eder. `hindsight` sunucusu `pending` durumundaysa durum değişikliğini bekler. Kontrol ve bekleme birlikte en fazla dört saniye sürer. Sunucu hazırsa, tanımlı değilse, devre dışıysa veya hata bildirdiyse beklemez.

Bu kontrol adaptörün mesaj izninden önce çalışabilir. Bellek kapalıysa veya oturum alt ajan ya da çatallanma olarak işaretlenmişse mevcut oturum ve adaptör kayıtlarındaki kısıtlar beklemeyi de engeller. Aynı mesajın eşzamanlı teslimleri tek beklemeyi paylaşır. Kontrol Hindsight'a istek göndermez, bağlantı başlatmaz ve kayıt yetkisi vermez. İzinler `context` sırasında yeniden denetlenir. Süre dolduğunda veya durum okunamadığında sohbet devam eder. Doğrulanamayan işlemler için aşağıdaki tek telafi kuralı geçerlidir.

**Ajanın iş akışı.** Önce `hindsight_recall` ile geçmişi arayın. Code Mode içindeki gerçek MCP çağrısının tamamlanması ve geçerli proje bankasından bir sonuç listesi dönmesi gerekir; boş liste geçerlidir. Beceri yükleme ve Code Mode sarmalayıcısı dışında başka araç çalıştıktan sonra yapılan ilk başarılı arama `late` olarak işaretlenir. Sorgunun görevle anlamsal ilişkisini ajan değerlendirir.

Aynı asistan mesajında birden fazla `execute` çağrısı eşzamanlı çalışabilir. Eklenti her çağrıyı kendi kimliğiyle izler. Biri tamamlandığında diğerlerinin başlattığı arama ve kayıtlar izlenmeye devam eder. Mesajdaki son `execute` bittikten sonra başlayan iç çağrılar denetime katılmaz.

Son yanıttan önce ilgili belgeleri inceleyin ve gerekirse güncelleyin. Yeni bir kalıcı bulgu varsa kaydı yapıp yanıtı kontrol edin. Ardından OpenCode'un yerel `hindsight_check` aracını çağırın:

- `docs`: `updated` (güncelledim), `current` (inceledim, güncel) veya `not_applicable` (ilgili belge yok). Bu alan ajanın beyanıdır. Başarılı bir `patch`, `edit` veya `write` işlemi belge kararını ve varsa atlama gerekçesini sıfırlar. Düzenleme `hindsight_check` izin kontrolünü beklerken tamamlanırsa bekleyen karar da geçersiz olur. Son düzenlemeden sonra belgeleri yeniden inceleyip kararınızı bildirin.
- `skip`: Yalnız kayıt gerekmiyorsa `no_change` (yeni kalıcı bilgi yok), `already_recorded` (zaten kayıtlı) veya `privacy` (gizlilik). Başarısız yazımı bu yolla kapatamazsınız.
- `show_topic`: Son kaydın konu anahtarı paylaşılabilir bir teknik başlıksa `true` verin. Varsayılanı kapalıdır. Özel ad, müşteri bilgisi veya başka özel veri içeriyorsa kapalı tutun. Bu alan başlık metni kabul etmez. Bir sonraki yazma girişimi önceki gösterim tercihini sıfırlar.
- Örnek: başarılı kayıt sonrası `{"docs":"updated","show_topic":true}`; yeni bulgu yoksa `{"docs":"current","skip":"no_change"}`. Aracın kendisi Hindsight'a yazmaz. Eklenti yalnız doğru MCP aracından, aynı projeye gelen `retained: true` ve dolu `document_id` yanıtını kayıt sayar. Metin, CLI çıktısı ve başarılı kanca çıkış kodu bu doğrulamayı sağlamaz.

**Eksik denetimler.** `experimental.idle` sırasında eksik varsa aynı ajana tek bir takip mesajı gönderilir. Bu adım model kullanımına ve araç çağrılarına yol açabilir. Eklenti kendiliğinden arama yapmaz, özet yazmaz veya başka ajan başlatmaz. Görevin sonlandırılmasını engellemez. OpenCode 2.6.7'de `idle` içinde `resume: false` bile ek bir model adımı başlatabildiğinden ikinci mesaj gönderilmez.

Oturum ve dizin başına son sonuç `${XDG_STATE_HOME:-$HOME/.local/state}/hindsight/usage-checks/` içinde kullanıcıya özel bir JSON dosyasındadır. Dosya adı `SHA-256(sessionID + NUL + directory)` ile belirlenir. `complete` tüm kontrollerin zamanında tamamlandığını, `late` aramanın geç yapıldığını, `incomplete` eksiğin sürdüğünü gösterir. Kayıt saat, durum, telafi göstergesi ve sabit karar kodları içerir. Girdi, çıktı, belge kimliği ve konuşma metni içermez.

**OpenChamber bildirimi.** [Uyumlu adaptör](../../hooks/agent-memory/OPERATIONS.md#kanca-sonuç-bildirimleri) ilgili mesaj için sonuç istediğinde eklenti aynı mesajla eşleşen geçici bir bildirim hazırlar. Arayüz güvenli bir başlık gösterebilsin diye yalnızca onaylanan son kaydın konu anahtarı bu bildirime eklenebilir. Örneğin `hook-result-notices` uygundur. Etiket küçük ASCII harfle başlamalı, tireyle ayrılmış en az iki sözcük içermeli ve 64 karakteri geçmemelidir. Biçim ve hassas içerik filtresini geçmeyen başlık atlanır. Paylaşım için verilen onay yalnız bu kayıtla sınırlıdır. Kalıcı denetim dosyası konu anahtarını saklamaz. Kanca bildirimini göstermek için ek model çağrısı yapılmaz.

**Doğrulama.** Depo kökünde `node --test plugins/hindsight-wrapper/tests/*.mjs` çalıştırın. Yerel adaptör ve OpenCode bulunan Linux makinesinde `node --test plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs` kaynakları; `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs --installed` kurulu kopyaları sınar. Test geçici bir kullanıcı dizininde gerçek OpenCode, adaptör, hatırlatıcı ve MCP sunucusunu çalıştırır. OpenChamber'ın istem iletimini test kodu üstlenir. Model ve bellek HTTP yanıtlarını yerel test sunucusu verir. Canlı bankaya yazılmaz.

Başlangıç sorununu ayrıca sınamak için `node --test-name-pattern='MCP: (slow-start|missing-mcp)$' plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs --notices` çalıştırın. `slow-start` MCP açılışını 2,6 saniye geciktirir ve telafi olmadan bir arama ile bir kayıt bekler. `missing-mcp` sunucuyu yapılandırmaz; tek telafiden sonra sonuç `incomplete` kalmalı ve konu gösterilmemelidir.

### Kullanıcı oturumunda otomatik başlatma (systemd)

Linux'ta `hindsight-session-memory.service` kullanıcı birimi tek yerel veri hizmetini yönetir. `default.target` ile kullanıcı girişinde otomatik açılır ve bilgisayarın her yeniden açılmasından sonra manuel başlatma gerektirmez. Mevcut kullanıcı için Linger kapalıysa ilk girişten önce hizmet başlamaz. Bu kurulum linger ayarını veya kullanıcı yetkisini değiştirmez.

Birim her başlangıçta aynı yerel başlatıcıya `--check-config` uygular. Kullanıcı yöneticisinden eski sağlayıcı ortamı devralınmaz, yerel `~/.config/hindsight/env` ve mevcut venv/ONNX önbelleği kullanılır. Gerçek foreground PID, özel no-LLM politika başlığı, veritabanı sağlık durumu ve PID eşleşmesi doğrulanır. Hizmet başka bir dinleyiciyi devralmaz. Başarısız açılış tekrarları sınırlıdır. Normal stop önce ana sürece SIGTERM iletilmesini sağlar. Sonra aynı hizmet cgroup'unda kalan yardımcı süreçlerin çıkışını süreli olarak bekler. PostgreSQL'e zorla SIGKILL göndermez.

Kurulum için var olan üç yerel dosyayı ve varsa kullanıcı birimini özel izinli bir klasöre yedekleyin. Çalışan manuel Hindsight örneğinin PID ve politika kimliğini kontrol ederek nazikçe durdurun. Ardından bu depodan aşağıdaki dosyaları kurun:

```bash
local_root="$HOME/.local/share/hindsight"
unit_dir="$HOME/.config/systemd/user"
install -d -m 700 "$local_root" "$unit_dir"
install -m 700 plugins/hindsight-wrapper/start-hindsight.example.sh "$local_root/start-hindsight.sh"
install -m 600 plugins/hindsight-wrapper/memory_api_session.py "$local_root/memory_api_session.py"
install -m 600 plugins/hindsight-wrapper/wait-hindsight.py "$local_root/wait-hindsight.py"
install -m 600 plugins/hindsight-wrapper/hindsight-session-memory.service "$unit_dir/"
"$local_root/start-hindsight.sh" --check-config
systemd-analyze --user verify "$unit_dir/hindsight-session-memory.service"
systemctl --user daemon-reload
systemctl --user enable --now hindsight-session-memory.service
```

Doğrulama ve rutin yeniden başlatma:

```bash
systemctl --user is-enabled hindsight-session-memory.service
systemctl --user is-active hindsight-session-memory.service
systemctl --user show hindsight-session-memory.service -p MainPID
curl --noproxy '*' -fsS -D - http://127.0.0.1:8888/session-memory/v1/status
# Gerekli olduğunda aynı güvenli birimi yeniden başlatın:
systemctl --user restart hindsight-session-memory.service
```

Durum yanıtındaki `x-hindsight-session-memory: no-llm-v1` ve `x-hindsight-session-pid` başlıklarını sağlık ve MainPID ile birlikte kontrol edin. Günlük `~/.local/state/hindsight/session-memory-systemd.log` yolunda 0600, klasör 0700 izinle tutulur. Açılış başarısızsa günlüğü kontrol edin, başka bir sunucuya veya modele geçiş yapmayın.

Otomatik açılışı geri almak için `systemctl --user disable --now hindsight-session-memory.service` kullanın, yedeklenmiş başlangıç/backend dosyalarını doğrulayarak geri getirin ve `systemctl --user daemon-reload` çalıştırın. Veritabanı ve MCP kayıtları korunur.

### Tüm projeler için yerel yönetim paneli

[Hindsight Control Plane](http://127.0.0.1:9999/dashboard) yerel proje bankalarını listeler. Projeyi seçip **Documents** bölümünde tarihli taramaları ve konu notlarını açabilirsiniz. Belgenin **General** sekmesinde düzenlenmiş metin, **Memories** ve **Chunks** sekmelerinde geçmişten gelen arama kayıtları ve kaynak parçaları bulunur.

Taşınan bankaların panel adı ve bağlantısı Hindsight'ın birincil takma adıdır. Eski fiziksel banka kimliği ve proje yolundan hesaplanan adres aynı bankaya gider. Geçmişteki LLM günlükleri panelden okunamaz. Belge veya işlem kartının yetkili günlük isteği, motorun günlük yoluna iletilmeden boş liste alır. Bu liste geçmişte hiç model çağrısı yapılmadığı anlamına gelmez.

Panel hizmeti ve tarayıcı açılışı ayrı yönetilir.

- `hindsight-control-plane.service` kullanıcı girişinde veri hizmetinden sonra başlar. Hazırlık kontrolü gerçek banka listesini bekler. Panel yalnızca yerel makinede 9999 portunu dinler. Tarayıcı için ayrıca parola sorulmaz. Bu bilgisayarda yerel porta erişebilen diğer uygulamalar da paneli okuyabilir.
- `~/.config/autostart/hindsight-panel.desktop` masaüstü oturumu açıldığında hizmeti bekler ve varsayılan tarayıcıda paneli açar. Hizmet yeniden başlatılırsa ikinci bir sekme açılmaz. Sadece sekmenin otomatik açılmasını kapatmak için masaüstünün otomatik başlatma ayarındaki Hindsight kaydını devre dışı bırakın.
- Panel sunucusu, kullanıcıya özel `~/.config/hindsight/control-plane.key` ile yalnızca okuma istekleri yapar. Bu anahtarı kaynak koduna, günlüklere veya MCP ayarına eklemeyin. Anahtarsız istekler genel banka listesini alamaz. Kayıt değiştirme, silme, model çağırma, yapılandırma ve dışa aktarma işlemleri panel üzerinden kapalıdır. Ajanların `recall` ve `retain` erişimi kendi proje kapsamıyla sınırlıdır.

Kurulum, Linux kullanıcı hizmeti bölümünde kurulan veri hizmetini, Node.js'i ve yerelde mevcut, API ile eşleşen `@vectorize-io/hindsight-control-plane` paketini kullanır. Aşağıdaki örnekte `CP_PACKAGE` paket kökünü gösterir. Mevcut kurulumda değiştirilecek dosyaları önce özel bir klasöre yedekleyin. Boş hedefe kurulum için paket kökündeki `standalone` klasörünü `~/.local/share/hindsight/control-plane` olarak kopyalayın. Test edilen paket sürümü 1.3.2'dir.

```bash
umask 077
root="$HOME/.local/share/hindsight"
src=plugins/hindsight-wrapper
install -d -m700 "$HOME/.config/hindsight" "$HOME/.config/autostart" "$HOME/.config/systemd/user"
test -d "$root/control-plane" || cp -a "$CP_PACKAGE/standalone" "$root/control-plane"
test -f "$HOME/.config/hindsight/control-plane.key" || python3 -I -c 'import secrets,pathlib; (pathlib.Path.home()/".config/hindsight/control-plane.key").open("x").write(secrets.token_hex(32))'
install -m600 "$src"/{session-panel.mjs,open-hindsight-panel.py,memory_api_session.py} "$root/"
install -m600 "$src/hindsight-control-plane.service" "$HOME/.config/systemd/user/"
sed "s|@ROOT@|$root|g" "$src/hindsight-panel.desktop" > "$HOME/.config/autostart/hindsight-panel.desktop"
systemctl --user daemon-reload
systemctl --user restart hindsight-session-memory.service
systemctl --user enable --now hindsight-control-plane.service
```

Doğrulama için `systemctl --user is-active hindsight-control-plane.service` ve `python3 -I -B "$root/open-hindsight-panel.py" --wait-ready` çalıştırın. Geri almak için masaüstü otomatik açılışını devre dışı bırakın, `systemctl --user disable --now hindsight-control-plane.service` çalıştırın. Özel panel anahtarını kullanıcı yapılandırma dizininden yedek konumuna taşıyıp veri hizmetini yeniden başlatmak panel okuma yolunu da kapatır. Bellekler korunur.

### Geri alma ve hizmet geçişi

Codex dosya geçişinden önce mevcut hook, MCP kaydı ve bütün yerel yapılandırmanın izinlerini koruyan yedek oluşturun. Yedekten geri yüklemeden önce mevcut config üzerinde başka düzenleme olup olmadığını kontrol edin. Yalnız Hindsight MCP ayarı ile Hindsight hook hedefini önceki değerlerine getirerek diğer düzenlemeleri koruyun.

Hizmet geçişi ayrı bir işlemdir. Çalışan hizmeti, bekleyen işlemleri, veritabanı yolunu ve yerel ONNX önbelleğini doğrulayın. Başlatıcı `--check-config` kipinin başarılı olmasını sağlayın. Eski süreç kontrollü biçimde kapanınca yeni başlatıcıyla aynı yerel veritabanını açın. Yeni özel sağlık uç noktasını doğrulayın. Başlatma başarısızsa yeni süreci durdurun ve önceki başlatıcı/hizmet yapılandırmasını geri yükleyin. Önceki LLM sağlayıcılı hizmeti geri açmak ayrı bir bilinçli karardır; yeni MCP bunu güvenli yazım için doğrulanmış yerel hizmet olarak kabul etmez.

## Açık ajan kullanımı

Görev başında ajan, ilgili geçmişi `hindsight_recall` ile arar ve bulduklarını güncel kaynaklarla karşılaştırır. Aynı görevin devamında yeni bir ihtiyaç yoksa aramayı tekrarlamaz. Görevi bitirmeden önce yaptığı değişiklikten etkilenen belgeleri kontrol eder ve eskiyen bilgileri görev kapsamında düzeltir.

Yeni veya değişen kalıcı bir karar ya da doğrulanmış bulgu varsa ajan `hindsight_retain` ile kısa bir özet kaydeder. Başarılı yanıt `retained: true` ve `document_id` içerir. Kanca çalışmış olsa bile bu yanıt olmadan kayıt doğrulanamaz. Belgeleri güncelleme sorumluluğu ajandadır.

MCP araçlarının girdileri:

- `hindsight_retain` — `project_dir`, `key`, `summary`. Yalnız gerçekten kalıcı, doğrulanmış bilgiyi kısa özet olarak yazın. Kimlik bilgisi, sır, ham çıktı, transkript ve özel veri eklemeyin.
- `hindsight_recall` — `project_dir`, `query`. Mevcut projede ilgili karar ve bulguları arayın. Gerekirse aşağıdaki eski banka seçeneğini kullanın.

Belleği kapatmak için `no_memory: true` taşıyan hook olayları bağlam hatırlatması almaz. Açık araç çağrısında aynı alan veya `HINDSIGHT_NO_MEMORY=1` erişimi reddeder; MCP protokolünün oturum başına hook metadata'sı taşımadığı istemcilerde ajan mevcut oturum tercihini gözetir.

Komut satırında aynı girişler stdin üzerinden verilir:

```bash
printf '%s\n' '{"project_dir":"/absolute/approved/projects/project-a","key":"build-test","summary":"Test/kalite: Derleme testi temiz çalışma dizininde geçti."}' |
  node plugins/hindsight-wrapper/memory-cli.mjs retain

printf '%s\n' '{"project_dir":"/absolute/approved/projects/project-a","query":"build-test"}' |
  node plugins/hindsight-wrapper/memory-cli.mjs recall
```

İstemcinin banka adresi doğrulanmış gerçek proje yolunun SHA-256 özetiyle belirlenir. Bağlı Git worktree'leri aynı bankayı kullanır. Aynı adlı ayrı projeler farklı bankalara sahiptir. Sunucu, biçimlendirmeden önce banka, konu ve gelen içerikten hesaplanan aktarım kimliğini doğrular. MCP ve CLI, başarılı eşzamanlı yazımdan sonra sunucunun döndürdüğü belge kimliğini gösterir.

### Hindsight kayıt düzeni

Proje taramasında `key` alanına `project-scan` yazın. Yerel hizmet belgeyi `project-scan-YYYY-MM-DD-proje-adı` adıyla kaydeder. Tarih yerel sunucudan, proje adı doğrulanmış kökten gelir. Aynı gün ve aynı içerik aynı belgeye gider. Gün içinde içerik değişirse yeni belge adına içerikten türetilen bir ek gelir. Önceki sürüm korunur. Geçmiş tarihli bir tarama için tarih ve proje adıyla birlikte tam anahtar da verilebilir.

Taramanın `summary` alanında aşağıdaki sekiz başlığı kullanın. Her bölümü tek satırda, somut ve doğrulanmış bilgilerle doldurun. Sunucu ilk satır olarak `Proje: <ad> — kök: .` ekler. Kişisel dizinleri kaydetmeden dosyaları bu köke göre belirtin. Aşağıdaki tablo, bölüm içeriklerini seçmek için bir rehberdir.

| Sıra | Bölüm | İçerik |
|---|---|---|
| 1 | Amaç | Projenin çözdüğü sorun ve kullanıcıya sağladığı sonuç |
| 2 | Mimari | Ana bileşenler, sorumlulukları ve veri akışı |
| 3 | Giriş noktaları | Başlatıcılar, ilgili dosyalar ve çağrılan işlemler |
| 4 | Çalıştırma | Gerekli ortam ve geçerli komutlar |
| 5 | Test/kalite | Uygulanan kontroller, sonuçları ve kanıt yolları |
| 6 | Önemli kararlar | Onaylanan tercih, gerekçesi ve etkisi |
| 7 | Açık işler/riskler | Doğrulanmamış noktalar ve kalan işler |
| 8 | Tuzaklar | Tekrarlanabilecek hatalar ve bunlardan kaçınma yolu |

Eksik, boş, yinelenen veya tanınmayan bölümler için sunucu taramayı yazmadan hata döndürür. Bilinmeyen noktaları açıkça belirtin. Tek karar veya bulgu için konuya özgü sabit bir anahtar ve yalnızca ilgili bölümleri kullanın. Bu notlar proje ve konu bilgisiyle `project-note-…` olarak saklanır. Önceki istemcilerin düz metin özeti `Bulgu` alanına alınır. Geçmiş kayıtların dönüştürülmesi ayrıca yürütülen, yedekli bir geçiştir.

### Tek proje bankası ve geçmiş kayıtlar

Sunucunun özel ortam dosyasında `HINDSIGHT_PROJECT_COLLECTION` proje koleksiyonunun mutlak kökünü belirtir. Kök, onaylı dizinler içinde kalmalıdır. Bu ayar erişim alanını genişletmez. İstemci tarafından gönderilen adres ve içerik doğrulandıktan sonra sunucu doğru bankayı çözer. Git dışı alt dizinler koleksiyonun ilk proje klasörüne bağlanır. İç içe bağımsız Git depoları ayrı kalır. Örneğin `ana/alt` içindeki bağımsız proje `ana.alt` adıyla görünür. Bağlı çalışma dizinlerinin ortak Git kökü esas alınır.

Taşınan projelerde normal `hindsight_recall` geçmişi ve yeni notları birlikte arar. Önceki istemciler aynı adresle çalışabilir. Aynı belgenin birebir tekrarı mevcut kimliği döndürür ve geçmiş parçaları yeniden oluşturmaz. Henüz eşlenmemiş eski bankalara yalnızca her iki uçta doğrulanmış `HINDSIGHT_LEGACY_PROJECTS` eşlemesi ve `legacy: true` ile eski ad üzerinden okuma yapılabilir. Kanca otomatik tarama, birleştirme veya silme yapmaz.

[Geçiş aracı](project_layout.py) yerel Hindsight 1.3.2 ve PostgreSQL düzenine özeldir. İlk işlemi tekrar çalıştırmak yeni bir temizlik planı oluşturmaz. Araç, doğrulanmış geçişi denetleyip değişiklik yapmadan döner.

1. Kullanıcıya özel bir dizine tam `pg_dump -Fc` yedeği alın. Sunucuyla eşleşen araçları kullanarak ayrı bir yerel prova veritabanına `pg_restore --single-transaction --exit-on-error` uygulayın. Belge ve bellek içeriklerini, bağlantıları ve proje sahipliğini karşılaştırın.
2. Özel JSON planındaki `root` koleksiyon dizini, `inventory` gözlenen banka kimliklerinin tamamı, `projects` eski banka kimliğinden doğrulanmış göreli proje yoluna eşlemedir. `retire` yalnız ayrıca doğrulanmış kayıp dizin adlarını ve varsa tek kullanımlık doğrulama bankasını içerir. `trial` adı `hindsight_layout_check_` ile başlar. `snapshot`, araçta hesaplanan sıralı kaynak belge özetidir. Bu planı ve dökümleri Git dışında saklayın.
3. Yerel Hindsight Python ortamında `PGHOST=127.0.0.1` ile hedefi açıkça seçin. Araç SQL değişikliklerinden önce yerel pg0 veri dizinini, 5432 bağlantı noktasını, `hindsight` rolünü ve veritabanı adını doğrular. `python -B project_layout.py PLAN` işlemi geri alır. `--apply` önce yalnız prova kopyasında çalıştırılır. Prova imzası hem planı hem iki Python kaynağını kapsar. Aynı kaydı iki kez gönderme, arama, panel ve proje ayrımı kontrollerini prova kopyasında tamamlayın.
4. Geçiş sırasında ajan erişimini geçici olarak durdurun. Canlı verinin değişmediğini doğrulayın, güncel ikinci bir yedek alın ve doğrulanmış planı uygulayın. Sunucu ayarını kalıcılaştırıp hizmeti yeniden başlatın. Değişiklikler tek veritabanı işleminde tamamlanır. Kimlik çakışmasında veya ilişki kaybında işlem iptal edilir.
5. `project_archive.documents` korunan belgelerin kaynak metnini ve üstverisini içerir. `project_archive.mapping` eski banka ve belge kimliğini yeni kayıtla eşler. Kaynak parçaları ve vektörler geçmiş bilgiyi aramaya devam eder. Sohbetler için konu dizini oluşturulur. Dizin terimleri bir testin çalıştırıldığını veya bir kararın alındığını kanıtlamaz. Kaldırılan bankalar tam yedekte bulunur.

Özgün belgeyi yalnız yerel yetkili bağlantıyla, parametreli sorguyla okuyabilirsiniz.

```sql
SELECT d.original_text
FROM project_archive.mapping AS m
JOIN project_archive.documents AS d ON (d.bank_id,d.id)=(m.old_bank,m.old_id)
JOIN public.bank_aliases AS a ON a.bank_id=m.new_bank AND a.is_primary
WHERE a.alias=$1 AND m.new_id=$2;
```

Geri alma için önce yeni yazımları durdurup mevcut durumu ayrıca yedekleyin. Önceki dökümü ayrı veritabanında açın ve değişen kayıtları karşılaştırın. Geçişten sonra eklenen bilgileri koruyarak önceki hizmet dosyalarıyla tutarlı duruma dönün. Çalışan veritabanının üzerine doğrudan geri yükleme yapmayın.

### Coding projelerini otomatik kaydetme

Eşitleyici, koleksiyonun mutlak yolunu `~/.config/hindsight/env` içindeki `HINDSIGHT_PROJECT_COLLECTION` ayarından okur. Bu yol izinli dizinler arasında bulunmalıdır. `coding-project-sync.path` örneğindeki `PathChanged=%h/projects` satırını kurulumdan önce aynı dizine ayarlayın. Bu birim klasör değişince tek seferlik yerel eşitlemeyi başlatır. `coding-project-sync.timer` kullanıcı oturumu açıldığında ve her çalışmanın bitiminden yaklaşık iki dakika sonra yeniden kontrol eder. Böylece iç depolar, sonradan dolan klasörler ve geçici hizmet kesintileri de kapsanır.

- Bağımsız Git kökleri ve görünür dosya içeren üst düzey proje klasörleri kaydedilir. Boş klasörler ilk dosyayı veya Git başlangıcını bekler. Gizli yollar, simgesel bağlantılar, bağlı çalışma dizinleri, alt modül gitfile girdileri ve yaygın bağımlılık veya derleme dizinleri atlanır.
- Üst düzey bir klasörde boş bir `.git` dizini varsa eşitleyici klasörün Git dışı kaydını yalnız etkin kayıt, tam yol ve fiziksel dizin kimliği eşleştiğinde korur. Böylece diğer projelerin taraması sürebilir. Tanınmayan boş dizinler ve yarım kalmış depolar için eşitleme durur. Eşitleyici `.git` içeriğini değiştirmez.
- Hindsight için yerel hizmetin modelsiz çalışma işareti ve izinli koleksiyon kontrol edilir. Kurulu Hindsight motoru yerel PostgreSQL'de boş banka ve indeksler oluşturur. Proje yolu, mevcut bankaların takma adlarıyla birlikte değerlendirilir. İç deponun adında üst dizinler de bulunur.
- Agent Memory için yeni projeler `projects add` ile etkinleştirilir. Mevcut devre dışı kayıtlar kapalı kalır. Bir klasör sonradan Git deposu olursa `alias add` aynı UUID'yi korur. Codebase Memory mevcut kökleri tam yoldan tanır ve eksik kod indeksini yerel ikiliyle oluşturur.
- Eşitleme hiçbir belge, not veya oturum kaydı üretmez. Projede çalışan ajanlar doğruladıkları bilgileri `hindsight_retain` ve Agent Memory `remember` ile günceller. İlk kapsamlı incelemede eksikse `project-scan` oluşturulur. Kodun kapsamını kontrol eden ajan gerektiğinde mevcut grafiği yeniler.
- Eşitleme dosya kilidiyle tek işlem halinde çalışır. `~/.local/state/coding-project-sync/registry.json` klasörlerin inode numarasını ve nanosaniyeli oluşturulma zamanını bellek kimlikleriyle eşler. Klasörlerin içine işaret dosyası yazılmaz.

**Ad değişikliği.** Aynı klasör yeni adla bulunursa Hindsight'ın fiziksel bankası ve Agent Memory UUID'si korunur. Yeni ad ve yol atanır. Eski belgelerin kaynak metni ve belge kimliği değiştirilmez. Codebase Memory grafiği yeni kökten üretilir ve varsa mimari karar metni doğrulanarak geri yüklenir.

**Silme ve geri dönüş.** İlk kayıp taramasından en az 120 saniye sonra, başka bir başarılı taramada da klasör yoksa proje arşivlenir. Erişim hatası, eksik tarama veya koleksiyon kimliğinin değişmesi arşivlemeyi durdurur. Hindsight bankası panel listesinden ve Agent Memory projesi etkin listeden çıkar. Geçmiş kayıtlar kendi veritabanlarında kalır. Eski indeks ancak SQLite anlık kopyası ve varsa karar dosyası doğrulandıktan sonra yerel Codebase Memory aracından kaldırılır. Kopyalar `~/.local/state/coding-project-sync/archives/` altında tutulur. Bunlar proje kaynak dosyalarının yedeği değildir.

Aynı klasör geri geldiğinde önceki kimliklere ve önceki Agent Memory izin durumuna bağlanır. Aynı adı taşıyan yeni klasör, yeniden klonlanan depo veya kopyalama yoluyla taşınan klasör farklı kimlik alır. Ad benzerliğiyle arşivler birleştirilmez. Bir kesinti olursa kaydedilmiş işlem aşaması sonraki turda yeniden denenir. `registry.json` ve arşivler birlikte korunmalıdır.

Bu kurulum mevcut yerel Hindsight 1.3.2, pg0, Agent Memory ve Codebase Memory kurulumunu kullanır. `memory_api_session.py` ve `instructions.mjs` kurulumunun aynı sürüme ait olduğunu doğrulayın. Eşitleme betiğini ve birimleri kurmadan önce mevcut dosyaları ve bellekleri yerel olarak yedekleyin. Depo kökünden çalıştırın.

```bash
src=plugins/hindsight-wrapper
base="$HOME/.local/share/hindsight"
install -m 600 "$src"/{project_sync,project_lifecycle,memory_api_session}.py "$base/"
install -m 600 hooks/agent-memory/src/agent_memory/store.py "$HOME/.codex/codex-agent-memory/src/agent_memory/"
install -m 600 "$src"/{instructions,codex-hook}.mjs "$base/session-memory/"
install -m 600 "$src"/coding-project-sync.{service,path,timer} "$HOME/.config/systemd/user/"
systemctl --user restart hindsight-session-memory.service
if ! test -f "$HOME/.local/state/coding-project-sync/registry.json"; then
  "$base/venv/bin/python" -IB "$base/project_sync.py" --initialize --apply || exit 1
fi
systemctl --user daemon-reload
systemctl --user enable --now coding-project-sync.path coding-project-sync.timer
systemctl --user start coding-project-sync.service
journalctl --user -u coding-project-sync.service -n 8 -o cat
```

Yönetilen koleksiyon için kayıt defteri zorunludur. Eşitleyici ilk kurulumda veya mevcut geçerli kayıtla ilk uygulamada Agent Memory veri dizinine `managed-collection.json` yazar. Bu dosyayı, kayıt defterini ve arşivleri birlikte yedekleyin. Kayıt defteri eksikse Hindsight proje istekleri ve işaretli koleksiyonun Agent Memory okumaları durur. Yeniden başlatmak için eski defteri doğrulanmış yedekten kurtarın. Kayıt kaybında yeni bir envanter oluşturarak eski dizin sahiplerini tahmin etmeyin.

İlk kurulumda `--initialize` üç sistemde bire bir eşleşen mevcut projeleri devralır. Kayıt defteri mevcutsa üzerine yazmaz. `--apply` verilmezse `project_sync.py` yalnızca bekleyen işlemleri sayar. Otomatik eşitlemeyi durdurmak için `systemctl --user disable --now coding-project-sync.path coding-project-sync.timer` çalıştırın. Varsa süren işlemin tamamlanmasını bekleyin. Bellek verileri korunur.

## Hizmet doğrulaması

```bash
curl --noproxy '*' -fsS -D - http://127.0.0.1:8888/session-memory/v1/status
```

Yanıt hem sağlıklı veritabanı durumunu hem `x-hindsight-session-memory: no-llm-v1` başlığını içermelidir. CLI/MCP bu özel uç noktayı işlemlerden önce kontrol eder ve yalnızca aynı doğrulanmış özel yolları kullanır. Eski sağlıklı upstream hizmeti, bu kanıt olmadan kabul edilmez. Kanca ve normal sohbet bu durumda devam edebilir.

Yerleşik örnek kontrolleri:

```bash
node --test plugins/hindsight-wrapper/tests/session-memory.test.mjs
python3 -B -m unittest discover -s plugins/hindsight-wrapper/tests -p 'test_*.py' -v
bash -n plugins/hindsight-wrapper/start-hindsight.example.sh
```

Tarihsel `memory_api_failover.example.py` ve testleri eski API failover davranışının kaydı olarak korunur. Yeni başlatıcı bu dosyayı çağırmaz.
