# Repo Guard ve main dalı

27 Aralık 2026 · Uygulama ve doğrulama · Doğrudan commit koruması · Geçti

- Değişen kaynaklar [Repo Guard](../../../hooks/repo-guard/repo-guard.js), [Git kuralı](../../../hooks/repo-guard/repo-guard.gitconfig), [testler](../../../hooks/repo-guard/repo-guard-main.test.mjs) ve [kurulum](../../../hooks/repo-guard/README.md).
- Ortam Git 2.98.0, Node.js 26.15.0 ve Python 3.14.10. [Test günlüğü](tests.log) kişisel dizin ve oturum verisi içermez.
- İlk sürümde dış süreç bir Python betiğiydi. Betik başka bir çalışma ağacında ayrı indeksle Git başlattı. Komut ayrıştırıcı yalnızca ilk yürütülebilir dosyası Git olan komutları kontrol ediyordu. Git içinde bu yazmayı durduracak bir kanca yoktu.
- Yeni sürüm görünür komutları erken denetler. Git içinde `includeIf.onbranch:main.path` ile yüklenen `pre-commit` ve `prepare-commit-msg` kontrolleri gerçek hedefte çalışır. Uzak depo, dal koruması ve paylaşılmış proje kancalarında değişiklik yapılmadı.
- Kapsam Git yapılandırmasını ve Codex ya da OpenCode oturum işaretini devralan Git süreçleridir. Geri alma için kurulum belgesindeki yalnız bu kaydı kaldıran komutu kullanın.

## Doğrulama

1. Eski sürümde yeni testlerden beşi başarısız oldu. Komut önündeki ortam değişkeni ve betik çağrısı kabul edildi. Üç Git testinde gerekli kanca yoktu.
2. `node --test hooks/repo-guard/*.test.mjs` 11/11 geçti, çıkış 0. Testler yalıtılmış Git yapılandırması, geçici depo, bağlı çalışma ağacı ve ayrı indeks kullanır.
3. Aynı altı regresyon testi kurulu iki dosyaya bağlanan geçici test dizininde 6/6 geçti, çıkış 0. Yerel Android, Supabase ve dosya korumalarının ek kontrolleri de geçti.
4. Kurulu Git ayarlarıyla geçici depoda Python alt süreci üzerinden gerçek bir dosya eklenip commit denendi. Normal ve `--no-verify` çağrıları engellendi. `main` ve her iki indeksin içeriği korundu. Görev dalında commit başarılı oldu. Bu kontrol çıkış 0 ile tamamlandı.
5. Canlı Codex kancası doğrudan ve ayrı indeksli `git commit --dry-run` çağrılarını, ayrıca eski betik çağrısının aynı biçimini engelledi. Görev dalındaki kuru çalışmada Git boş indeksi bildirdi.
6. Her iki koruma betiğinde ve test dosyasında `node --check` geçti. `git diff --check -- hooks/repo-guard` çıkış 0 verdi. Kontrol sırasında diğer ajanın hazırladığı indeks girdileri ve staged diff aynı kaldı.
