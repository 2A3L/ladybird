import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest


class LearningTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'main checkout'
        subprocess.run(['git', 'init', '-q', self.root], check=True)
        self.script = self.root / '.codex/hooks/learning.py'
        self.script.parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).with_name('learning.py'), self.script)

    def invoke(self, *args, payload=None):
        return subprocess.run([sys.executable, str(self.script), *args], cwd=self.root, text=True,
                              input=json.dumps(payload) if payload else '', capture_output=True, timeout=10)

    def hook(self, event, turn, **fields):
        result = self.invoke(payload={
            'hook_event_name': event, 'cwd': str(self.root), 'session_id': 'same-session',
            'turn_id': turn, **fields,
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def observe(self, turn, call, output, command='rustc example.rs'):
        return self.hook('PostToolUse', turn, tool_name='Bash', tool_use_id=call,
                         tool_input={'command': command}, tool_response=output)

    def verify(self, incident, *command, success=True):
        result = self.invoke('check', '--incident', incident, '--', *command)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def assert_learned(self, incident, topic, when, prevention):
        saved = self.invoke('learn', incident, topic, when, prevention)
        self.assertEqual(saved.returncode, 0, saved.stderr)

    @unittest.skipUnless(shutil.which('rustc'), 'rustc is required for the real compiler diagnostic')
    def test_two_lessons_accumulate_across_turns_of_the_same_session(self):
        source = self.root / 'example.rs'
        source.write_text('fn reserve(_: usize) {}\nfn main() { let count = 12_u32; reserve(count); }\n')
        compile_command = ['rustc', '--edition=2024', '--emit=metadata', 'example.rs', '-o', 'example.rmeta']
        rust_failure = subprocess.run(compile_command, cwd=self.root, text=True, capture_output=True, timeout=10)
        self.assertNotEqual(rust_failure.returncode, 0)
        self.assertIn('E0308', rust_failure.stderr)
        observed = self.observe('turn-a', 'tool-a', rust_failure.stderr)
        note = observed['hookSpecificOutput']['additionalContext']
        start = re.search(r'[a-f0-9]{16}', note)[0]
        self.assertIn('Rust E0308', note)
        self.assertEqual(self.observe('turn-a', 'tool-a', rust_failure.stderr), {})
        self.assertEqual(self.hook('Stop', 'turn-a', stop_hook_active=False)['decision'], 'block')
        self.assertEqual(self.hook('Stop', 'turn-a', stop_hook_active=True), {})
        topic = 'rust-count-boundary'
        fields = ('Passing external counts to a usize parameter', 'Inspect the parameter type and convert the count explicitly.')
        rejected = self.verify(start, *compile_command, success=False)
        retry_command = f'python3 .codex/hooks/learning.py check --incident {start} -- rustc example.rs'
        self.assertEqual(self.observe('turn-a', 'retry', rejected.stderr + rejected.stdout, retry_command), {})
        self.assertNotEqual(self.invoke('learn', start, topic, *fields).returncode, 0)
        source.write_text(source.read_text().replace('reserve(count)', 'reserve(usize::try_from(count).unwrap())'))
        self.verify(start, *compile_command)
        self.assert_learned(start, topic, *fields)
        self.assertEqual(self.hook('Stop', 'turn-a', stop_hook_active=False), {})

        second_turn = self.hook('UserPromptSubmit', 'turn-b')['hookSpecificOutput']['additionalContext']
        self.assertIn(topic, second_turn)
        read_old = 'import json; print(json.loads(\'{"latency_profiles": 195}\')["profiles"])'
        result = subprocess.run([sys.executable, '-c', read_old], text=True, capture_output=True, timeout=10)
        self.assertIn("KeyError: 'profiles'", result.stderr)
        observed = self.observe('turn-b', 'tool-b', result.stderr, 'python3 receipt.py')
        note = observed['hookSpecificOutput']['additionalContext']
        second = re.search(r'[a-f0-9]{16}', note)[0]
        self.assertNotEqual(start, second)
        read_supported = 'read = lambda row: row["profiles"] if "profiles" in row else row["latency_profiles"]; assert read({"profiles": 432}) == 432 and read({"latency_profiles": 195}) == 195'
        self.verify(second, sys.executable, '-c', read_supported)
        self.assert_learned(second, 'receipt-schema', 'Reading archived latency receipts', 'Inspect the verified schema and exercise fixtures for older receipts before running the campaign.')

        third_turn = self.hook('UserPromptSubmit', 'turn-c')['hookSpecificOutput']['additionalContext']
        self.assertIn(topic, third_turn)
        self.assertIn('receipt-schema', third_turn)
        self.assertNotIn('Pending', third_turn)
        self.assertEqual(len(json.loads(self.invoke('list').stdout)), 2)

    def test_followup_after_incident_check(self):
        note = self.observe('turn', 'initial', 'error[E0308]: mismatched types')
        incident = re.search(r'[a-f0-9]{16}', note['hookSpecificOutput']['additionalContext'])[0]
        (self.root / 'following.py').write_text("raise RuntimeError('independent follow-up')\n")
        retry = f'python3 .codex/hooks/learning.py check --incident {incident} --'
        for index, (command, text_signal, structured_signal) in enumerate((
            (f'{retry} true && python3 following.py', 'Python RuntimeError', 'Python RuntimeError'),
            (f'{retry} python3 following.py && true', None, None),
            (f'{retry} true && true', None, None),
            (f'{retry} true && false', None, 'Exit status 1'),
            (f'{retry} true && python3 .codex/hooks/learning.py check -- false', 'Exit status 1', 'Exit status 1'),
        )):
            result = subprocess.run(['bash', '-c', command], cwd=self.root, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
            structured = {'exit_code': result.returncode, 'output': result.stdout}
            for kind, response, expected in (('text', result.stdout, text_signal), ('structured', structured, structured_signal)):
                observed = self.observe('turn', f'{index}-{kind}', response, command)
                if expected:
                    self.assertIn(expected, json.dumps(observed))
                else:
                    self.assertEqual(observed, {})

    def test_silent_failures_and_expected_lookups(self):
        self.assertEqual(self.observe('turn-a', 'grep', '', 'rg absent'), {})
        result = self.invoke('check', '--', sys.executable, '-c', 'raise SystemExit(7)')
        self.assertEqual(result.returncode, 7)
        check = 'python3 .codex/hooks/learning.py check -- python3 failing.py'
        self.assertIn('Exit status 7', json.dumps(self.observe('turn-a', 'silent', result.stdout, check)))

        failure = json.dumps({'reason': 'compiler-message', 'message': {'level': 'error', 'code': {'code': 'E0382'}}})
        self.assertIn('Rust E0382', json.dumps(self.observe('turn-a', 'cargo', failure)))

    def test_worktree_before_the_pilot_uses_main_store_and_excludes_other_repositories(self):
        git = ['git', '-C', self.root]
        subprocess.run([*git, '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
                        'commit', '--allow-empty', '-qm', 'Before pilot'], check=True)
        linked = self.root.parent / 'linked checkout'
        subprocess.run([*git, 'worktree', 'add', '-q', '--detach', linked], check=True)
        cwd = linked / 'subdirectory'
        cwd.mkdir()
        clone = self.root / 'another clone'
        subprocess.run(['git', 'clone', '-q', self.root, clone], check=True)
        hooks = json.loads(Path(__file__).resolve().parents[1].joinpath('hooks.json').read_text())['hooks']

        def dispatch(directory, event, session, **fields):
            payload = dict(hook_event_name=event, cwd=str(directory), session_id=session, turn_id='turn', **fields)
            result = subprocess.run(hooks[event][0]['hooks'][0]['command'], shell=True, cwd=directory,
                                    input=json.dumps(payload), text=True, capture_output=True, check=True)
            return json.loads(result.stdout)

        note = dispatch(cwd, 'PostToolUse', 'author', tool_name='Bash', tool_use_id='compile',
                        tool_input={'command': 'rustc example.rs'}, tool_response='error[E0308]: mismatched types')
        incident = re.search(r'[a-f0-9]{16}', note['hookSpecificOutput']['additionalContext'])[0]
        self.assertIn('learning.py', note['hookSpecificOutput']['additionalContext'])
        self.assertNotIn(incident, json.dumps(dispatch(self.root, 'UserPromptSubmit', 'other-session')))
        check = subprocess.run([sys.executable, self.script, 'check', '--incident', incident, '--',
                                sys.executable, '-c', 'from pathlib import Path; assert Path.cwd().name == "subdirectory"'],
                               cwd=cwd, capture_output=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assert_learned(incident, 'shared-topic', 'When compiling', 'Check the type')
        for directory in (self.root, cwd):
            self.assertIn('shared-topic', json.dumps(dispatch(directory, 'UserPromptSubmit', 'new-session')))
        self.assertFalse((linked / 'Build/codex-learning').exists())
        self.assertEqual(dispatch(clone, 'UserPromptSubmit', 'author'), {})
        self.assertEqual(self.hook('UserPromptSubmit', 'turn', cwd=str(clone)), {})
        self.assertNotEqual(subprocess.run([sys.executable, self.script, 'list'], cwd=clone,
                                          capture_output=True).returncode, 0)

    def test_review_survives_green_checks_and_reaches_other_worktrees(self):
        git = ['git', '-C', self.root, '-c', 'user.name=Test', '-c', 'user.email=test@localhost']
        manual = self.root / 'Guide.md'
        manual.write_text('Use the retired command.\n')
        subprocess.run([*git, 'add', manual], check=True)
        subprocess.run([*git, 'commit', '-qm', 'Publish guide'], check=True)
        before = subprocess.check_output([*git, 'rev-parse', 'HEAD'], text=True).strip()
        linked = self.root.parent / 'review worktree'
        subprocess.run([*git, 'worktree', 'add', '-q', '--detach', linked], check=True)
        self.assertIn('report', json.dumps(self.hook('UserPromptSubmit', 'a', cwd=str(linked))))
        self.assertFalse((self.root / 'Build/codex-learning/learning.sqlite3').exists())
        self.assertEqual(self.observe('a', 'format', {'exit_code': 0, 'output': 'OK'}), {})

        observed = 'The guide directs new users to the retired command.'
        report = self.invoke('report', 'HEAD', 'guide-command', observed)
        self.assertEqual(report.returncode, 0, report.stderr)
        incident = report.stdout.strip()
        self.assertEqual(self.invoke('report', before, 'guide-command', observed).stdout.strip(), incident)
        other = self.invoke('report', before, 'guide-location', 'The index points to an empty section.')
        self.assertEqual(other.returncode, 0, other.stderr)
        self.assertNotEqual(other.stdout.strip(), incident)
        self.assertNotEqual(self.invoke('report', 'absent-ref', 'guide-command', observed).returncode, 0)
        self.assertNotEqual(self.invoke('report', before, 'guide-command', ' ').returncode, 0)
        private = self.observe('a', 'compile', 'error[E0308]: mismatched types')
        private_id = re.search(r'[a-f0-9]{16}', json.dumps(private))[0]
        shared = json.dumps(self.hook('UserPromptSubmit', 'b', cwd=str(linked), session_id='reviewer'))
        self.assertIn(incident, shared)
        self.assertNotIn(private_id, shared)
        self.assertEqual(self.hook('Stop', 'b', session_id='reviewer', stop_hook_active=False), {})

        learn = ('learn', incident, 'guide-command', 'Changing an entry point', 'Follow the printed command.')
        self.assertNotEqual(self.invoke(*learn).returncode, 0)
        self.verify(incident, sys.executable, '-c', 'pass', success=False)
        self.assertNotEqual(self.invoke('confirm-review', incident, before, 'Looks fixed.').returncode, 0)
        self.assertNotEqual(self.invoke(*learn).returncode, 0)
        manual.write_text('Use the current command.\n')
        subprocess.run([*git, 'commit', '-qam', 'Correct guide'], check=True)
        fixed = subprocess.check_output([*git, 'rev-parse', 'HEAD'], text=True).strip()
        evidence = 'Read Guide.md on the fixed revision and followed the current command.'
        self.assertNotEqual(self.invoke('confirm-review', incident, 'absent-ref', evidence).returncode, 0)
        self.assertNotEqual(self.invoke('confirm-review', incident, fixed, ' ').returncode, 0)
        self.assertNotEqual(self.invoke('confirm-review', incident, fixed, observed).returncode, 0)
        confirmed = self.invoke('confirm-review', incident, fixed, evidence)
        self.assertEqual(confirmed.returncode, 0, confirmed.stderr)
        final_evidence = 'Ran the current command from the published guide on the final revision.'
        self.assertEqual(self.invoke('confirm-review', incident, fixed, final_evidence).returncode, 0)
        subprocess.run([*git, 'commit', '--amend', '-qm', 'Correct published guide'], check=True)
        final_revision = subprocess.check_output([*git, 'rev-parse', 'HEAD'], text=True).strip()
        self.assertNotEqual(final_revision, fixed)
        self.assertEqual(self.invoke('confirm-review', incident, final_revision, final_evidence).returncode, 0)
        self.assertEqual(self.invoke(*learn).returncode, 0)
        self.assertNotEqual(self.invoke('confirm-review', incident, fixed, evidence).returncode, 0)
        self.assertEqual(self.invoke('dismiss', other.stdout.strip()).returncode, 0)
        repeated = self.invoke('report', before, 'guide-command', observed)
        self.assertEqual(repeated.stdout.strip(), incident)
        reviews = json.loads(self.invoke('reviews').stdout)
        self.assertEqual(len(reviews), 2)
        finding = next(row for row in reviews if row['id'] == incident)
        self.assertEqual((finding['reviewed_revision'], finding['observed'], finding['disposition']),
                         (before, observed, 'learned'))
        self.assertEqual((finding['corrected_revision'], finding['evidence']), (final_revision, final_evidence))
        self.assertIn('Follow the printed command.', json.dumps(self.hook('UserPromptSubmit', 'c', cwd=str(linked))))

    def test_existing_store_gains_reviews_without_changing_lessons(self):
        note = self.observe('a', 'tool-a', 'error[E0308]: mismatched types')
        incident = re.search(r'[a-f0-9]{16}', json.dumps(note))[0]
        self.verify(incident, sys.executable, '-c', 'pass')
        self.assert_learned(incident, 'old-topic', 'Old context', 'Old prevention')
        before = json.loads(self.invoke('list').stdout)
        with sqlite3.connect(self.root / 'Build/codex-learning/learning.sqlite3') as db:
            db.execute('DROP TABLE IF EXISTS reviews')
        self.assertEqual(json.loads(self.invoke('reviews').stdout), [])
        self.assertEqual(json.loads(self.invoke('list').stdout), before)


if __name__ == '__main__':
    unittest.main()
