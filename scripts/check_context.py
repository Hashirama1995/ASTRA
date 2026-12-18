"""Measure an OpenCode task that requires combining records from a long CI log."""

import argparse
import csv
import json
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import urllib.request
import uuid

from local_ai import (
    AGENT, CLIENT_LOCK, HTTP, KEY, PORT, PROGRESS, REQUEST, agent_environment, exclusive_file,
    read_json, supervise_process_tree,
)


EXPECTED = {
    'revision': '30b7f91ac5e2',
    'failed_gate': 'schema-drift-7f6c',
    'owner_queue': 'data-release-blue-29',
}
INFO = (
    f"release=ORBIT-417 source_revision={EXPECTED['revision']} artifact=warehouse-worker",
    f"release=ORBIT-417 gate={EXPECTED['failed_gate']} verdict=FAIL",
    f"release=ORBIT-417 route_to={EXPECTED['owner_queue']} status=hold",
)
TIMING = re.compile(
    r'\btask (\d+) \|\s*(prompt eval|eval) time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+) tokens'
    r'\s*\(\s*[\d.]+\s*ms per token,\s*([\d.]+) tokens per second\)'
)


def api(path, body=None):
    headers = {'Authorization': f'Bearer {KEY.read_text(encoding="ascii").strip()}'}
    payload = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        payload = json.dumps(body).encode('utf-8')
    url = f'http://127.0.0.1:{PORT["agent"]}{path}'
    with HTTP.open(urllib.request.Request(url, data=payload, headers=headers), timeout=15) as response:
        return json.load(response)


def make_prompt(rows):
    stages = ('resolve', 'build', 'lint', 'integrate', 'publish')
    services = ('catalog', 'billing', 'dispatch', 'inventory', 'reporting', 'accounts', 'metrics')
    positions = dict(zip((rows // 16, rows // 2, rows * 15 // 16), INFO))
    lines = []
    for i in range(rows):
        run = 6000 + i // 7
        lines.append(
            f'ci seq={i:05d} release=FLEET-{run} component={services[i % len(services)]} '
            f'stage={stages[i % len(stages)]} status=pass duration_ms={237 + i * 19 % 8091} artifact=build-{run}'
        )
        if i in positions:
            lines.append(f'ci seq={i:05d} {positions[i]}')
    return (
        'Triage a CI release from this complete mixed log. Use only release ORBIT-417. '
        'Find its source revision, failed gate identifier, and owner queue. These appear at different offsets. '
        'Use the write tool to save incident.json in the current project with exactly the JSON string fields '
        'revision, failed_gate, and owner_queue. Do not write to other files. Confirm briefly after the tool succeeds.\n\n'
        + '\n'.join(lines)
        + '\n\nWrite incident.json for ORBIT-417 now, with its three exact values.\n'
    )


def tokenize(text):
    return len(api('/tokenize', {'content': text})['tokens'])


def timing_from(log):
    requests = {}
    for match in TIMING.finditer(log):
        task, phase, ms, tokens, rate = match.groups()
        requests.setdefault(task, {})[phase] = {
            'milliseconds': float(ms), 'tokens': int(tokens), 'tokens_per_second': float(rate),
        }
    return list(requests.values())


def prompt_agent(project, prompt):
    command = [AGENT / 'runtime' / 'opencode.exe', 'acp']
    with (project / 'opencode.jsonl').open('w', encoding='utf-8') as trace, \
            (project / 'opencode.stderr.log').open('wb') as errors:
        process = subprocess.Popen(command, cwd=project, env=agent_environment(), stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=errors, text=True, encoding='utf-8')
        inbox = queue.Queue()

        def capture():
            for line in process.stdout:
                inbox.put(line)
            inbox.put(None)

        def send(message):
            process.stdin.write(json.dumps({'jsonrpc': '2.0', **message}) + '\n')
            process.stdin.flush()

        def call(id_, method, params, timeout):
            send({'id': id_, 'method': method, 'params': params})
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    line = inbox.get(timeout=max(0, deadline - time.monotonic()))
                except queue.Empty:
                    break
                if line is None:
                    raise RuntimeError(f'OpenCode ACP closed during {method}. See {errors.name}')
                trace.write(line)
                trace.flush()
                message = json.loads(line)
                if message.get('method') == 'session/request_permission':
                    send({'id': message['id'], 'result': {'outcome': {'outcome': 'cancelled'}}})
                if 'method' not in message and message.get('id') == id_:
                    if 'error' in message:
                        raise RuntimeError(f'{method}: {message["error"]}')
                    return message['result']
            raise RuntimeError(f'{method} timed out. See {trace.name}')

        reader = threading.Thread(target=capture, daemon=True)
        reader.start()
        try:
            call(1, 'initialize', {'protocolVersion': 1}, 15)
            session = call(2, 'session/new', {'cwd': str(project), 'mcpServers': []}, 30)
            for number, content in enumerate(prompt if isinstance(prompt, list) else [prompt], 3):
                result = call(number, 'session/prompt', {
                    'sessionId': session['sessionId'], 'prompt': [{'type': 'text', 'text': content}],
                }, 600)
            return result
        finally:
            process.terminate()
            process.wait(timeout=10)
            reader.join(timeout=2)
            process.stdin.close()
            process.stdout.close()


def measure(project, prompt, log):
    gpu = ['nvidia-smi', '--query-gpu=memory.used,memory.free', '--format=csv,noheader,nounits', '-i', '0']
    idle, _ = map(int, subprocess.check_output(gpu, text=True, timeout=5).strip().split(','))
    offset = log.stat().st_size
    path = project / 'vram.csv'
    with path.open('wb') as vram:
        sampler = subprocess.Popen([*gpu, '--loop-ms=250'], stdout=vram, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        started = time.monotonic()
        try:
            result = prompt_agent(project, prompt)
            elapsed = time.monotonic() - started
        finally:
            sampler.terminate()
            sampler.wait(timeout=10)
    with log.open('rb') as handle:
        handle.seek(offset)
        log_slice = handle.read().decode('utf-8', errors='replace')
    (project / 'llama-timing.log').write_text(log_slice, encoding='utf-8')
    samples = []
    for row in csv.reader(path.read_text(encoding='ascii', errors='replace').splitlines()):
        if len(row) == 2 and all(value.strip().isdigit() for value in row):
            samples.append(tuple(map(int, row)))
    if not samples:
        raise RuntimeError(f'nvidia-smi produced no VRAM samples. See {path}')
    return result, elapsed, idle, samples, timing_from(log_slice)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-tokens', type=int, required=True, help='Approximate size before OpenCode adds its prompt')
    args = parser.parse_args()
    request = read_json(REQUEST)
    state = read_json(PROGRESS)
    if (request.get('mode') != 'agent' or state.get('phase') != 'ready'
            or state.get('ticket') != request.get('ticket')):
        raise RuntimeError('Start the requested agent context with LocalAI.ps1 Agent -ServeOnly first.')
    context = api('/props')['default_generation_settings']['n_ctx']
    if context != request['context']:
        raise RuntimeError(f'Expected {request["context"]} context tokens, but llama.cpp reports {context}.')
    if not 1000 <= args.input_tokens <= context - 10000:
        parser.error('Choose an input between 1000 and context minus 10000 tokens for instructions and the reply.')

    estimate = tokenize(make_prompt(100))
    prompt = make_prompt(round(args.input_tokens * 100 / estimate))
    input_tokens = tokenize(prompt)
    project = AGENT / 'checks' / f'context-{context}-{time.strftime("%Y%m%d-%H%M%S")}-{uuid.uuid4().hex[:6]}'
    project.mkdir(parents=True)
    print(f'{context} context, {input_tokens} user tokens. Evidence: {project}', flush=True)

    with exclusive_file(CLIENT_LOCK):
        supervise_process_tree()
        response, elapsed, idle, samples, requests = measure(project, prompt, Path(state['log']))
    output = project / 'incident.json'
    passed = response['stopReason'] == 'end_turn' and output.exists() and read_json(output) == EXPECTED
    largest = max((timing for timing in requests if 'prompt eval' in timing),
                  default={}, key=lambda timing: timing['prompt eval']['tokens'])
    data = {
        'passed': passed, 'context': context, 'user_tokens': input_tokens, 'elapsed_seconds': round(elapsed, 2),
        'idle_vram_mib': idle, 'peak_vram_mib': max(used for used, free in samples),
        'minimum_free_vram_mib': min(free for used, free in samples),
        'largest_request': largest, 'opencode_usage': response.get('usage'), 'server_log': state['log'],
    }
    (project / 'result.json').write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(data, indent=2))
    if not (passed and largest):
        raise SystemExit(f'Benchmark failed. See {project}')


if __name__ == '__main__':
    main()
