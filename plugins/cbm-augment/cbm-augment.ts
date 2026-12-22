// codebase-memory-mcp için OpenCode V1 + V2 uyumlu bağlam zenginleştirme eklentisi.
// Read, Grep ve Glob araç çağrıları sonrasında `codebase-memory-mcp hook-augment`
// komutunu çalıştırıp indeks kapsamı / yönlendirme notlarını sonuca ekler.
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';

function resolveBinary() {
  if (process.env.CBM_BIN) return process.env.CBM_BIN;
  const localBin = path.join(homedir(), '.local', 'bin', 'codebase-memory-mcp');
  return existsSync(localBin) ? localBin : 'codebase-memory-mcp';
}

const BIN = resolveBinary();
const AUGMENT_TIMEOUT_MS = 10000;

function augment(payload) {
  return new Promise((resolve) => {
    const child = spawn(BIN, ['hook-augment'], {
      stdio: ['pipe', 'pipe', 'ignore'],
      env: { ...process.env, CBM_LOG_LEVEL: 'error' },
    });
    child.stdin.on('error', () => {});
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      child.stdout.destroy();
      resolve('');
    }, AUGMENT_TIMEOUT_MS);
    let out = '';
    child.stdout.on('data', (d) => (out += d.toString()));
    child.on('error', () => {
      clearTimeout(timer);
      resolve('');
    });
    child.on('close', () => {
      clearTimeout(timer);
      try {
        const ctx = JSON.parse(out)?.hookSpecificOutput?.additionalContext;
        resolve(typeof ctx === 'string' ? ctx : '');
      } catch {
        resolve('');
      }
    });
    try {
      child.stdin.end(JSON.stringify(payload));
    } catch {
      resolve('');
    }
  });
}

function appendResult(result, extra) {
  if (!result || typeof result !== 'object') return result;
  if (typeof result.content === 'string') {
    return { ...result, content: result.content + '\n' + extra };
  }
  if (Array.isArray(result.content) && result.content.length > 0) {
    const content = result.content.slice();
    for (let i = content.length - 1; i >= 0; i--) {
      if (content[i] && content[i].type === 'text') {
        content[i] = { ...content[i], text: content[i].text + '\n' + extra };
        return { ...result, content };
      }
    }
    content.push({ type: 'text', text: extra });
    return { ...result, content };
  }
  if (typeof result.output === 'string') {
    return { ...result, output: result.output + '\n' + extra };
  }
  return result;
}

let toolHooksRegistered = false;

export default {
  id: 'codebase-memory-augment',
  // OpenCode V1 (1.18.x) uyumluluğu
  server: async (ctx) => {
    const dir = ctx?.directory;
    const seen = new Set();
    const lifecycle = () => augment({ hook_event_name: 'SessionStart', cwd: dir });
    return {
      'tool.execute.after': async (input, output) => {
        if (toolHooksRegistered) return;
        if (typeof output?.output !== 'string') return;
        const pieces = [];
        const sid = input?.sessionID;
        if (typeof sid === 'string' && !seen.has(sid)) {
          seen.add(sid);
          pieces.push(await lifecycle());
        }
        const args = input?.args ?? {};
        const search = input?.tool === 'grep' ? 'Grep' : input?.tool === 'glob' ? 'Glob' : null;
        if (search) {
          pieces.push(await augment({ hook_event_name: 'PreToolUse', tool_name: search, tool_input: args, cwd: dir }));
        } else if (input?.tool === 'read') {
          const filePath = args.filePath ?? args.file_path ?? args.path;
          if (typeof filePath === 'string' && filePath) {
            pieces.push(await augment({
              hook_event_name: 'PostToolUse',
              tool_name: 'Read',
              tool_input: { file_path: filePath },
              cwd: dir,
            }));
          }
        }
        const extra = pieces.filter(Boolean).join('\n');
        if (extra) output.output += '\n' + extra;
      },
      'experimental.session.compacting': async (_input, output) => {
        const note = await lifecycle();
        if (note && Array.isArray(output?.context)) output.context.push(note);
      },
    };
  },
  // OpenCode V2 uyumluluğu
  async setup(ctx) {
    const seen = new Set();
    const dirs = new Map();
    const dirFor = async (sessionID) => {
      if (typeof sessionID !== 'string' || sessionID === '') return undefined;
      if (dirs.has(sessionID)) return dirs.get(sessionID);
      try {
        const session = await ctx.session.get({ sessionID });
        const dir = session?.location?.directory;
        if (typeof dir === 'string' && dir !== '') {
          dirs.set(sessionID, dir);
          return dir;
        }
      } catch {}
      return undefined;
    };
    const lifecycle = (dir) => augment({ hook_event_name: 'SessionStart', cwd: dir });
    if (ctx?.tool?.hook) {
      try {
        await ctx.tool.hook('execute.after', async (event) => {
          if (event?.status !== 'completed') return;
          const dir = await dirFor(event?.sessionID);
          if (!dir) return;
          const pieces = [];
          if (typeof event?.sessionID === 'string' && !seen.has(event.sessionID)) {
            seen.add(event.sessionID);
            pieces.push(await lifecycle(dir));
          }
          const args = event?.input ?? {};
          const search = event?.tool === 'grep' ? 'Grep' : event?.tool === 'glob' ? 'Glob' : null;
          if (search) {
            pieces.push(await augment({ hook_event_name: 'PreToolUse', tool_name: search, tool_input: args, cwd: dir }));
          } else if (event?.tool === 'read') {
            const filePath = args.filePath ?? args.file_path ?? args.path;
            if (typeof filePath === 'string' && filePath) {
              pieces.push(await augment({
                hook_event_name: 'PostToolUse',
                tool_name: 'Read',
                tool_input: { file_path: filePath },
                cwd: dir,
              }));
            }
          }
          const extra = pieces.filter(Boolean).join('\n');
          if (extra) event.result = appendResult(event.result, extra);
        });
        toolHooksRegistered = true;
      } catch {
        // Fail-open: V1 hook aktif kalır.
      }
    }
  },
};
