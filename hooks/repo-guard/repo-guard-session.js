'use strict';
const path = require('node:path');
const { pendingForRepo } = require('./repo-guard-cleanup');

function main(migrationContext = '', payload = {}) {
  const cwd = payload.cwd || process.cwd();
  const context = [];
  try { context.push(require('./repo-guard-scope').start(payload)); }
  catch { context.push('Görev hedefi doğrulanamadı. Yazma öncesi repo ve dalı kontrol et.'); }
  context.push(migrationContext);
  try {
    const pending = pendingForRepo(cwd);
    if (pending.length) {
      context.push([
        '<repo-guard-cleanup>',
        'Yalnız yetkili temizlik görevinde aşağıdaki kaldırılmış worktree kayıtlarını denetle.',
        ...pending.slice(0,5).map(item => JSON.stringify({id:item.id,root_path:item.root_path,branch:item.branch})),
        'Yol yeniden kullanılmışsa, ana depoysa veya tekil eşleşmiyorsa dur.',
        'list_projects ile tam root_path doğrulandıktan sonra yalnız o indeksi delete_project ile sil.',
        'Silme doğrulanınca node "' + path.join(__dirname,'repo-guard.js') + '" cleanup --ack <id>',
        '</repo-guard-cleanup>'
      ].join('\n'));
    }
  } catch {
    context.push('Bekleyen temizlik doğrulanamadı. Bellek indeksi silme.');
  }
  const additionalContext = context.filter(Boolean).join('\n');
  if (additionalContext) process.stdout.write(JSON.stringify({
    hookSpecificOutput:{hookEventName:'SessionStart',additionalContext}
  }) + '\n');
  return 0;
}

module.exports = {main};
if (require.main === module) process.exitCode = main();
