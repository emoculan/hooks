'use strict';

const path = require('node:path');
const { readPending } = require('./repo-guard-cleanup');

function main() {
  const pending = readPending().filter((item) => item && item.status === 'pending');
  if (!pending.length) return 0;
  const guardScript = path.join(__dirname, 'repo-guard.js');
  const lines = pending.slice(0, 5).map(
    (item) => '- id=' + item.id + ' root_path=' + item.root_path + ' branch=' + item.branch
  );
  const context = [
    '<repo-guard-cleanup>',
    'Bekleyen codebase-memory temizliği:',
    ...lines,
    'Eylem: list_projects ile root_path eşleşen projeyi bul, delete_project çalıştır. Ardından şu komutu çalıştır:',
    'node "' + guardScript + '" cleanup --ack <id>',
    '</repo-guard-cleanup>',
  ].join('\n');
  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: 'SessionStart',
        additionalContext: context,
      },
    }) + '\n'
  );
  return 0;
}

module.exports = { main };

if (require.main === module) {
  process.exitCode = main();
}
