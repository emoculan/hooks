export const recordInstructions = [
  "Hindsight kayıtlarını Türkçe, her bölüm ayrı satırda ve aşağıdaki sırayla yaz.",
  "Tam proje taramasında key=project-scan kullan. Proje satırı ve project-scan-YYYY-MM-DD-proje-adı belge kimliği otomatik eklenir.",
  "summary bölümleri: Amaç:, Mimari:, Giriş noktaları:, Çalıştırma:, Test/kalite:, Önemli kararlar:, Açık işler/riskler:, Tuzaklar:.",
  "Tek karar veya bulgu için kalıcı bir konu anahtarıyla yalnız ilgili bölümleri yaz. Kararın nedenini, varsa göreli dosya yollarını ve gerçek doğrulama sonucunu belirt. Bilinmeyeni uydurma.",
].join(" ");

export const memoryInstructions = [
  "Hindsight project memory is available for explicit agent use.",
  "Use hindsight_recall with the current project's absolute directory when prior decisions are relevant.",
  "Yeni proje kayıtları boş başlayabilir. İlk kapsamlı incelemede önce hindsight_recall ile mevcut taramayı kontrol et. Yeterli kanıt varsa eksik project-scan kaydını oluştur, önemli değişikliklerde aynı anahtarla güncelle.",
  "Agent Memory hatırlatması etkinse kalıcı kararları oradaki remember komutuyla kaydet. Kod değiştiğinde Codebase Memory kapsamını kontrol et, gerekiyorsa mevcut proje indeksini güncelle. Bu işler için ayrı ajan veya model başlatma.",
  "When you have verified a durable decision, project fact, or finding worth preserving, use hindsight_retain with that same directory, a stable key, and a concise summary you composed from this task.",
  recordInstructions,
  "Store only necessary, non-sensitive facts. Do not submit prompts, transcripts, raw tool output, credentials, or entire files.",
  "The current parent or subagent decides what to retain. If the local no-LLM service cannot be verified, continue the task without Hindsight.",
].join(" ");
