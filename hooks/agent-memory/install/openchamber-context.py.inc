# Prompt delivery is inserted into the standalone adapter by the installer.
# The caller holds the per-session and directory lock.
def prompt_sources(p, row, data):
    meta = parse_meta(row['metadata']) if row else {}
    payload_meta = parse_meta(p.get('metadata'))
    sources = [p, data]
    if isinstance(p.get('openchamber'), dict):
        sources.append(p['openchamber'])
    for obj in (meta, payload_meta):
        if isinstance(obj, dict):
            sources.append(obj)
            if isinstance(obj.get('openchamber'), dict):
                sources.append(obj['openchamber'])

    def flagged(*keys):
        return any(obj.get(key) for obj in sources for key in keys)

    if (row and row['parent_id']) or flagged('parent_id', 'parent_session_id', 'parentID', 'parentSessionID', 'child'):
        data['child'] = True
    if (row and row['fork_session_id']) or flagged('fork_session_id', 'forked_from', 'forkSessionID', 'forkedFrom', 'forked', 'fork'):
        data['forked'] = True
    if flagged('no_memory'):
        data['no_memory'] = True
    if data.get('child'):
        return {'child'}
    allowed = {'graph', 'guard'}
    if not data.get('forked'):
        allowed.add('bootstrap')
        if not data.get('no_memory') and eligible(row, p):
            allowed.update(('memory', 'hindsight'))
    return allowed


def previous_context(path, sid, mid, directory, now):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 256 * 1024:
            return None
        old = json.loads(path.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return None
    if (not isinstance(old, dict) or old.get('sessionID') != sid or old.get('messageID') != mid
            or old.get('directory') != directory or not isinstance(old.get('contexts'), list)):
        return None
    created = old.get('createdAt')
    if type(created) is not int or not -60000 <= now - created <= 1800000:
        return None
    return old


def publish_model_context(sid, mid, directory, additions, allowed):
    global WORK_DONE
    folder = BASE / 'model-context'
    path = folder / (digest(sid + '\0' + mid) + '.json')
    now = int(time.time() * 1000)
    old = previous_context(path, sid, mid, directory, now)
    pairs = []
    if old:
        groups = old.get('contextGroups')
        if isinstance(groups, list) and len(groups) == len(old['contexts']):
            pairs.extend(zip(groups, old['contexts']))
        else:
            # Old unlabelled text could be memory. Retain only proven graph notes
            # on a restricted retry, even when no new helper produced output.
            graph = old.get('graphContexts')
            graph = graph if isinstance(graph, list) else []
            pairs.extend(('graph' if value in graph else 'memory', value) for value in old['contexts'])
    values, groups = [], []
    for source, text in pairs + additions:
        if (isinstance(source, str) and source in allowed and isinstance(text, str)
                and text.strip() and text not in values):
            values.append(text)
            groups.append(source)
    if not values and not old:
        return set()

    record = dict(sessionID=sid, messageID=mid, directory=directory,
                  contexts=values, contextGroups=groups,
                  graphContexts=[v for g, v in zip(groups, values) if g in ('graph', 'child')],
                  createdAt=old['createdAt'] if old else now)
    folder.mkdir(mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    fd, tmp = tempfile.mkstemp(prefix='.tmp-', dir=folder)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(record, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    WORK_DONE = True
    return set(groups)


def prompt_event(group, p, row, data):
    event = p['hook_event_name']
    submit = event == 'UserPromptSubmit'
    if not Path(p['cwd']).is_absolute():
        raise ValueError('An absolute session directory is required.')
    allowed = prompt_sources(p, row, data)
    data.pop('turns', None)
    for key in list(data):
        if key.endswith('Context') and key[:-7] not in allowed:
            data.pop(key)
    if event == 'SessionStart':
        p['source'] = 'startup'
    if event == 'PreCompact':
        for key in ('boot', 'graphPublished', 'graphContext', 'childContext'):
            data.pop(key, None)
    additions = []
    if submit:
        mid, prompt = p.get('message_id'), p.get('prompt')
        if not isinstance(mid, str) or not mid.strip():
            return 'skipped'
        if (not isinstance(prompt, str) or not prompt.strip() or p.get('synthetic')
                or prompt.startswith('<EXTREMELY_IMPORTANT>\nYou have superpowers.')):
            if 'memory' not in allowed:
                publish_model_context(p['session_id'], mid, p['cwd'], [], allowed)
            return 'skipped'
        request = notice_request(p)
        if 'hindsight' not in allowed or data.get('hindsightRequest') != request:
            data.pop('hindsightRequest', None)
        if group == 'memory' and 'bootstrap' in allowed and not data.get('boot'):
            additions.append(('bootstrap', (BASE / 'bootstrap.md').read_text()))

    ctx = ''
    optional_failure = None
    graph_group = 'child' if data.get('child') else 'graph'
    graph_event = 'SubagentStart' if graph_group == 'child' else 'SessionStart'
    try:
        if group == 'guard' and group in allowed:
            ctx = invoke([NODE, GUARD, 'session'], p)[:2500]
        elif group == graph_group:
            ctx = invoke([GRAPH, 'hook-augment', '--event', graph_event],
                         dict(p, hook_event_name=graph_event), CBM_LOG_LEVEL='error')
        elif group == 'memory' and group in allowed:
            if event == 'PreCompact':
                p['trigger'] = 'auto'
            scoped = {k: p[k] for k in ('hook_event_name', 'session_id', 'cwd', 'source', 'trigger') if k in p}
            ctx = invoke([*PY, CODEX/'codex-agent-memory/bin/agent_memory_hook.py'], scoped,
                         AGENT_MEMORY_REPORT_HOOK_WARNING='1')[:2500]
            data['memory'] = True
        elif group == 'hindsight' and group in allowed and event in ('SessionStart', 'UserPromptSubmit'):
            try:
                since = int((HOME/'.local/share/hindsight/new-sessions-since.txt').read_text())
            except (OSError, ValueError):
                since = 0
            if 0 < since <= int(row['time_created']):
                ctx = hindsight(p)
    except Exception as error:
        optional_failure = error

    if event == 'SessionStart' and ctx and not (group == graph_group and data.get('graphPublished')):
        data[group + 'Context'] = ctx[:5000]
    if submit:
        if group == 'memory' and not data.get('graphPublished') and not data.get(graph_group + 'Context'):
            try:
                payload = {k: p[k] for k in ('cwd', 'session_id', 'source', 'parent_id', 'parent_session_id') if k in p}
                payload['hook_event_name'] = graph_event
                graph = invoke([GRAPH, 'hook-augment', '--event', graph_event], payload, CBM_LOG_LEVEL='error')
                if graph:
                    data[graph_group + 'Context'] = graph[:5000]
            except Exception as error:
                if optional_failure is None:
                    optional_failure = AdapterFailure('graph', failure_category(error))

        pending = [key for key in data if key.endswith('Context')]
        additions.extend((key[:-7], data[key]) for key in pending)
        if ctx:
            additions.append((group, ctx))
        published = publish_model_context(p['session_id'], mid, p['cwd'], additions, allowed)
        if 'hindsight' in published:
            data['hindsightRequest'] = request
        # Only acknowledge the first delivery after the private file is in place.
        for key in pending:
            data.pop(key)
        if 'bootstrap' in published:
            data['boot'] = True
        if graph_group in published:
            data['graphPublished'] = True
    if optional_failure is not None:
        raise optional_failure
    if submit:
        return 'published' if group in published else 'skipped'
    if event == 'SessionStart' and ctx and data.get(group + 'Context'):
        return 'prepared'
    return 'checked' if group in allowed and group == 'memory' else 'skipped'
