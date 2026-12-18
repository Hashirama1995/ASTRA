"""Check real OpenCode read, skill, edit, and shell tool execution."""

import json
import subprocess
import sys
import time
import uuid

from local_ai import AGENT, CLIENT_LOCK, REQUEST, agent_environment, exclusive_file, model_for, probe, read_json


def run(project, model, label, prompt):
    args = [AGENT / 'runtime' / 'opencode.exe', '--standalone', 'run', '--archived',
            '--format', 'json', '--model', model, '--', prompt]
    started = time.monotonic()
    result = subprocess.run(args, cwd=project, env=agent_environment(), stdin=subprocess.DEVNULL,
                            capture_output=True, encoding='utf-8', errors='replace', timeout=240)
    trace = project / f'{label}.jsonl'
    trace.write_text(result.stdout, encoding='utf-8')
    if result.returncode:
        raise RuntimeError(f'OpenCode failed ({result.returncode}): {result.stderr}. Trace: {trace}')
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    tools = [event['part'] for event in events if event['type'] == 'tool_use']
    tools = [part for part in tools if part['state']['status'] == 'completed']
    answer = ''.join(event['part']['text'] for event in events if event['type'] == 'text').strip()
    print(f'{label}: {time.monotonic() - started:.1f} s, tools {", ".join(part["tool"] for part in tools)}', flush=True)
    return tools, answer


def check(project, context):
    nonce = 'local-' + uuid.uuid4().hex
    (project / 'probe.txt').write_text(nonce + '\n', encoding='ascii')
    model = model_for(context)
    tools, answer = run(project, model, 'read', 'Use the read tool to read probe.txt. Return only the exact content.')
    if answer != nonce or not any(part['tool'] == 'read' for part in tools):
        raise RuntimeError('Read check failed: expected a read call and the exact nonce.')

    # Allow just this test command in the disposable fixture, leaving shell
    # approval rules in effect for all other commands and projects.
    (project / 'opencode.json').write_text(json.dumps({'permissions': [
        {'action': 'shell', 'resource': 'python -B -m unittest -v', 'effect': 'allow'},
    ]}), encoding='utf-8')
    (project / 'rectangle.py').write_text('def area(width, height):\n    return width + height\n', encoding='ascii')
    (project / 'test_rectangle.py').write_text(
        'import unittest\nfrom rectangle import area\n\n'
        'class RectangleTest(unittest.TestCase):\n'
        '    def test_area(self):\n        self.assertEqual(area(3, 4), 12)\n\n'
        '    def test_zero_width(self):\n        self.assertEqual(area(0, 4), 0)\n', encoding='ascii')
    test_contents = (project / 'test_rectangle.py').read_bytes()
    prompt = ('Load the git-review skill using the skill tool, then use your file tools to inspect rectangle.py. '
              'Fix the formula for rectangle area by editing rectangle.py. Leave test_rectangle.py unchanged. '
              'Use the shell tool to run exactly this command once: python -B -m unittest -v. '
              'Summarize what you verified.')
    tools, _ = run(project, model, 'edit-and-test', prompt)
    completed = {part['tool'] for part in tools}
    shell_output = '\n'.join(str(part['state'].get('output', '')) for part in tools if part['tool'] in ('shell', 'bash'))
    result = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v'], cwd=project,
                            capture_output=True, text=True, timeout=15)
    if ('skill' not in completed or not completed.intersection({'edit', 'write', 'patch', 'apply_patch'})
            or 'Ran 2 tests' not in shell_output or 'OK' not in shell_output or result.returncode):
        raise RuntimeError(f'Skill, edit or agent-run tests failed. Inspect {project / "edit-and-test.jsonl"}.')
    if (project / 'test_rectangle.py').read_bytes() != test_contents:
        raise RuntimeError('The fixture tests were changed.')
    print(f'PASS: read, skill, edit, and two tests. Traces: {project}')


def main():
    request = read_json(REQUEST)
    if request.get('mode') != 'agent' or not probe('agent'):
        raise RuntimeError('Start llama.cpp with LocalAI.ps1 Agent -ServeOnly before the check.')
    project = AGENT / 'checks' / f'agent-{time.strftime("%Y%m%d-%H%M%S")}-{uuid.uuid4().hex[:6]}'
    project.mkdir(parents=True)
    with exclusive_file(CLIENT_LOCK):
        check(project, request['context'])


if __name__ == '__main__':
    main()
