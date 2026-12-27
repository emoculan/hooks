# Codex soru kartları

Codex normal ve Plan modlarında önce `request_user_input_async` kullanır. Kart açıkken ajan yanıttan bağımsız işleri sürdürebilir. Kartın tamamı yanıtlanana kadar `Stop` turun kapanmasını engeller. Ret de geçerli bir yanıttır. Kullanıcının izin verdiği kapsamı ajan ayrıca değerlendirir.

## Kurulum

Python 3.11 veya daha yenisini kullanın. Aşağıdaki iki kancayı Codex yapılandırmanıza birer kez ekleyin. `<HOOKS_REPO>` yerine bu deponun tam yolunu yazın. Yerel bir kopya kullanıyorsanız iki komut ve ajan yönergesi aynı betiği göstermelidir. Mevcut `clear` ve `stop` komutları güncellenmiş betikle çalışır.

```toml
[[hooks.UserPromptSubmit]]
[[hooks.UserPromptSubmit.hooks]]
type = "command"
command = "'/usr/bin/env' 'python3' -S '<HOOKS_REPO>/hooks/question-gate/question_gate.py' clear"
timeout = 3

[[hooks.Stop]]
[[hooks.Stop.hooks]]
type = "command"
command = "'/usr/bin/env' 'python3' -S '<HOOKS_REPO>/hooks/question-gate/question_gate.py' stop"
timeout = 5
```

Yeni veya değişmiş kancaları Codex içinde **Settings → Hooks** ya da `/hooks` ile gözden geçirin. Yukarıdaki süreler kanca işlemlerini sınırlar. Kartın bekleme süresi sınırsızdır.

## Ajan yönergesi

Aşağıdaki kuralları genel `AGENTS.md` dosyanıza ekleyin. Kanca soru aracını seçmez. Ajan, kartı açmadan hemen önce kaydı oluşturur.

1. Normal ve Plan modlarında önce `request_user_input_async` kullan. Araç kullanılamıyorsa veya üst düzey bir talimat gerektiriyorsa `request_user_input` kullan.
2. Kartı göndermeden hemen önce `python3 -S <HOOKS_REPO>/hooks/question-gate/question_gate.py ask --summary "<kısa özet>" --question "<tam soru>"` çalıştır. Bir ila üç soru için `--question` seçeneğini ekrandaki sırayla tekrarla. Özet ve sorulara sır yazma. Dönen `card_id` değerini sakla. Bekleyen kartın üzerine yeni kart açma.
3. Kart açıkken bağımsız işleri sürdür. Yanıta bağlı adımları beklet. Başka iş kalmayınca `clock.sleep` ile yeni girdiyi bekle. Gerekirse beklemeyi sürdür. Süre dolması, `accepted: true`, boş sonuç ve konuyla ilgisiz bir mesaj kartı yanıtlamaz. Turu kapatma, soruyu ve uyarıyı tekrarlama.
4. Yanıt gelince aynı betiğin `status` komutunu çalıştır. `pending` değeri `false` olduğunda kullanıcının yanıtını uygula. Bekleme sürüyorsa aynı sohbetin kaydını ve soruların eşleşmesini kontrol et. Açık bir ret işlemi durdurur.
5. Yalnız kartın açılamadığı kesinleşirse `cancel --card-id <id> --reason tool-failed` kullan. Kullanıcı talebi açıkça geri çekerse `cancel --card-id <id> --reason user-cancelled` kullan. İptal hiçbir işleme izin vermez.

## Yanıtın tanınması

- Kayıt `CODEX_THREAD_ID` ile sohbet bazında tutulur. Kancalar aynı kimliği `session_id` üzerinden bulur. Her yanıtsız `Stop`, `stop_hook_active` açıkken de `decision=block` döndürür. Yanıt işlenince sonraki `Stop` çağrıları sessizdir.
- `UserPromptSubmit` için çalışan `clear`, eşleşen kart yanıtını işler. `status` ve `stop` aynı sohbetin yerel oturum kaydını kontrol eder. Böylece yeni bir kullanıcı mesajı üretilmeden gelen yanıt da algılanır.
- Eşzamansız kartta araç çağrısı ve `send_user_message_question_reply` içindeki çağrı kimliği, sıra numaraları, başlıklar ve dolu yanıtlar eşleşmelidir. Yerleşik kartta aynı turdaki `verified_answer` kaydı kontrol edilir. Bu olay biçimleri istemci sürümüne bağlıdır. Yerel oturum kaydı olmayan bir istemcide kanca yalnız kendisine ulaşan yapılandırılmış kart yanıtını doğrulayabilir.
- Varsayılan dizin `~/.codex/hooks/question-gate/sessions/` olup `CODEX_HOME` tanımlıysa onun altındadır. Kısa özet düz metin olarak tutulur. Kanca yanıt metnini kendi durum dosyalarına kopyalamaz. Eski `--expires-minutes` seçeneği uyumluluk için kabul edilir ve kaydı düşürmez.
- OpenChamber kendi kartıyla yanıt bekler. Oradaki `Stop` yalnızca gözlem yapar. Codex için yukarıdaki engelleme akışını kullanın.

## Test

Depo kökünden çalıştırın. Testler geçici bir `CODEX_HOME` içinde yerleşik ve eşzamansız kartları, tekrar gelen yanıtları, eksik yanıtları, iptali ve eşzamanlı kapanışları sınar. Gerçek kart açmaz.

```bash
python3 -B -m unittest discover -s hooks/question-gate -p 'test_*.py' -v
```
