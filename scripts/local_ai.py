"""Start exactly one local inference server on Windows."""

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / '.local-ai'
REQUEST = STATE / 'request.json'
PROGRESS = STATE / 'status.json'
RUNTIME_LOCK = STATE / 'gpu.lock'
CLIENT_LOCK = STATE / 'client.lock'
LLAMA = ROOT / '01-local-llm'
AGENT = ROOT / '02-opencode'
COMFY = ROOT / '03-comfyui'
KEY = STATE / 'llama.key'
PORT = {'agent': 9931, 'image': 8188}
DEFAULT_CONTEXT = 32768
CONTEXT_MODELS = {8192: 'local/qwen-8k', DEFAULT_CONTEXT: 'local/qwen', 65536: 'local/qwen-64k'}
START_TIMEOUT = 180
STOP_TIMEOUT = 30
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))

kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                               ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel.CreateJobObjectW.restype = wintypes.HANDLE
kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
kernel.GetCurrentProcess.restype = wintypes.HANDLE


class LockBusy(RuntimeError):
    pass


@contextmanager
def exclusive_file(path, timeout=0):
    """Use Windows sharing rules. The lock lasts as long as any inherited handle."""
    deadline = time.monotonic() + timeout
    while True:
        handle = kernel.CreateFileW(str(path), 0xC0000000, 0, None, 4, 0x80, None)
        if handle != ctypes.c_void_p(-1).value:
            break
        error = ctypes.get_last_error()
        if error not in (32, 33):
            raise ctypes.WinError(error)
        if time.monotonic() >= deadline:
            raise LockBusy(f'Lock in use: {path.name}')
        time.sleep(0.1)
    try:
        yield handle
    finally:
        kernel.CloseHandle(handle)


class BasicJobLimits(ctypes.Structure):
    _fields_ = [('process_time', ctypes.c_longlong), ('job_time', ctypes.c_longlong),
                ('flags', wintypes.DWORD), ('min_working_set', ctypes.c_size_t),
                ('max_working_set', ctypes.c_size_t), ('active_process_limit', wintypes.DWORD),
                ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD),
                ('scheduling_class', wintypes.DWORD)]


class ExtendedJobLimits(ctypes.Structure):
    _fields_ = [('basic', BasicJobLimits), ('io_counters', ctypes.c_ulonglong * 6),
                ('process_memory', ctypes.c_size_t), ('job_memory', ctypes.c_size_t),
                ('peak_process_memory', ctypes.c_size_t), ('peak_job_memory', ctypes.c_size_t)]


def supervise_process_tree():
    """Children are born into the supervisor's job and die if it crashes."""
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedJobLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        error = ctypes.get_last_error()
        kernel.CloseHandle(job)
        raise ctypes.WinError(error)
    # Keep the non-inheritable handle open until Windows closes it at supervisor exit.


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}


def write_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data), encoding='utf-8')
    for attempt in range(10):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


def local_paths(base, paths):
    env = os.environ.copy()
    for name, relative in paths.items():
        directory = base / relative
        directory.mkdir(parents=True, exist_ok=True)
        env[name] = str(directory)
    return env


def agent_environment():
    env = local_paths(AGENT, {
        'XDG_CONFIG_HOME': 'profile/config', 'XDG_DATA_HOME': 'profile/data',
        'XDG_CACHE_HOME': 'profile/cache', 'XDG_STATE_HOME': 'profile/state',
        'OPENCODE_TEST_HOME': 'profile/home', 'TEMP': 'temp', 'TMP': 'temp',
        'NPM_CONFIG_CACHE': 'profile/cache/npm', 'PIP_CACHE_DIR': 'profile/cache/pip',
        'DOTNET_CLI_HOME': 'profile/data/dotnet', 'NUGET_PACKAGES': 'profile/cache/nuget',
    })
    env['PATH'] = str(Path(sys.executable).parent) + os.pathsep + env.get('PATH', '')
    env['OPENCODE_DB'] = str(AGENT / 'profile' / 'data' / 'opencode.db')
    env['LOCAL_AI_LLAMA_KEY'] = KEY.read_text(encoding='ascii').strip() if KEY.exists() else 'inactive'
    env['LOCAL_AI_OPENCODE_MODEL'] = model_for(read_json(REQUEST).get('context', DEFAULT_CONTEXT))
    return env


def model_for(context):
    return CONTEXT_MODELS[context]


def require_files(paths, component):
    for path in paths:
        if not path.is_file():
            raise RuntimeError(f'Missing {path}. Run Install-LocalAI.ps1 -Component {component}.')


def server_command(mode, request):
    if mode == 'agent':
        exe = LLAMA / 'runtime' / 'llama-server.exe'
        quant = 'Q6_K' if request.get('dual') == 'Q6' else 'Q4_K_M'
        model = LLAMA / 'models' / f'Qwen3.8-27B-{quant}.gguf'
        require_files((exe, model), 'Llama')
        env = local_paths(LLAMA, {'LLAMA_CACHE': 'cache/llama', 'CUDA_CACHE_PATH': 'cache/cuda',
                                  'TEMP': 'temp', 'TMP': 'temp'})
        args = [exe, '-m', model, '--alias', 'qwen3.8-27b', '--load-mode', 'dio',
                '-c', str(request['context']), '-ngl', 'all', '-np', '1',
                '--host', '127.0.0.1', '--port', '9931', '--cors-origins', 'localhost',
                '--api-key-file', KEY]
        profile=request.get('dual') or ''
        if profile in ('Solo64','SoloSpec','DualDraft8','DualDraft12','DualDraft16'):
            profile='Bench-100-'+{'Solo64':'plain','SoloSpec':'ngram','DualDraft8':'draft8','DualDraft12':'draft12','DualDraft16':'draft16'}[profile]
        if profile.startswith('Bench-'):
            layout,spec=profile[6:].split('-')
            draft=layout=='100' and spec in ('draft2','draft4','draft8','draft12','draft16')
            if layout not in ('100','94','90','85','80','77') or (not draft and spec not in ('plain','ngram')):
                raise ValueError('Unknown benchmark profile')
            args.extend(['-lv','4'])
            if draft:
                small=LLAMA/'models'/'Qwen3.5-0.8B-Q4_K_M.gguf'
                require_files((small,), 'Draft')
                env.pop('CUDA_VISIBLE_DEVICES',None)
                args.extend(['--device','CUDA0','--spec-type','draft-simple',
                             '--spec-draft-model',small,'--spec-draft-device','CUDA1',
                             '--spec-draft-ngl','all','--spec-draft-n-max',spec[5:],
                             '--spec-draft-sampling','greedy'])
            elif layout=='100':
                env['CUDA_VISIBLE_DEVICES']='0'
            else:
                args.extend(['--split-mode','layer','--tensor-split',layout+','+str(100-int(layout))])
            if spec=='ngram':
                args.extend(['--spec-type','ngram-simple','--spec-ngram-simple-size-n','4','--spec-ngram-simple-size-m','8'])
        elif profile == 'Single':
            env['CUDA_VISIBLE_DEVICES'] = '0'
        elif request.get('dual'):
            args.extend(['--split-mode', 'layer', '--tensor-split', '94,6' if request['dual']=='Palit94' else '77,23'])
        if request.get('budget'):
            args.extend(['--reasoning-budget', str(request['budget'])])
        if request.get('direct'):
            args.extend(['--reasoning', 'off'])
        if request.get('kv8'):
            args.extend(['-fa', 'on', '-ctk', 'q8_0', '-ctv', 'q8_0'])
        return args, LLAMA, env

    runtime = COMFY / 'runtime'
    exe = runtime / 'python_embeded' / 'python.exe'
    script = runtime / 'ComfyUI' / 'main.py'
    require_files((exe, script), 'ComfyUI')
    env = local_paths(COMFY, {'TEMP': 'temp', 'TMP': 'temp', 'CUDA_CACHE_PATH': 'cache/cuda',
                             'HF_HOME': 'cache/huggingface', 'TORCH_HOME': 'cache/torch',
                             'PYTHONPYCACHEPREFIX': 'cache/pycache', 'XDG_CACHE_HOME': 'cache/xdg'})
    args = [exe, '-s', script, '--windows-standalone-build', '--listen', '127.0.0.1',
            '--port', '8188', '--disable-auto-launch', '--disable-all-custom-nodes',
            '--disable-assets', '--offline', '--base-directory', COMFY,
            '--temp-directory', COMFY / 'temp']
    if request['lowvram']:
        args.append('--lowvram')
    return args, runtime, env


def check_ports():
    for port in PORT.values():
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind(('127.0.0.1', port))
            except OSError as error:
                raise RuntimeError(f'Cannot reserve 127.0.0.1:{port}. Close any server started outside LocalAI. {error}') from error


def probe(mode):
    endpoint = '/health' if mode == 'agent' else '/system_stats'
    try:
        with HTTP.open(f'http://127.0.0.1:{PORT[mode]}{endpoint}', timeout=2) as response:
            data = json.load(response)
            return data.get('status') == 'ok' if mode == 'agent' else bool(data.get('devices'))
    except (OSError, ValueError):
        return False


def worker(ticket):
    with exclusive_file(RUNTIME_LOCK) as gpu_lock:
        request = read_json(REQUEST)
        if request.get('ticket') != ticket:
            return
        mode = request['mode']
        logdir = (LLAMA if mode == 'agent' else COMFY) / 'logs'
        logdir.mkdir(parents=True, exist_ok=True)
        log = logdir / f'{mode}-{time.strftime("%Y%m%d-%H%M%S")}-{ticket[:6]}.log'
        state = dict(request, phase='starting', supervisor=os.getpid(), log=str(log))
        write_json(PROGRESS, state)
        process = None
        try:
            supervise_process_tree()
            check_ports()
            args, cwd, env = server_command(mode, request)
            guard = None
            if request.get('dual'):
                from dual_sensors import Guard
                guard = Guard(log.with_suffix('.csv'), request.get('duration', 0))
                if request['dual'] in ('Solo64','SoloSpec','DualDraft8','DualDraft12','DualDraft16') or (request['dual'] in ('Palit94','Palit77') and os.environ.get('LOCAL_INF_UV_CHECK')=='1'):
                    guard.uv_check=True
                    guard.palit105=not request.get('duration') and os.environ.get('LOCAL_INF_PALIT105')=='1' 
                guard.check()
            # Keep the lock in the server too, including while Windows tears
            # down the Job Object after an unexpected supervisor exit.
            startup = subprocess.STARTUPINFO(lpAttributeList={'handle_list': [gpu_lock]})
            with log.open('wb') as output:
                os.set_handle_inheritable(gpu_lock, True)
                try:
                    process = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                               stdout=output, stderr=subprocess.STDOUT, startupinfo=startup,
                                               creationflags=subprocess.CREATE_NO_WINDOW)
                finally:
                    os.set_handle_inheritable(gpu_lock, False)
                state['pid'] = process.pid
                write_json(PROGRESS, state)
                deadline = time.monotonic() + START_TIMEOUT
                while read_json(REQUEST).get('ticket') == ticket:
                    if guard:
                        guard.check()
                    code = process.poll()
                    if code is not None:
                        raise RuntimeError(f'Server exited with code {code}. See {log}')
                    if state['phase'] == 'starting':
                        if probe(mode):
                            state['phase'] = 'ready'
                            write_json(PROGRESS, state)
                        elif time.monotonic() >= deadline:
                            raise RuntimeError(f'Server did not become ready. See {log}')
                    time.sleep(0.25)
                state['phase'] = 'stopped'
        except Exception as error:
            state.update(phase='failed', error=str(error))
        finally:
            if process is not None and process.poll() is None:
                state['terminate_requested_ns'] = time.time_ns()
                process.terminate()
                process.wait(timeout=STOP_TIMEOUT)
                state['terminated_ns'] = time.time_ns()
            write_json(PROGRESS, state)


def running():
    try:
        with exclusive_file(RUNTIME_LOCK):
            return False
    except LockBusy:
        return True


def stop():
    REQUEST.unlink(missing_ok=True)
    try:
        with exclusive_file(RUNTIME_LOCK, STOP_TIMEOUT), exclusive_file(CLIENT_LOCK, STOP_TIMEOUT):
            pass
    except LockBusy as error:
        raise RuntimeError('The running server did not release its lock. Check Status and the server log.') from error


def start(mode, context, lowvram, switch, direct=False, kv8=False, budget=0, dual=None, duration=0):
    request = read_json(REQUEST)
    same = (not dual and not request.get('dual') and request.get('mode') == mode and
            request.get('budget', 0) == budget and
            request.get('direct', False) == direct and request.get('kv8', False) == kv8 and
            (request.get('context') == context if mode == 'agent' else request.get('lowvram') == lowvram))
    if running():
        if same:
            return wait_ready(request['ticket'])
        if not switch:
            raise RuntimeError('A server already holds the GPU lock. Use Stop first or pass -Switch explicitly.')
        stop()
    ticket = uuid.uuid4().hex
    if mode == 'agent' and not KEY.exists():
        KEY.write_text(secrets.token_urlsafe(32) + '\n', encoding='ascii')
    write_json(REQUEST, {'ticket': ticket, 'mode': mode, 'context': context, 'lowvram': lowvram,
                         'direct': direct, 'kv8': kv8, 'budget':budget, 'dual':dual, 'duration':duration})
    env = local_paths(STATE, {'TEMP': 'temp', 'TMP': 'temp'})
    with (STATE / 'supervisor.log').open('ab') as log:
        process = subprocess.Popen([sys.executable, '-B', __file__, 'worker', '--ticket', ticket],
                                   cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        return wait_ready(ticket, process)
    except Exception:
        stop()
        raise


def wait_ready(ticket, supervisor=None):
    deadline = time.monotonic() + START_TIMEOUT + 5
    while time.monotonic() < deadline:
        state = read_json(PROGRESS)
        if state.get('ticket') == ticket:
            if state['phase'] == 'ready' and running():
                return state
            if state['phase'] == 'failed':
                raise RuntimeError(state['error'])
        if supervisor is not None and supervisor.poll() is not None:
            raise RuntimeError(f'Launcher exited before startup. See {STATE / "supervisor.log"}.')
        time.sleep(0.25)
    raise RuntimeError(f'Waiting for startup timed out. See {STATE / "supervisor.log"}.')


def project_path(value):
    project = Path(value).resolve() if value else AGENT / 'workspace'
    if not project.is_relative_to(ROOT):
        raise RuntimeError(f'Project must be inside {ROOT}.')
    if not value:
        project.mkdir(parents=True, exist_ok=True)
    if project == ROOT or not project.is_dir():
        raise RuntimeError('Select an existing project directory inside the workspace.')
    return project


def client(args, cwd, ticket=None):
    exe = AGENT / 'runtime' / 'opencode.exe'
    require_files((exe,), 'OpenCode')
    env = agent_environment()
    if ticket is None:
        return subprocess.call([exe, *args], cwd=cwd, env=env)
    with exclusive_file(CLIENT_LOCK):
        if read_json(REQUEST).get('ticket') != ticket or not running():
            raise RuntimeError('The agent was stopped before the OpenCode client could start.')
        supervise_process_tree()
        with subprocess.Popen([exe, '--standalone', *args], cwd=cwd, env=env) as process:
            try:
                while process.poll() is None:
                    if read_json(REQUEST).get('ticket') != ticket or not running():
                        process.terminate()
                        return 0
                    time.sleep(0.25)
                return process.returncode
            except KeyboardInterrupt:
                process.terminate()
                return 130


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['agent', 'run', 'image', 'stop', 'status', 'agentpaths', 'worker'])
    parser.add_argument('--context', type=int, choices=CONTEXT_MODELS, default=DEFAULT_CONTEXT)
    parser.add_argument('--project')
    parser.add_argument('--serve-only', action='store_true')
    parser.add_argument('--switch', action='store_true')
    parser.add_argument('--lowvram', action='store_true')
    parser.add_argument('--direct', action='store_true')
    parser.add_argument('--kv8', action='store_true')
    parser.add_argument('--ticket', help=argparse.SUPPRESS)
    args = parser.parse_args()
    STATE.mkdir(exist_ok=True)
    if args.action == 'worker':
        worker(args.ticket)
        return 0
    if args.action == 'agentpaths':
        return client(['debug', 'paths'], project_path(args.project))
    if args.action == 'status':
        active = running()
        state = read_json(PROGRESS)
        print(json.dumps({'active': active, 'last': state}, indent=2))
        return 0
    prompt = None
    if args.action == 'run':
        prompt = sys.stdin.buffer.read().decode('utf-8-sig').strip() if not sys.stdin.isatty() else ''
        if not prompt:
            raise RuntimeError('Supply a task with LocalAI.ps1 Run -Prompt "...".')
    project = None
    if args.action == 'run' or (args.action == 'agent' and not args.serve_only):
        project = project_path(args.project)
        require_files((AGENT / 'runtime' / 'opencode.exe',), 'OpenCode')
    mode = 'agent' if prompt else args.action
    with exclusive_file(STATE / 'control.lock'):
        if args.action == 'stop':
            stop()
            print('Local inference stopped.')
            return 0
        if mode != 'agent' and (args.direct or args.kv8):
            parser.error('Direct and KV8 are agent options')
        state = start(mode, args.context, args.lowvram, args.switch, args.direct, args.kv8)
    print(f'{mode} ready at http://127.0.0.1:{PORT[mode]}', flush=True)
    print(f'Log: {state["log"]}', flush=True)
    if project:
        model = ['--model', model_for(args.context)]
        arguments = ['run', '--archived', *model, '--', prompt] if prompt else []
        return client(arguments, project, state['ticket'])
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as exc:
        print(f'LocalAI: {exc}', file=sys.stderr, flush=True)
        sys.exit(1)
