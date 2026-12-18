"""Bound the lifetime of a single OpenCode client and watch completed file calls."""
import json
from pathlib import Path
import subprocess
import sys
import time

import local_ai as server


class ReadGuard:
    def __init__(self):
        self.edited = False
        self.reads = []
        self.seen = set()
        self.repeated = 0

    def observe(self, event):
        if event.get('type') != 'tool_use':
            return False
        part = event['part']
        state = part['state']
        if state['status'] != 'completed':
            return False
        if part['tool'] in ('edit', 'write', 'patch', 'apply_patch'):
            self.edited = True
            self.reads.clear()
            self.seen.clear()
            self.repeated = 0
        if part['tool'] != 'read':
            return False
        params = state.get('input', {})
        path = params.get('path') or params.get('filePath')
        if not path:
            return False
        key = (str(path).casefold(), params.get('offset', 1), params.get('limit'))
        # Catch cycles across many files, without penalizing forward pagination.
        if key in self.seen:
            self.repeated += 1
        self.seen.add(key)
        if self.repeated >= 2 and len(self.seen)+self.repeated >= 18 and len({k[0] for k in self.seen}) >= 3:
            return True
        self.reads.append(key)
        self.reads = self.reads[-12:]
        if self.reads.count(key) >= 4:
            return True
        paths = [k[0] for k in self.reads]
        # Distinct forward reads of a long file are useful, even after edits.
        return (self.edited and len(paths) >= 10 and len(set(paths)) >= 3
                and len(paths)-len(set(paths)) >= 3 and len(set(self.reads)) < len(paths)
                and any(paths.count(p)>=3 for p in set(paths)))


def events(stream):
    while True:
        pos = stream.tell()
        line = stream.readline()
        if not line.endswith(b'\n'):
            stream.seek(pos)
            return
        if line.startswith(b'{'):
            yield json.loads(line)


def ensure_server(ticket):
    if ticket:
        state=server.read_json(server.PROGRESS)
        if state.get('ticket')!=ticket or state.get('phase')!='ready' or not server.running():
            raise RuntimeError(state.get('error') or 'Trial server stopped or changed')


def watch(cmd, work, trace, env, deadline, ticket=None):
    guard = ReadGuard()
    ensure_server(ticket)
    # The helper owns a nested Windows job. Its exit also stops OpenCode children.
    wrapper = [sys.executable, '-B', str(Path(__file__).resolve()), *cmd]
    with trace.open('wb') as out, trace.with_suffix('.stderr').open('wb') as err, trace.open('rb') as stream:
        with subprocess.Popen(wrapper, cwd=work, env=env, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err) as process:
            try:
                while process.poll() is None:
                    ensure_server(ticket)
                    if time.monotonic() >= deadline:
                        return 'timeout'
                    if any(guard.observe(e) for e in events(stream)):
                        return 'read-loop'
                    time.sleep(.25)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
            if process.returncode:
                raise RuntimeError(f'OpenCode failed ({process.returncode}), see {trace}')
    return None


if __name__ == '__main__':
    server.supervise_process_tree()
    raise SystemExit(subprocess.call(sys.argv[1:]))
