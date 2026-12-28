# The adapter reports facts only. Localization and presentation belong to the client.
def hook_notice(group, code, **fields):
    return dict(version=1, component=group, code=code, **fields)


def notice_request(p):
    return digest(p['session_id'] + '\0' + p['cwd'] + '\0' + p['message_id'])


def private_record(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > limit):
            raise ValueError('Invalid private record')
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Oversized record')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Invalid record')
    return value


def visible_topic(key):
    if not isinstance(key, str) or len(key) > 64 or not re.fullmatch(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)+', key):
        return False
    return not re.search(r'(?:^|-)(?:sk|ghp|token|secret|password|passwd|credential|authorization|bearer|api-key|private-key)(?:-|$)|[a-z0-9]{25}|\d{7}', key)


def hindsight_stop(p):
    # Never use the last session-wide report: Stop can race another prompt,
    # its own retry, or an opt-out. A missing result cannot confirm a save.
    unknown = hook_notice('hindsight', 'unverified')
    skipped = hook_notice('hindsight', 'skipped')
    sid, mid = p.get('session_id'), p.get('message_id')
    cwd = p.get('directory', p.get('cwd'))
    if (not isinstance(sid, str) or not sid or not isinstance(cwd, str)
            or not Path(cwd).is_absolute() or p.get('cwd', cwd) != cwd):
        return unknown
    p = dict(p, cwd=cwd)
    if os.environ.get('HINDSIGHT_NO_MEMORY', '').lower() in ('1', 'true'):
        return skipped
    try:
        db, row = session(sid, cwd)
        if db:
            db.close()
        if not row:
            return unknown
        if 'hindsight' not in prompt_sources(p, row, {}):
            return skipped
        since = int((HOME/'.local/share/hindsight/new-sessions-since.txt').read_text())
        if not 0 < since <= int(row['time_created']):
            return skipped
        if not isinstance(mid, str) or not mid.strip() or p.get('synthetic'):
            return unknown
        request = notice_request(p)
        state = private_record(BASE/'state'/digest(sid + '\0' + cwd)/'state.json', 256 * 1024)
        if 'hindsight' not in prompt_sources(p, row, state) or not state.get('hindsightRequest'):
            return skipped
        if state['hindsightRequest'] != request:
            return unknown
        record = private_record(BASE/'model-context'/f'result-{request}.json', 2048)
        created = record.get('createdAt')
        if (type(record.get('version')) is not int or record['version'] != 1 or record.get('request') != request
                or type(created) is not int or not -1000 <= int(time.time()*1000) - created <= 60000):
            return unknown
        if record.get('code') == 'checking':
            return hook_notice('hindsight', 'checking')
        if (record.get('code') != 'usage' or record.get('recall') not in ('start', 'late', 'missing', 'failed')
                or record.get('docs') not in ('updated', 'current', 'not_applicable', 'missing')
                or record.get('memory') not in ('retained', 'no_change', 'already_recorded', 'privacy', 'missing', 'failed')):
            return unknown
        notice = hook_notice('hindsight', 'usage', recall=record['recall'], docs=record['docs'], memory=record['memory'])
        if record['memory'] == 'retained' and visible_topic(record.get('topic')):
            notice['topic'] = record['topic']
        return notice
    except (OSError, ValueError, TypeError, RecursionError, sqlite3.Error):
        return unknown


def question_notice(p):
    command = [*PY, CODEX/'hooks/question_gate.py']
    if p['hook_event_name'] == 'UserPromptSubmit':
        invoke([*command, 'clear'], p)
        return hook_notice('question', 'checked')
    # Preserve Stop accounting. An empty successful response alone says
    # nothing about pending cards; obtain the helper's explicit boolean.
    invoke([*command, 'stop'], p)
    pending = invoke([*command, 'status'], {'cwd': p['cwd'], 'session_id': p['session_id']}, question_status=True)
    if type(pending) is not bool:
        raise RuntimeError('invalid hook output')
    return hook_notice('question', 'question_pending' if pending else 'question_clear')
