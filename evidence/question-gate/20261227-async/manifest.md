# Eşzamansız kartların doğrulanması

27 Aralık 2026 · Test ve inceleme · Codex soru kartı · Geçti

[Betik](../../../hooks/question-gate/question_gate.py) 155–291. satırlarda yanıtı eşleştiriyor, 300–353. satırlarda bekleyen kaydı yönetiyor. [Ek testler](../../../hooks/question-gate/test_question_gate_async.py) ve [kullanım yönergesi](../../../hooks/question-gate/README.md) aynı komutları kullanıyor. [Ayrıntılı sonuçlar](tests.log) kullanıcı mesajlarını, yanıtlarını ve oturum kimliklerini içermez.

| Kontrol | Sonuç | Çıkış |
| --- | --- | --- |
| Değişiklikten önceki betikle 16 ek test | 14 başarısız, 2 başarılı | 1 |
| Güncel depo betiğiyle tüm kart testleri | 26 geçti | 0 |
| Aynı testlerle kurulu betik | 26 geçti, kopyalar özdeş | 0 |
| Yerel ayarlar, örnek TOML ve README komutları | Üçünde de yanıt öncesi engelleme ve yanıt sonrası sessiz kapanış | 0 |
| Önceki bir oturumda gözlenmiş yanıtları bellekte yeniden oynatma | 3 yerleşik ve 2 eşzamansız kart her iki kopyada da tanındı | 0 |
| Ayrı çalışma dizininde depo kontrolleri | 125 birim testi, 9 adaptör kontrolü ve sözdizimi denetimi geçti | 0 |
| Yönerge ve fark kontrolleri | Soru kurallarının dışındaki metin korundu. Boşluk denetimi temiz. | 0 |

## Yeniden çalıştırma

Depo kökünde `python3 -B -m unittest discover -s hooks/question-gate -p 'test_*.py' -v` çalıştırın. Kurulu betiği sınamak için aynı iki test dosyasını geçici bir dizine kopyalayın. Bu dizindeki `question_gate.py` dosyasını kurulu betiğe bağlayıp aynı komutun `-s` seçeneğine geçici dizini verin. Her test kendi geçici kullanıcı dizinini oluşturur.

Yapılandırma kontrolünde yalnız `question_gate.py clear` ve `question_gate.py stop` komutları kullanıldı. Geçici sohbette kart açılışı, ilgisiz mesaj, üç kapanış denemesi, ret, aynı yanıta ait ikinci teslim ve yeni karttaki yerleşik yanıt sırasıyla sınandı. İki kartın her biri yanıtlandıktan sonra ikişer kapanış sessiz kaldı. Gerçek kullanıcı arayüzü akışı için [canlı kontrol kaydına](../20261227-native/live.log) bakın.

Depo testleri sırasında ilk Node alt süreci yalıtılmış ortamda girdi kapanışını bekledi. Repo Guard geçici bir kullanıcı dizininde süre sınırlı olarak yeniden çalıştırıldı. Diğer Node testleri doğru geçici dizinle, Agent Memory ise doğrulanmış yerel test girdisiyle tamamlandı. Son koşularda atlanan test yok. Proje grafiğindeki eski kayıtlar için dosyaların güncel içeriği ve çalışan komutlar esas alındı.

Kart önceliği ajan yönergesindedir. Codex'in oturum biçimi değişirse yanıt eşleştirmesini yeniden sınayın. Uygulamanın zorla durdurulması bu kontrolün kapsamı dışındadır. Geri alma için eşleşen eski betiği ve soru yönergesini birlikte kullanın. Bekleyen sohbet kayıtlarını koruyun.
