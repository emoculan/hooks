# Hooks ve OpenChamber: Türkçe sonuç kartları

29 Aralık 2026 · Doğrulama · `hooks-openchamber-joint` · Hooks `feat/hindsight-checks` · `c602f963ad93902819af75273792cda3e64fe500`

**Sonuç:** [Hindsight başlangıç düzeltmesi](../20261229-startup/manifest.md), OpenChamber'ın teslim ettiği sürümle ortak testi geçti. Türkçe sonuç ilk kapanış kartına geldi. Yenilemeden sonra tek kart kaldı. İkinci mesajda ilk sonuç bir kez geçmişe taşındı. [Kayıt gerekmeyen görev](live-stop.png), [onaylı test kaydı](saved-stop.png) ve [390 piksel mobil görünüm](mobile-stop.png) görsel olarak incelendi.

## Test girdileri ve sınırlar

- Test edilen OpenChamber girdisi: `2c8f3119fa2724878dadcc2e99002e2da88c91de` üzerine `openchamber-2c8f3119fa.patch`, SHA-256 `a0822613da02ba6cf929767d22093742b577fd1c85efce309c799cff26ec0cb7`. Yama yalnız Git bağlantısı olmayan geçici bir kopyaya uygulandı. Teslim anındaki çalışma ağacıyla 14.431 kaynak dosyası ve çalıştırma izinleri eşleşti. [Girdiler ve sürümler](source.log).
- [Adaptör hazırlayıcı](../../../../hooks/agent-memory/install/prepare-openchamber-hook-outcomes.py) ile ayrı dizine `--output` kullanıldı. V1 adaptörünün SHA-256 değeri `a3120a48fa17cc4e120ef9b6ece0e488fa77a0755ab7692ec112410ed293f6af`, `model-context.js` dosyasınınki `d42b3aefce4d4969498e11cfb37f9b629072f7119df6dbaa9838c201db0864ff`. Eski `lifecycle-adapter.patch` eklenmedi.
- Her çalıştırma kendi kullanıcı dizini, geçici dosyaları, tarayıcı profili ve yalnız yerel ağ arayüzüyle yürütüldü. Model yanıtları ve başarılı kayıt onayı yerel test sunucusundan geldi. Deneme verisi gerçek bellek bankasına gönderilmedi. Testten sonra kurulu 10 dosyanın içerik özetleri başlangıç değerleriyle eşleşti.
- Bu kayıt belirli bir yama ve üretici çiftini kapsar. OpenChamber ajanının genel web paketinde bildirdiği 23 `server/lib/spaces` hatası bu testin dışında kaldı. O paketin tamamı, yerel masaüstü uygulaması ve canlı kurulum burada sınanmadı.

## Kontroller

| Kontrol | Gözlem | Kanıt |
|---|---|---|
| SDK, hesap çekirdeği ve web derlemesi | Çıkış 0; paketli OpenCode 2.6.7. Derleme uyarıları kayıtta. | [Derleme özeti](build.log) |
| `node --test plugins/hindsight-wrapper/tests/*.mjs` | 44/44, çıkış 0 | [Hindsight](hindsight.log) |
| `node plugins/hindsight-wrapper/tests/integration/opencode-checks.mjs --notices` | Ayrı OpenCode 2.7.0 sürecinde 10/10, çıkış 0 | [Konak](host.log) |
| [Adaptör kontrolü](../../../../hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py) ve derlenmiş `readHookResultNotice` | 13 grup; 16 olay/bileşen çifti, 70/70 eşleşme. Altı uyarı ve üç engellemede başarı bildirimi yok. Çıkış 0. | [Sözleşme](contract.log) |
| `node docs/evidence/opencode-hooks/result-integration/live.mjs` | Paketli OpenCode, Türkçe web ve mobil kartlar; çıkış 0 | [Tarayıcı](cards.log) |
| Aynı tarayıcı testi, eşzamanlı iki bağımsız ortam, 2,6 saniyelik MCP gecikmesi | İkisi de çıkış 0. Her iki çalıştırmada üçer PNG özgün ölçümle bayt bayt aynı. | [Süreler ve görsel özetleri](delay.log) |

İlk görevde test sağlayıcısı denetimi bilerek eksik bıraktı. Aynı kullanıcı mesajı için `published`, `checking`, `usage` görüldü. Tek telafinin ardından özel rapor ve kart geç arama, güncel belgeler ve `no_change` bildirdi. İkinci görevde yeni mesaj kimliğiyle bir arama ve bir doğrulanmış test kaydı gerçekleşti. İki görevde toplam yedi model adımı vardı. Bildirim model girdisine veya bekleyen mesajlara eklenmedi; ham komut, bellek özeti ve araç çıktısı karta taşınmadı. Teknik ayrıntılar kapalı başladı. Mobil kart dokunmayla açıldı ve yatay taşma olmadı.

## Tekrarlama

OpenChamber teslimindeki `docs/evidence/opencode-hooks/result-integration/manifest.md` yönergesini özel bir test kopyasında kullanın. `RESULT_FIXTURE_ROOT/producer` dizinine bu rapordaki Hooks sürümünü aktarın. Gerçek yardımcıların hata yollarını da sınamak için `hooks/agent-memory/src/agent_memory` dizinini ekleyin. Python denetimine `--adapter`, `--agent-source` ve `--hindsight-source` ile yalnız bu kopyaları verin. Sözleşme denetiminde başarılı sonuçlardan yalnız olay adı ve `hookSpecificOutput.notice` alanını okuyucuya aktarın; özel alanların silindiğini ve yanlış olay/sürümün reddedildiğini denetleyin.

Gecikme için her özel ortamda yalnız testte çalışan [MCP giriş dosyasının](../../../../plugins/hindsight-wrapper/mcp-server.mjs) başına 2600 ms bekleme ekleyip gerçekleşen süreyi ölçün. Her ortamın `frames/` dizinini ayrı tutun. Bu ölçüm süreç başlangıçlarını kapsar; kullanıcı mesajının toplam bekleme süresini ölçmez.
