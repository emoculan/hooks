# question-gate

Codex içindeki asenkron soru kartı (`request_user_input_async`) akışı için `Stop` ve `UserPromptSubmit` kanca kapısı.

## Ne işe yarar?

Codex'te asenkron soru kartı açıldığında ajan turu kendiliğinden bloklanmaz; ajan kullanıcı yanıtını beklemeden turu kapatıp devam edebilir. `question-gate` bunu önler:

1. Ajan soru kartını açmadan hemen önce `question_gate.py ask --summary "<kısa soru>"` komutunu çalıştırır. Kayıt `$CODEX_HOME/hooks/question-gate/sessions/<sha256>.json` dosyasına yalnızca ilgili `CODEX_THREAD_ID` sohbeti için yazılır.
2. Kullanıcı henüz yanıt vermeden ajan turu bitirmeye çalışırsa `Stop` kancası (`question_gate.py stop`) ilk kapanışta `{"decision": "block", ...}` döndürerek turu durdurur. Sonsuz döngü oluşmaması için ikinci denemede uyarı (`systemMessage`) verip turu serbest bırakır.
3. Kullanıcı aynı sohbette yanıt yazdığında `UserPromptSubmit` kancası (`question_gate.py clear`) bekleyen kaydı otomatik siler.

> **OpenChamber notu:** OpenChamber'ın yerleşik soru/onay kartları zaten tur içinde yanıtı beklediği için `question-gate` yalnızca **Codex** oturumları için gereklidir.

## Kurulum (Codex)

`~/.codex/config.toml` içine ekleyin:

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

Ardından Codex'te **Settings → Hooks** (veya `/hooks`) üzerinden güven onayı verin.

## CLI alt komutları

```bash
# Bekleyen soru kaydı aç (CODEX_THREAD_ID ortam değişkeni gerekir)
CODEX_THREAD_ID=test-oturum python3 -S hooks/question-gate/question_gate.py ask --summary "Migration uygulansın mı?"

# Durumu kontrol et
CODEX_THREAD_ID=test-oturum python3 -S hooks/question-gate/question_gate.py status

# Stop kancasını elle sına
printf '{"session_id":"test-oturum"}' | python3 -S hooks/question-gate/question_gate.py stop

# UserPromptSubmit temizliğini elle sına
printf '{"session_id":"test-oturum"}' | python3 -S hooks/question-gate/question_gate.py clear
```
