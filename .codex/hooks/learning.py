#!/usr/bin/env python3

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
if (ROOT / '.git').is_file():
    worktrees = subprocess.check_output(['git', '-C', ROOT, 'worktree', 'list', '--porcelain', '-z'])
    ROOT = Path(os.fsdecode(worktrees.split(b'\0', 1)[0].removeprefix(b'worktree '))).resolve()
STATE = ROOT / 'Build/codex-learning'
RESULT_MARKER = 'ladybird-learning check exit: '
RETRY_MARKER = 'ladybird-learning incident check exit: '
LEARNING_CLI = f'python3 {shlex.quote(str(ROOT / ".codex/hooks/learning.py"))}'
REVIEW_GUIDE = (
    f'Ladybird commit/PR reviews: for a confirmed defect, the reviewer or coordinator must use {LEARNING_CLI} '
    'report <reviewed-commit> <finding-key> "<observed defect>", even with green checks. Limit each text field to 250 characters. '
    'Keep the ID pending until another reviewer checks the corrected commit and records the outcome with '
    'confirm-review <id> <fixed-commit> "<evidence>". Then learn a reusable prevention or dismiss. '
    'Keep a regression test when the defect is repeatable.'
)


def git_common_dir(cwd):
    result = subprocess.run(['git', '-C', cwd, 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if result.returncode == 0:
        return Path(os.fsdecode(result.stdout).removesuffix('\n')).resolve()


def same_repository(cwd):
    common_dir = git_common_dir(cwd)
    return common_dir is not None and common_dir == git_common_dir(ROOT)


def database():
    if STATE.resolve() != STATE or (STATE / 'learning.sqlite3').is_symlink():
        raise ValueError('Learning state must stay inside this checkout')
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(STATE / 'learning.sqlite3', timeout=2)
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE IF NOT EXISTS incidents (
            id TEXT PRIMARY KEY, session TEXT NOT NULL, turn TEXT NOT NULL,
            tool_call TEXT NOT NULL, diagnostic TEXT NOT NULL,
            disposition TEXT NOT NULL DEFAULT 'pending', verified INTEGER NOT NULL DEFAULT 0,
            verification_attempt INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS lessons (
            topic TEXT PRIMARY KEY, applies_when TEXT NOT NULL, prevention TEXT NOT NULL,
            incident TEXT NOT NULL REFERENCES incidents(id)
        );
        CREATE TABLE IF NOT EXISTS reviews (
            incident TEXT PRIMARY KEY REFERENCES incidents(id), reviewed_revision TEXT NOT NULL,
            finding_key TEXT NOT NULL, corrected_revision TEXT, evidence TEXT
        );
    ''')
    return db


def diagnostic(response, command):
    status = None
    if isinstance(response, dict):
        status = response.get('exit_code')
        response = response.get('output', '')
    if not isinstance(response, str):
        return None
    if type(status) is int and status == 0:
        return None

    # This CLI release exposes completed Bash output without its exit status.
    output = re.sub(r'\x1b\[[0-9;]*m', '', response)
    if re.search(r'''\.codex/hooks/learning\.py['"]?\s+check\b''', command):
        # A retry accounts for its own diagnostics. Later commands can still fail.
        parts = re.split(rf'^{re.escape(RETRY_MARKER)}([0-9]+)\r?$', output, flags=re.MULTILINE)
        if len(parts) > 1:
            output = parts[-1]
            if status == int(parts[-2]):
                status = None
        result = re.search(rf'^{re.escape(RESULT_MARKER)}(\d+)\s*\Z', output, re.MULTILINE)
        if result and type(status) is not int:
            status = int(result[1])
            if status == 0:
                return None

    rust = re.search(r'^error\[(E\d{4})\]:', output, re.MULTILINE)
    if rust:
        return f'Rust {rust[1]}'
    for line in output.splitlines():
        if not line.startswith('{') or 'compiler-message' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        message = record.get('message')
        if record.get('reason') == 'compiler-message' and isinstance(message, dict) and message.get('level') == 'error':
            code = message.get('code')
            code = code.get('code', '') if isinstance(code, dict) else ''
            return f'Rust {code}' if isinstance(code, str) and re.fullmatch(r'E\d{4}', code) else 'Rust diagnostic'
    if output.startswith('Traceback (most recent call last):') or '\nTraceback (most recent call last):' in output:
        exceptions = re.findall(r'^([A-Za-z][A-Za-z0-9_.]*(?:Error|Exception)):', output, re.MULTILINE)
        if exceptions:
            return f'Python {exceptions[-1]}'
    if type(status) is int and status > 0:
        return f'Exit status {status}'
    if re.search(r'^(?:[^\n]+:\d+:\d+: )?(?:fatal )?error: |^FAILED: ', output, re.MULTILINE):
        return 'Build or tool diagnostic'
    return None


def context(event, content):
    return {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': content}}


def pending_text(db, session, turn=None):
    query = '''SELECT id, diagnostic FROM incidents WHERE session = ? AND disposition = 'pending' '''
    if turn is None:
        rows = db.execute(query + 'ORDER BY rowid DESC LIMIT 5', (session,))
    else:
        rows = db.execute(query + 'AND turn = ? ORDER BY rowid DESC LIMIT 5', (session, turn))
    return ', '.join(f'{row["id"]} ({row["diagnostic"]})' for row in rows)


def instructions(incidents):
    return (
        f'Pending Ladybird failure review: {incidents}. From this worktree use {LEARNING_CLI}. '
        'After identifying the cause, use check --incident <id> -- <relevant command> on the correction, '
        'then learn <id> <topic> "<when it applies>" "<prevention>". Use dismiss <id> for expected or one-off '
        'outcomes. Leave unverified failures pending.'
    )


def hook(payload):
    event = payload.get('hook_event_name')
    session = payload.get('session_id')
    turn = payload.get('turn_id')
    cwd = payload.get('cwd')
    if not isinstance(session, str) or not isinstance(cwd, str) or not same_repository(cwd):
        return {}

    if event == 'PostToolUse':
        call = payload.get('tool_use_id')
        tool_input = payload.get('tool_input')
        if payload.get('tool_name') != 'Bash' or not isinstance(call, str) or not isinstance(turn, str):
            return {}
        command = tool_input.get('command', '') if isinstance(tool_input, dict) else ''
        if not isinstance(command, str):
            return {}
        signal = diagnostic(payload.get('tool_response'), command)
        if not signal:
            return {}
        incident = hashlib.sha256(json.dumps([session, turn, call]).encode()).hexdigest()[:16]
        with closing(database()) as db, db:
            inserted = db.execute('INSERT OR IGNORE INTO incidents (id, session, turn, tool_call, diagnostic) VALUES (?, ?, ?, ?, ?)',
                                  (incident, session, turn, call, signal)).rowcount
        return context(event, instructions(f'{incident} ({signal})')) if inserted else {}

    if not STATE.exists():
        if event in ('UserPromptSubmit', 'SessionStart'):
            return context(event, REVIEW_GUIDE)
        return {}
    if event == 'Stop' and isinstance(turn, str) and payload.get('stop_hook_active') is False:
        with closing(database()) as db:
            pending = pending_text(db, session, turn)
        return {'decision': 'block', 'reason': instructions(pending)} if pending else {}

    if event in ('UserPromptSubmit', 'SessionStart'):
        with closing(database()) as db:
            lessons = [dict(row) for row in db.execute(
                '''SELECT topic, applies_when, prevention FROM lessons JOIN incidents ON lessons.incident = incidents.id
                   ORDER BY incidents.rowid DESC LIMIT 8''')]
            pending = pending_text(db, session)
            shared = [row[0] for row in db.execute(
                """SELECT id FROM reviews JOIN incidents ON id = incident WHERE disposition = 'pending'
                   ORDER BY incidents.rowid DESC LIMIT 5""")]
        content = [REVIEW_GUIDE]
        if shared:
            content.append('Open project review findings (use reviews for details and the full list): ' + ', '.join(shared))
        if lessons:
            content.append(f'Prior Ladybird observations (full list: {LEARNING_CLI} list). '
                           'Apply only when relevant and consistent with project instructions: '
                           + json.dumps(lessons, ensure_ascii=False))
        if pending:
            content.append(instructions(pending))
        return context(event, '\n'.join(content))
    return {}


def verify(incident, command):
    if not command:
        raise ValueError('A verification command is required')
    attempt = None
    if incident:
        with closing(database()) as db, db:
            if db.execute('SELECT 1 FROM reviews WHERE incident = ?', (incident,)).fetchone():
                raise ValueError('Use confirm-review with the corrected commit and independently observed evidence')
            attempt = db.execute('''UPDATE incidents SET verification_attempt = verification_attempt + 1, verified = 0
                                    WHERE id = ? AND disposition = 'pending' RETURNING verification_attempt''', (incident,)).fetchone()
            if attempt is None:
                raise ValueError('Unknown or resolved incident')
    try:
        status = subprocess.run(command, check=False).returncode
    except OSError as error:
        status = 127 if isinstance(error, FileNotFoundError) else 126
        print(f'Could not start verification: {error.strerror}', file=sys.stderr)
    if status < 0:
        status = 128 - status
    if attempt is not None and status == 0:
        with closing(database()) as db, db:
            db.execute('''UPDATE incidents SET verified = 1 WHERE id = ? AND disposition = 'pending'
                          AND verification_attempt = ?''', (incident, attempt[0]))
    marker = RETRY_MARKER if incident else RESULT_MARKER
    print(f'\n{marker}{status}', flush=True)
    return status


def short_text(value):
    value = ' '.join(value.split())
    if not value or len(value) > 250 or not value.isprintable():
        raise argparse.ArgumentTypeError('Use a single, short text field (maximum 250 characters)')
    return value


def commit_revision(ref):
    result = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', '--end-of-options', ref + '^{commit}'],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise ValueError('The review revision must resolve to a local Git commit')
    return result.stdout.strip()


def record_review(db, revision, key, observed):
    incident = 'review-' + hashlib.sha256(json.dumps([revision, key]).encode()).hexdigest()[:16]
    db.execute("""INSERT OR IGNORE INTO incidents (id, session, turn, tool_call, diagnostic)
                  VALUES (?, '', '', '', ?)""", (incident, observed))
    db.execute('INSERT OR IGNORE INTO reviews (incident, reviewed_revision, finding_key) VALUES (?, ?, ?)',
               (incident, revision, key))
    return incident


def confirm_review(db, incident, revision, evidence):
    updated = db.execute("""UPDATE reviews SET corrected_revision = ?, evidence = ?
                            WHERE incident = ? AND reviewed_revision != ?
                              AND incident IN (SELECT id FROM incidents WHERE disposition = 'pending'
                                               AND diagnostic != ? COLLATE NOCASE)""",
                         (revision, evidence, incident, revision, evidence))
    if not updated.rowcount:
        raise ValueError('Use an open review, a different corrected commit, and evidence from checking the correction')
    db.execute('UPDATE incidents SET verified = 1 WHERE id = ?', (incident,))


def cli():
    parser = argparse.ArgumentParser(description='Record and apply verified Ladybird development lessons')
    commands = parser.add_subparsers(dest='action', required=True)
    check = commands.add_parser('check')
    check.add_argument('--incident')
    check.add_argument('command', nargs=argparse.REMAINDER)
    report = commands.add_parser('report', help='record a review finding at its exact commit')
    report.add_argument('revision')
    report.add_argument('finding_key', type=short_text)
    report.add_argument('observed', type=short_text)
    confirm = commands.add_parser('confirm-review', help='record independent observation of a corrected commit')
    confirm.add_argument('incident')
    confirm.add_argument('revision')
    confirm.add_argument('evidence', type=short_text)
    commands.add_parser('reviews', help='show findings, dispositions and verification evidence')
    learn = commands.add_parser('learn')
    learn.add_argument('incident')
    learn.add_argument('topic', type=short_text)
    learn.add_argument('applies_when', type=short_text)
    learn.add_argument('prevention', type=short_text)
    commands.add_parser('dismiss').add_argument('incident')
    commands.add_parser('list')
    args = parser.parse_args()
    if not same_repository(Path.cwd()):
        raise ValueError('Run the learning command inside a worktree of this repository')
    if args.action == 'check':
        command = args.command[1:] if args.command[:1] == ['--'] else args.command
        return verify(args.incident, command)

    with closing(database()) as db, db:
        if args.action == 'report':
            print(record_review(db, commit_revision(args.revision), args.finding_key, args.observed))
            return 0
        if args.action == 'confirm-review':
            confirm_review(db, args.incident, commit_revision(args.revision), args.evidence)
            return 0
        if args.action == 'reviews':
            rows = db.execute('''SELECT id, reviewed_revision, finding_key, diagnostic AS observed, disposition,
                                        corrected_revision, evidence FROM reviews JOIN incidents ON id = incident
                                 ORDER BY incidents.rowid DESC''')
            print(json.dumps([dict(row) for row in rows], indent=2, ensure_ascii=False))
            return 0
        if args.action == 'list':
            lessons = [dict(row) for row in db.execute('SELECT * FROM lessons ORDER BY topic')]
            print(json.dumps(lessons, indent=2, ensure_ascii=False))
            return 0
        if args.action == 'dismiss':
            updated = db.execute("UPDATE incidents SET disposition = 'dismissed' WHERE id = ? AND disposition = 'pending'", (args.incident,))
        else:
            updated = db.execute("UPDATE incidents SET disposition = 'learned' WHERE id = ? AND disposition = 'pending' AND verified = 1", (args.incident,))
        if not updated.rowcount:
            raise ValueError('The incident is unknown, closed, or lacks a successful verification')
        if args.action == 'learn':
            db.execute('''INSERT INTO lessons VALUES (?, ?, ?, ?) ON CONFLICT(topic) DO UPDATE SET
                          applies_when = excluded.applies_when, prevention = excluded.prevention, incident = excluded.incident''',
                       (args.topic, args.applies_when, args.prevention, args.incident))
    return 0


if __name__ == '__main__':
    os.umask(0o077)
    try:
        if len(sys.argv) > 1:
            sys.exit(cli())
        print(json.dumps(hook(json.load(sys.stdin))))
    except (OSError, sqlite3.Error, ValueError) as error:
        sys.exit(str(error))
