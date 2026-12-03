import json
from pathlib import Path
import re
import shutil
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
        self.assertEqual(dispatch(self.root, 'UserPromptSubmit', 'other-session'), {})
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


if __name__ == '__main__':
    unittest.main()
