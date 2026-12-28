# Repo Guard · PR #1 kapsam düzeltmeleri

28 Aralık 2026 · Uygulama, inceleme ve doğrulama · [Test günlüğü](tests.log) · Linux’ta 38 koruma testi geçti.

## Değişiklik ve kabul ölçütü

- [Çıktı yönlendirmeleri](https://github.com/emoculan/hooks/pull/1#discussion_r5068828063): [komut ayrıştırıcısı](../../../hooks/repo-guard/repo-guard.js#L303) bitişik ve boşluklu hedefleri aynı dosya denetiminden geçirir. Başka bir çalışma ağacına ve korunan dosyalara yazma engellenir. Tırnak, kaçış ve dosya tanımlayıcıları ayrı sınanır.
- [Alternatif indeks](https://github.com/emoculan/hooks/pull/1#discussion_r5068828066): [kapsam denetimi](../../../hooks/repo-guard/repo-guard-scope.js#L125) yol sınırı olan commit’lerde `GIT_INDEX_FILE` kullanımını reddeder. [Testler](../../../hooks/repo-guard/repo-guard-safety.test.mjs#L222) aynı geçici çalışma ağacında varsayılan indekse yalnız `allowed.txt`, diğerine yalnız `outside.txt` ekler. Varsayılan indeksle geçerli commit ve yol sınırı olmayan görev korunur.

İlk üç regresyon testi `ddc4507` üzerinde başarısız oldu. Bağımsız incelemede bitişik giriş yönlendirmesi, art arda dosya tanımlayıcıları, çok satırlı girdi ve alt kabuğun dizin ve indeks durumu da ele alındı. Ek testler `source` ve boru hattı üzerinden çalıştırılan girdiyi ve koşullu `unset` sonrasındaki indeks seçimini kapsar. Testler komutları kancaya veri olarak iletir. Denemeler geçici depolarda yapıldı.

## Kontroller

`node --test hooks/repo-guard/*.test.mjs` ve günlükteki diğer test komutları 0 döndürdü. Dört ek Python testi, yalıtılmış ortam veya incelenmiş kaynak kopyası gerektirdiği için atlandı. `node --check` iki değişen JavaScript dosyasında, `git diff --check` çalışma ağacında başarılı oldu.

[Kullanım notları](../../../hooks/repo-guard/README.md#L23) görünür kabuk komutlarının sınırını açıklar. Kanca haricî betiklerin çalışma anındaki bütün etkilerini göremez. Kullanıcı dizinindeki kancalar bu işlemde güncellenmedi. Windows üzerinde test yapılmadı.
