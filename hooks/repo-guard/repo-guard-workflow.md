# Repo Guard çalışma akışı

## Hedef doğrulama

`G`, kurulu `~/.codex/hooks/repo-guard.js` dosyasının mutlak yoludur. Aşağıdaki komutlarda yer tutucuları gerçek değerle değiştir. Gerektiğinde `node <G> scope status` ile oturum hedeflerini kontrol et. Görev tanımını, `git rev-parse --path-format=absolute --git-common-dir --show-toplevel` ve `git branch --show-current` sonuçlarıyla karşılaştır. Oturum başlangıcında depo, checkout ve dal eşleşir. Bir kayıt, işlem yetkisi sağlamaz.

- Aynı checkout'ta onaylı görev dalına geçince veya açıkça yetkili bir hedefi tanımlarken `node <G> scope bind --root <mutlak-checkout> --branch <dal> --task <görev-kimliği>` kullan. Ek hedef yalnız görev gerektiriyorsa aynı komuta `--add` ekle. Tek hedefi yeniden bağlarken diğer hedefleri korumak için de `--add` gerekir.
- Dar görevde her alt yol için `--path <göreli-yol>` ver. Bağlam eksikse, engelin nedeni bilinmiyorsa veya mevcut görevle uyuşmuyorsa yazma. Engeli kaldırmak amacıyla kapsamı genişletme. Onay gereksinimini genel sözleşmeye göre çöz. Yol sınırı varken yalnız belirtilen dosyalara yaz, açık yollarla stage et ve yalnız bu yolların hazırlandığı bir commit kullan. Push gibi daha geniş işlemler için önce yetkili teslim kapsamını doğrula.
- Kanca görünür Git komutlarını ve dosya hedeflerini denetler. Betik içindeki her yazmayı göremez. Komutun gerçek etkisini ayrıca doğrula. Kapsam kontrolü, Git kancaları, soru kaydı, inceleme ve proje izinleri birlikte geçerlidir.
- Açıkça bağladığın görev bitince `node <G> scope finish --task <görev-kimliği>` ile yalnız o görevin bu oturumdaki hedeflerini kapat. `scope status` ile kalanları doğrula. `session` ilk açılış kaydı için ayrılmıştır. Boş kapsam hiçbir Git deposuna yazma izni vermez. Bir sonraki depo görevini ayrıca doğrula ve bağla.

## PR sonrası temizlik

1. Birleşimi izleyen ajan gerçek PR ve hedefi doğrular. Tarayıcı veya Codex düğmesi yerel komut üretmez. Birleşmemiş, kirli, kilitli, kayıp veya başka görevde kullanılan checkout'ı ve `main` dalını temizleme.
2. Teslimdeki her kanıtın birleşen ağaçta aynı içerikle okunabildiğini denetle. Projenin ayrı tuttuğu asılları ve güvenli manifesti doğrula. Eksikleri önce kurtar ve yetkili akışla teslim et. Doğrulanamayan içerikte dur.
3. Ana checkout'tan `node <G> cleanup --branch <dal> --json` çalıştır. Git'teki her teslim kanıtı için `--evidence <göreli-yol>` ekle. Sıfır çıkış, tek sonuç, `dry-run`, beklenen worktree ve dal, doğru HEAD ve birleşme hedefi gerekir. Dosyaları ve süreçleri denetle. Toplu tarama yalnız önizleme yapar. Uygulamada tek dal belirt.
4. Aynı kanıtlarla `node <G> cleanup --branch <dal> --expect-head <önizleme-head> --apply --json` çalıştır. Hedef doğrulanmadan uygulama. Başarı için çıkış kodu, `done`, worktree ve dal sonuçlarını denetle. Kısmi başarısızlıkta kalan durumu yeniden incele. Git temizliği normal kaldırma kullanır. Yalnız doğrulanmış worktree çıktıları ve ilgili süreçler kapsamdadır.
5. Bekleyen kaydı yalnız bu göreve aitse işle. `root_path` ana depo, var olan ya da yeniden kullanılan bir dizin olmamalı. `list_projects` ile tam fiziksel yolu tekil eşleştir. Yalnız eşleşen proje için `delete_project` çağır, silindiğini doğrula, ardından `node <G> cleanup --ack <id>` çalıştır. Şüpheli kayıtta dur. Başka projenin indeksini silme.
