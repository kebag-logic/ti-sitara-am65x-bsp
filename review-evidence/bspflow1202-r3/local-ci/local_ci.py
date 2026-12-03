#!/usr/bin/env python3
"""Signed local CI: run every GitHub workflow job of a repository locally, record a canonical manifest, sign it, verify it.

Every build is validated locally under a signature, and a reviewer checks that the signature matches. The
manifest follows one signature design (subject, definitions, environment, plan, execution, results; timing
excluded from what is compared).

  local_ci.py run     --repo-dir DIR --head SHA --base SHA --out DIR [--events push,pull_request]
                      [--python PY] [--jobs N] [--repository OWNER/REPO]
  local_ci.py sign    --out DIR --key KEY
  local_ci.py verify  --out DIR --allowed-signers FILE --repo-dir DIR --head SHA --base SHA
  local_ci.py compare A/manifest.json B/manifest.json

What a run does, per event:
  push:          the job checks out HEAD.
  pull_request:  the job checks out the merge of HEAD into BASE (git merge-tree, as GitHub's refs/pull/N/merge).
Each job (and each matrix leg) runs in its own fresh clone with its own HOME and RUNNER_TEMP. run: steps run with
`bash --noprofile --norc -eo pipefail`, like a hosted runner. Supported uses: checkout (the clone), setup-python (a
venv from --python; the minor version must match), setup-node (the host node; the requested version must match),
upload-artifact and download-artifact (a local artifact store). Any other action, expression, `if:` condition,
`include`/`exclude` matrix or `services`/`container` is REFUSED by name: the tool never silently skips a step.
"""
from __future__ import annotations

import argparse, concurrent.futures as cf, fnmatch, glob, hashlib, json, os, platform, re, shutil, signal, subprocess
import sys, time
from pathlib import Path

import yaml

# The runner's identity is the code that runs, read once at start. Re-reading __file__ when the
# manifest was written (and copying it at sign time) once bound a run to a later edit of this file.
RUNNER_BYTES = Path(__file__).read_bytes()

SCHEMA = 'milan-local-ci/1'
NAMESPACE = 'milan-local-ci'
SIGNER = 'milan-local-ci'
COMPARED = ('schema', 'subject', 'definitions', 'environment', 'plan', 'execution', 'result')


class Refusal(Exception):
    pass


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def canonical(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False) + '\n').encode()


def git(repo, *args, text=True):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=text).stdout


# ---------------------------------------------------------------------------------------------------------------- plan
def workflow_files(repo, commit):
    names = git(repo, 'ls-tree', '--name-only', f'{commit}:.github/workflows').split()
    return sorted(n for n in names if n.endswith(('.yml', '.yaml')))


def load_workflow(repo, commit, name):
    raw = git(repo, 'show', f'{commit}:.github/workflows/{name}', text=False)
    return raw, yaml.safe_load(raw)


def triggers(doc):
    on = doc.get(True, doc.get('on'))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    return set(on or {})


def legs_of(job):
    matrix = (job.get('strategy') or {}).get('matrix')
    if not matrix:
        return [{}]
    if not isinstance(matrix, dict) or set(matrix) & {'include', 'exclude'}:
        raise Refusal('matrix include/exclude is not supported')
    combos = [{}]
    for key in sorted(matrix):
        combos = [dict(c, **{key: v}) for c in combos for v in matrix[key]]
    return combos


def leg_id(wf, job, combo):
    return f'{wf}:{job}' + (''.join(f'[{k}={combo[k]}]' for k in sorted(combo)) if combo else '')


def step_record(step):
    if 'run' in step:
        return {'name': step.get('name', ''), 'kind': 'run', 'digest': sha256_bytes(step['run'].encode()),
                'with': None}
    return {'name': step.get('name', ''), 'kind': 'uses', 'digest': step.get('uses'),
            'with': {k: str(v) for k, v in sorted((step.get('with') or {}).items())}}


# Keys the runner implements, everything else refused by name. Silently ignoring a key
# (step timeout-minutes, defaults, job outputs) would run something other than the workflow says.
WORKFLOW_KEYS = {'name', 'on', True, 'permissions', 'concurrency', 'env', 'jobs'}
JOB_KEYS = {'name', 'runs-on', 'timeout-minutes', 'strategy', 'needs', 'env', 'permissions', 'steps'}
STEP_KEYS = {'name', 'id', 'uses', 'with', 'run', 'shell', 'env', 'working-directory'}
# action -> (inputs implemented, inputs with no effect on a cold leg: recorded in the step log, never applied)
ACTION_INPUTS = {'actions/checkout': ({'fetch-depth', 'persist-credentials'}, set()),
                 'actions/setup-python': ({'python-version'}, {'cache', 'cache-dependency-path'}),
                 'actions/setup-node': ({'node-version'}, {'cache', 'cache-dependency-path'}),
                 'actions/upload-artifact': ({'name', 'path', 'if-no-files-found'}, set()),
                 'actions/download-artifact': ({'name', 'path', 'pattern', 'merge-multiple'}, set())}


def plan_for(repo, commit, event):
    definitions, plan = {}, {}
    for name in workflow_files(repo, commit):
        raw, doc = load_workflow(repo, commit, name)
        definitions[name] = sha256_bytes(raw)
        for bad in sorted(map(str, set(doc) - WORKFLOW_KEYS)):
            raise Refusal(f'{name}: workflow-level `{bad}` is not supported')
        if event not in triggers(doc):
            continue
        for job_name in sorted(doc.get('jobs') or {}):
            job = doc['jobs'][job_name]
            for bad in sorted(set(job) - JOB_KEYS):
                raise Refusal(f'{name}:{job_name}: job-level `{bad}` is not supported')
            for i, step in enumerate(job.get('steps') or []):
                for bad in sorted(set(step) - STEP_KEYS):
                    raise Refusal(f'{name}:{job_name} step {i}: step-level `{bad}` is not supported')
                action = step.get('uses', '').split('@')[0]
                if action in ACTION_INPUTS:
                    done, no_effect = ACTION_INPUTS[action]
                    for bad in sorted(set(step.get('with') or {}) - done - no_effect):
                        raise Refusal(f'{name}:{job_name} step {i}: {action} input `{bad}` is not supported')
            needs = job.get('needs') or []
            needs = [needs] if isinstance(needs, str) else list(needs)
            for combo in legs_of(job):
                plan[leg_id(name, job_name, combo)] = {
                    'workflow': name, 'job': job_name, 'matrix': {k: str(v) for k, v in combo.items()},
                    'needs': sorted(needs), 'timeout_minutes': int(job.get('timeout-minutes', 360)),
                    'steps': [step_record(s) for s in job.get('steps') or []]}
    return definitions, plan


def merge_commit(mirror, head, base):
    """A deterministic merge of head into base, like refs/pull/N/merge: same tree, fixed identity and dates."""
    tree = subprocess.run(['git', '-C', str(mirror), 'merge-tree', '--write-tree', base, head], capture_output=True,
                          text=True)
    if tree.returncode != 0:
        raise Refusal(f'head does not merge cleanly into base:\n{tree.stdout[-2000:]}')
    tree = tree.stdout.split()[0]
    env = dict(os.environ, GIT_AUTHOR_NAME='local-ci', GIT_AUTHOR_EMAIL='local-ci@invalid',
               GIT_COMMITTER_NAME='local-ci', GIT_COMMITTER_EMAIL='local-ci@invalid',
               GIT_AUTHOR_DATE='1970-01-01T00:00:00Z', GIT_COMMITTER_DATE='1970-01-01T00:00:00Z')
    commit = subprocess.run(['git', '-C', str(mirror), 'commit-tree', tree, '-p', base, '-p', head, '-m',
                             f'Merge {head} into {base}'], check=True, capture_output=True, text=True,
                            env=env).stdout.strip()
    return commit, tree


# ----------------------------------------------------------------------------------------------------------- execution
EXPR = re.compile(r'\$\{\{\s*(.*?)\s*\}\}')
# Hosted runners keep RUNNER_TEMP short. Under <out>/work/<event>/<leg> it was ~90 characters, and a
# browser's Unix socket below it passed the 107-byte sun_path limit (Chrome aborted in a docs job). Each leg's
# root is a short directory under --leg-root named from (out, event, leg) instead. No host path is written in this
# file: the evidence archive redacts host paths, and a redacted runner no longer matches its own recorded digest.


class Leg:
    def __init__(self, ctx, event, lid, spec):
        self.ctx, self.event, self.lid, self.spec = ctx, event, lid, spec
        safe = re.sub(r'[^A-Za-z0-9_.=-]+', '_', lid)
        self.root = ctx.leg_root / hashlib.sha256(f'{ctx.out}\0{event}\0{lid}'.encode()).hexdigest()[:8]
        self.repo = self.root / 'repo'
        self.logs = ctx.out / 'logs' / event / safe
        self.path_prepend: list[str] = []
        self.env_file_vars: dict[str, str] = {}

    def expr(self, text):
        def value(e):
            alts = [a.strip() for a in e.split('||')]
            for a in alts:
                v = self.lookup(a)
                if v:
                    return v
            return ''
        return EXPR.sub(lambda m: value(m.group(1)), str(text))

    def lookup(self, a):
        c = self.ctx
        table = {
            'github.workspace': str(self.repo), 'github.sha': c.commits[self.event], 'github.event_name': self.event,
            'runner.temp': str(self.root / 'tmp'), 'github.token': c.token, 'github.run_id': c.run_id,
            'github.event.pull_request.base.sha': c.base if self.event == 'pull_request' else '',
            'github.event.before': c.base if self.event == 'push' else '',
        }
        if a.startswith('matrix.'):
            k = a[len('matrix.'):]
            if k not in self.spec['matrix']:
                raise Refusal(f'{self.lid}: unknown matrix key {k}')
            return self.spec['matrix'][k]
        if a in table:
            return table[a]
        raise Refusal(f'{self.lid}: unsupported expression ${{{{ {a} }}}}')

    def base_env(self):
        c = self.ctx
        env = {
            'PATH': os.pathsep.join(self.path_prepend + [c.system_path]), 'HOME': str(self.root / 'home'),
            'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'CI': 'true', 'GITHUB_ACTIONS': 'true', 'RUNNER_OS': 'Linux',
            'RUNNER_TEMP': str(self.root / 'tmp'), 'TMPDIR': str(self.root / 'tmp'),
            'GITHUB_WORKSPACE': str(self.repo), 'GITHUB_EVENT_NAME': self.event, 'GITHUB_SHA': c.commits[self.event],
            'GITHUB_REPOSITORY': c.repository, 'GITHUB_RUN_ID': c.run_id, 'GITHUB_RUN_ATTEMPT': '1',
            'GITHUB_ENV': str(self.root / 'github_env'),
            'GITHUB_PATH': str(self.root / 'github_path'), 'GITHUB_OUTPUT': str(self.root / 'github_output'),
            'GITHUB_STEP_SUMMARY': str(self.root / 'step_summary'), 'GITHUB_TOKEN': c.token, 'GH_TOKEN': c.token,
        }
        doc_env = c.workflow_env[(self.event, self.spec['workflow'])]
        job_env = c.job_env[(self.event, self.spec['workflow'], self.spec['job'])]
        for k, v in list(doc_env.items()) + list(job_env.items()):
            env[k] = self.expr(v)
        env.update(self.ctx.runner_env)
        env.update(self.env_file_vars)
        return env

    def absorb_files(self):
        p = self.root / 'github_path'
        if p.exists():
            for line in p.read_text().splitlines():
                if line.strip() and line.strip() not in self.path_prepend:
                    self.path_prepend.insert(0, line.strip())
            p.write_text('')
        e = self.root / 'github_env'
        if e.exists():
            for line in e.read_text().splitlines():
                if '=' in line and '<<' not in line:
                    k, v = line.split('=', 1)
                    self.env_file_vars[k] = v
                elif line.strip():
                    raise Refusal(f'{self.lid}: multi-line GITHUB_ENV values are not supported')
            e.write_text('')

    def run(self):
        # Each leg's clone, venv, node_modules and browser are ~1.5 GB, so ~80 GB per two-event run
        # if kept until the end, enough to fill a disk. Delete a leg's work tree as soon as it finishes; logs and
        # artifacts live outside it.
        try:
            return self._run()
        finally:
            shutil.rmtree(self.root, ignore_errors=True)

    def _run(self):
        c = self.ctx
        shutil.rmtree(self.root, ignore_errors=True)
        for d in ('home', 'tmp'):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        self.logs.mkdir(parents=True, exist_ok=True)
        for f in ('github_env', 'github_path', 'github_output', 'step_summary'):
            (self.root / f).write_text('')
        subprocess.run(['git', 'clone', '-q', '--no-hardlinks', '--no-checkout', str(c.mirror), str(self.repo)],
                       check=True)
        subprocess.run(['git', '-C', str(self.repo), 'checkout', '-q', '--detach', c.commits[self.event]], check=True)
        deadline = time.monotonic() + 60 * self.spec['timeout_minutes']
        results, failed = [], False
        steps = c.raw_steps[(self.event, self.lid)]
        for i, step in enumerate(steps):
            if failed:
                results.append({'index': i, 'outcome': 'skipped', 'exit_code': None})
                continue
            log = self.logs / f'{i:02d}.log'
            t0 = time.monotonic()
            try:
                rc = self.run_step(i, step, log, deadline)
            except Refusal:
                raise
            except Exception as e:  # an action emulation error is a failed step, logged
                log.write_text(log.read_text() + f'\nlocal-ci error: {e!r}\n' if log.exists() else f'{e!r}\n')
                rc = 1
            c.timing[(self.event, self.lid, i)] = round(time.monotonic() - t0, 3)
            outcome = 'success' if rc == 0 else ('timed_out' if rc == 'timeout' else 'failure')
            results.append({'index': i, 'outcome': outcome, 'exit_code': rc if isinstance(rc, int) else None})
            failed = rc != 0
            self.absorb_files()
        result = 'success' if not failed else next(r['outcome'] for r in results if r['outcome'] not in
                                                   ('success', 'skipped'))
        return {'steps': results, 'result': result}

    def run_step(self, i, step, log, deadline):
        if 'run' in step:
            script = self.root / f'step{i:02d}.sh'
            script.write_text(self.expr(step['run']))
            cwd = self.repo / self.expr(step['working-directory']) if 'working-directory' in step else self.repo
            if 'shell' in step and step['shell'] not in ('bash',):
                raise Refusal(f'{self.lid} step {i}: shell {step["shell"]!r} is not supported')
            env = self.base_env()
            for k, v in (step.get('env') or {}).items():
                env[k] = self.expr(v)
            with log.open('w') as out:
                p = subprocess.Popen(['bash', '--noprofile', '--norc', '-eo', 'pipefail', str(script)], cwd=cwd,
                                     env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    return p.wait(timeout=max(1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL); p.wait()
                    return 'timeout'
        uses = step['uses'].split('@')[0]
        w = {k: self.expr(v) for k, v in (step.get('with') or {}).items()}
        # Every action's inputs are either implemented, recorded as having no effect
        # on the result here (a dependency cache: every leg is a cold, fresh clone), or refused by name.
        known = ACTION_INPUTS
        if uses in known:
            done, no_effect = known[uses]
            unsupported = set(w) - done - no_effect
            if unsupported:
                raise Refusal(f'{self.lid} step {i}: {uses} inputs {sorted(unsupported)} are not supported')
        with log.open('w') as out:
            if uses in known and set(w) & known[uses][1]:
                out.write(f'not applied (cold leg, no cache): {sorted(set(w) & known[uses][1])}\n')
            if uses == 'actions/checkout':
                out.write(f'checkout {self.ctx.commits[self.event]} (full history clone)\n')
                return 0
            if uses == 'actions/setup-python':
                want = w.get('python-version', '')
                have = self.ctx.python_version
                if not (have == want or have.startswith(want + '.')):
                    raise Refusal(f'{self.lid}: setup-python wants {want!r}, local python is {have}')
                venv = self.root / 'venv'
                subprocess.run([self.ctx.python, '-m', 'venv', str(venv)], check=True, stdout=out,
                               stderr=subprocess.STDOUT)
                self.path_prepend.insert(0, str(venv / 'bin'))
                out.write(f'python {have} venv\n')
                return 0
            if uses == 'actions/setup-node':
                want = w.get('node-version', '')
                have = self.ctx.node_version.lstrip('v')
                if not (have == want or have.startswith(want + '.')):
                    raise Refusal(f'{self.lid}: setup-node wants {want!r}, local node is {have}')
                if self.ctx.node_dir:
                    self.path_prepend.insert(0, self.ctx.node_dir)
                out.write(f'node {have}\n')
                return 0
            if uses == 'actions/upload-artifact':
                return self.upload(w, out)
            if uses == 'actions/download-artifact':
                return self.download(w, out)
        raise Refusal(f'{self.lid} step {i}: unsupported action {step["uses"]}')

    def upload(self, w, out):
        name = w['name']
        patterns = [p.strip() for p in w['path'].splitlines() if p.strip()]
        files = sorted({f for p in patterns for f in glob.glob(str(self.repo / p), recursive=True) if Path(f).is_file()})
        if not files:
            out.write(f'no files for {patterns}\n')
            return 1 if w.get('if-no-files-found', 'warn') == 'error' else 0
        common = Path(os.path.commonpath([str(Path(f).parent) for f in files]))
        dest = self.ctx.out / 'artifacts' / self.event / name
        with self.ctx.lock:
            if dest.exists():
                raise Refusal(f'artifact {name} uploaded twice')
            dest.mkdir(parents=True)
        for f in files:
            target = dest / Path(f).relative_to(common)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
        out.write(f'uploaded {len(files)} file(s) as {name}\n')
        return 0

    def download(self, w, out):
        store = self.ctx.out / 'artifacts' / self.event
        names = sorted(p.name for p in store.iterdir()) if store.exists() else []
        if 'name' in w:
            chosen, nest = [w['name']], False
        else:
            chosen, nest = [n for n in names if fnmatch.fnmatch(n, w.get('pattern', '*'))], \
                str(w.get('merge-multiple', 'false')).lower() != 'true'
        dest = self.repo / w.get('path', '.')
        for n in chosen:
            if not (store / n).exists():
                out.write(f'artifact {n} not found\n')
                return 1
            shutil.copytree(store / n, dest / n if nest else dest, dirs_exist_ok=True)
        out.write(f'downloaded {chosen}\n')
        return 0


class Ctx:
    pass


def run_with_retry(c, ev, lid, spec, retries):
    """GitHub's 're-run failed jobs': a failed leg runs again in a fresh clone, at most `retries` times. Every attempt
    is kept in the manifest, so a pass on retry is visible to the reviewer, never hidden."""
    attempts = []
    for n in range(retries + 1):
        leg = Leg(c, ev, lid, spec)
        if n:
            leg.logs = leg.logs.with_name(leg.logs.name + f'.attempt{n + 1}')
        r = leg.run()
        attempts.append({'result': r['result'], 'steps': r['steps']})
        if r['result'] == 'success':
            break
    final = dict(attempts[-1])
    final['attempts'] = len(attempts)
    if len(attempts) > 1:
        final['earlier_attempts'] = attempts[:-1]
    return final


def cmd_run(a):
    out = Path(a.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise Refusal(f'{out} is not empty')
    out.mkdir(parents=True, exist_ok=True)
    src = Path(a.repo_dir).resolve()
    head = git(src, 'rev-parse', '--verify', f'{a.head}^{{commit}}').strip()
    base = git(src, 'rev-parse', '--verify', f'{a.base}^{{commit}}').strip()
    c = Ctx()
    c.run_id = str(int(time.time()))  # hosted runs always carry a numeric run id; workflows put it in paths
    c.out, c.base, c.lock = out, base, __import__('threading').Lock()
    c.leg_root = Path(a.leg_root).resolve() if a.leg_root else out.parent / 'lr'
    c.repository = a.repository
    c.mirror = out / 'mirror.git'
    subprocess.run(['git', 'clone', '-q', '--mirror', '--no-hardlinks', str(src), str(c.mirror)], check=True)
    events = [e for e in a.events.split(',') if e]
    c.commits, trees = {}, {}
    if 'push' in events:
        c.commits['push'], trees['push'] = head, git(c.mirror, 'rev-parse', f'{head}^{{tree}}').strip()
    if 'pull_request' in events:
        c.commits['pull_request'], trees['pull_request'] = merge_commit(c.mirror, head, base)
    c.python = a.python
    c.python_version = subprocess.run([a.python, '-c', 'import platform;print(platform.python_version())'],
                                      check=True, capture_output=True, text=True).stdout.strip()
    c.node_dir = a.node_dir
    c.node_version = subprocess.run([str(Path(a.node_dir) / 'node') if a.node_dir else 'node', '--version'],
                                    capture_output=True, text=True).stdout.strip()
    c.system_path = os.pathsep.join(p for p in os.environ.get('PATH', '').split(os.pathsep) if p and
                                    '/.local/' not in p) or '/usr/local/bin:/usr/bin:/bin'
    c.runner_env = dict(e.split('=', 1) for e in a.env)
    c.runner_env_identity = {k: (sha256_bytes(Path(v).read_bytes()) if Path(v).is_file() else sha256_bytes(v.encode()))
                             for k, v in sorted(c.runner_env.items())}
    c.token = subprocess.run(['gh', 'auth', 'token'], capture_output=True, text=True).stdout.strip() if a.gh_token \
        else ''
    c.timing, c.workflow_env, c.job_env, c.raw_steps = {}, {}, {}, {}
    definitions, plans = {}, {}
    for ev in events:
        definitions[ev], plans[ev] = plan_for(c.mirror, c.commits[ev], ev)
        for name in workflow_files(c.mirror, c.commits[ev]):
            _, doc = load_workflow(c.mirror, c.commits[ev], name)
            c.workflow_env[(ev, name)] = doc.get('env') or {}
            for job_name, job in (doc.get('jobs') or {}).items():
                c.job_env[(ev, name, job_name)] = job.get('env') or {}
                for combo in legs_of(job):
                    c.raw_steps[(ev, leg_id(name, job_name, combo))] = job.get('steps') or []
    execution = {ev: {} for ev in events}
    t_start = time.monotonic()
    usable = len(os.sched_getaffinity(0))
    a.jobs = a.jobs or max(1, usable // 4)
    c.cpus_per_leg = usable // a.jobs
    with cf.ThreadPoolExecutor(max_workers=a.jobs) as pool:
        pending = {(ev, lid): spec for ev in events for lid, spec in plans[ev].items()}
        running = {}
        while pending or running:
            for key in list(pending):
                ev, lid = key
                spec = pending[key]
                need_legs = [l for l, s in plans[ev].items() if s['job'] in spec['needs'] and s['workflow'] ==
                             spec['workflow']]
                if any((ev, l) in pending or (ev, l) in running for l in need_legs):
                    continue
                del pending[key]
                if any(execution[ev][l]['result'] != 'success' for l in need_legs):
                    execution[ev][lid] = {'steps': [{'index': i, 'outcome': 'skipped', 'exit_code': None}
                                                    for i in range(len(spec['steps']))], 'result': 'skipped'}
                    continue
                running[key] = pool.submit(run_with_retry, c, ev, lid, spec, a.retry_failed)
            done, _ = cf.wait(list(running.values()), timeout=1, return_when=cf.FIRST_COMPLETED) if running else \
                (set(), None)
            for key, fut in list(running.items()):
                if fut in done:
                    execution[key[0]][key[1]] = fut.result()
                    del running[key]
                    print(f'{key[0]} {key[1]}: {execution[key[0]][key[1]]["result"]}', flush=True)
    manifest = {
        'schema': SCHEMA,
        'subject': {'repository': a.repository, 'head': head, 'base': base,
                    'events': {ev: {'commit': c.commits[ev], 'tree': trees[ev]} for ev in events}},
        'definitions': definitions,
        'environment': {'runner_sha256': sha256_bytes(RUNNER_BYTES), 'python': c.python_version,
                        'node': c.node_version, 'os': f'{platform.system()} {platform.machine()}', 'cpus_per_leg_at_least': min(4, c.cpus_per_leg), 'runner_env': c.runner_env_identity},
        'plan': plans,
        'execution': execution,
        'result': 'success' if all(l['result'] == 'success' for ev in execution.values() for l in ev.values())
        else 'failure',
    }
    if c.token:  # the token is passed in memory only; scrub any echo of it before the logs are hashed and archived
        for p in (out / 'logs').rglob('*.log'):
            b = p.read_bytes()
            if c.token.encode() in b:
                p.write_bytes(b.replace(c.token.encode(), b'***'))
    logs = {str(p.relative_to(out)): sha256_bytes(p.read_bytes()) for p in sorted((out / 'logs').rglob('*.log'))}
    manifest['logs'] = logs
    (out / 'manifest.json').write_bytes(canonical(manifest))
    (out / 'local_ci.py').write_bytes(RUNNER_BYTES)
    (out / 'timing.json').write_text(json.dumps({'wall_seconds': round(time.monotonic() - t_start, 1), 'steps': {
        f'{e} {l} {i}': s for (e, l, i), s in sorted(c.timing.items())}}, indent=1) + '\n')
    shutil.rmtree(out / 'work', ignore_errors=True)
    shutil.rmtree(c.mirror, ignore_errors=True)
    print(f'result: {manifest["result"]}  manifest sha256: {sha256_bytes(canonical(manifest))}')
    return 0 if manifest['result'] == 'success' else 1


def cmd_sign(a):
    m = Path(a.out) / 'manifest.json'
    sig = m.with_name('manifest.json.sig')
    if sig.exists():
        sig.unlink()
    script = Path(a.out) / 'local_ci.py'
    if not script.exists() or sha256_bytes(script.read_bytes()) != json.loads(m.read_text())['environment']['runner_sha256']:
        raise Refusal('the runner copy beside the manifest is missing or is not the runner that produced it')
    subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', a.key, '-n', NAMESPACE, str(m)], check=True)
    pub = subprocess.run(['ssh-keygen', '-y', '-f', a.key], check=True, capture_output=True, text=True).stdout.strip()
    (Path(a.out) / 'allowed_signers').write_text(f'{SIGNER} namespaces="{NAMESPACE}" {pub}\n')
    print(f'signed {m} -> {sig}')
    return 0


def cmd_verify(a):
    out = Path(a.out)
    m_path, sig = out / 'manifest.json', out / 'manifest.json.sig'
    problems = []
    with m_path.open('rb') as f:
        v = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', a.allowed_signers, '-I', SIGNER, '-n', NAMESPACE,
                            '-s', str(sig)], stdin=f, capture_output=True, text=True)
    if v.returncode != 0:
        problems.append(f'signature does not verify: {v.stderr.strip() or v.stdout.strip()}')
    raw = m_path.read_bytes()
    m = json.loads(raw)
    if canonical(m) != raw:
        problems.append('manifest is not in canonical form')
    repo = Path(a.repo_dir).resolve()
    head = git(repo, 'rev-parse', '--verify', f'{a.head}^{{commit}}').strip()
    base = git(repo, 'rev-parse', '--verify', f'{a.base}^{{commit}}').strip()
    s = m['subject']
    # Every event that has jobs at the reviewed head must have been run.
    # Checking only the events the manifest lists would accept a packet that silently left one out.
    for ev in ('push', 'pull_request'):
        if ev not in s['events']:
            try:
                _, missing_plan = plan_for(Path(a.repo_dir).resolve(), git(Path(a.repo_dir).resolve(), 'rev-parse', '--verify', f'{a.head}^{{commit}}').strip(), ev)
            except Refusal:
                missing_plan = {}
            if missing_plan:
                problems.append(f'event {ev} has {len(missing_plan)} job leg(s) at the reviewed head but was not run')
    if s['head'] != head:
        problems.append(f'subject.head {s["head"]} is not the reviewed head {head}')
    if s['base'] != base:
        problems.append(f'subject.base {s["base"]} is not the PR base {base}')
    for ev, rec in s['events'].items():
        if ev == 'push':
            want = (head, git(repo, 'rev-parse', f'{head}^{{tree}}').strip())
            if (rec['commit'], rec['tree']) != want:
                problems.append(f'push subject {rec} is not {want}')
            commit = head
        else:
            tree = subprocess.run(['git', '-C', str(repo), 'merge-tree', '--write-tree', base, head],
                                  capture_output=True, text=True).stdout.split()[0]
            if rec['tree'] != tree:
                problems.append(f'pull_request tree {rec["tree"]} is not the merge tree {tree}')
            commit = None
        # recompute definitions and plan from the reviewer's own objects
        tmp = None
        if commit is None:
            env = dict(os.environ, GIT_AUTHOR_NAME='local-ci', GIT_AUTHOR_EMAIL='local-ci@invalid',
                       GIT_COMMITTER_NAME='local-ci', GIT_COMMITTER_EMAIL='local-ci@invalid',
                       GIT_AUTHOR_DATE='1970-01-01T00:00:00Z', GIT_COMMITTER_DATE='1970-01-01T00:00:00Z')
            commit = subprocess.run(['git', '-C', str(repo), 'commit-tree', tree, '-p', base, '-p', head, '-m',
                                     f'Merge {head} into {base}'], check=True, capture_output=True, text=True,
                                    env=env).stdout.strip()
            if commit != rec['commit']:
                problems.append(f'pull_request merge commit {rec["commit"]} is not {commit}')
        try:
            defs, plan = plan_for(repo, commit, ev)
        except Refusal as e:
            problems.append(f'{ev}: plan refused: {e}')
            continue
        if defs != m['definitions'].get(ev):
            problems.append(f'{ev}: workflow definitions differ from the files at the reviewed tree')
        if plan != m['plan'].get(ev):
            missing = sorted(set(plan) - set(m['plan'].get(ev, {})))
            extra = sorted(set(m['plan'].get(ev, {})) - set(plan))
            problems.append(f'{ev}: plan differs (missing {missing}, extra {extra}, or changed steps)')
        ex = m['execution'].get(ev, {})
        for lid, spec in plan.items():
            rec_l = ex.get(lid)
            if not rec_l:
                problems.append(f'{ev} {lid}: not executed')
                continue
            if rec_l['result'] != 'success' or len(rec_l['steps']) != len(spec['steps']) or \
                    any(st['outcome'] != 'success' for st in rec_l['steps']):
                problems.append(f'{ev} {lid}: result {rec_l["result"]}')
    if m.get('result') != 'success':
        problems.append(f'overall result {m.get("result")}')
    script = out / 'local_ci.py'
    if not script.exists():
        problems.append('runner script beside the manifest is missing')
    elif sha256_bytes(script.read_bytes()) != m['environment']['runner_sha256']:
        problems.append('runner script beside the manifest does not match environment.runner_sha256')
    if not m.get('logs'):
        problems.append('manifest records no logs')
    for rel, digest in (m.get('logs') or {}).items():
        p = out / rel
        if not p.exists():  # an absent log is a mismatch, not a pass
            problems.append(f'log {rel} is missing')
        elif sha256_bytes(p.read_bytes()) != digest:
            problems.append(f'log {rel} does not match its recorded digest')
    if problems:
        print('MISMATCH'); [print(' -', p) for p in problems]
        return 1
    retried = sorted(f'{ev} {l}' for ev, v in m['execution'].items() for l, r in v.items() if r.get('attempts', 1) > 1)
    if retried:
        print('NOTE: legs that passed only on a re-run (judge them):', '; '.join(retried))
    legs = sum(len(v) for v in m['execution'].values())
    print(f'MATCH: signature valid; head {head}, base {base}; {legs} job legs across {sorted(m["execution"])}, all '
          f'success; manifest sha256 {sha256_bytes(raw)}')
    return 0


def cmd_compare(a):
    x, y = (json.loads(Path(p).read_text()) for p in (a.a, a.b))
    diff = [k for k in COMPARED if canonical(x.get(k)) != canonical(y.get(k))]
    print('EQUAL' if not diff else f'DIFFER in {diff}')
    return 0 if not diff else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run'); r.add_argument('--repo-dir', required=True); r.add_argument('--head', required=True)
    r.add_argument('--base', required=True); r.add_argument('--out', required=True)
    r.add_argument('--events', default='push,pull_request'); r.add_argument('--python', default=sys.executable)
    r.add_argument('--jobs', type=int, default=0, help='concurrent legs; default = usable CPUs // 4, so each leg gets\n'
                   'at least the 4 CPUs of a hosted runner (2026-10-14: 8 legs on 16 CPUs timed a 600 s job out)')
    r.add_argument('--repository', default='')
    r.add_argument('--leg-root', default='', help='short directory for leg work trees (default <out>/../lr); browser\n'
                   'sockets below RUNNER_TEMP must fit the 107-byte Unix socket path limit')
    r.add_argument('--node-dir', default='', help='directory holding the node binary setup-node puts on PATH')
    r.add_argument('--retry-failed', type=int, default=1, help='re-run a failed leg up to N times (recorded)')
    r.add_argument('--env', action='append', default=[], metavar='NAME=VALUE',
                   help='a self-hosted runner variable given to every leg; the manifest records its name and the\n'
                        'SHA-256 of the file it names (or of the value), never the value itself')
    r.add_argument('--gh-token', action='store_true', help='pass `gh auth token` as github.token (never written)')
    s = sub.add_parser('sign'); s.add_argument('--out', required=True); s.add_argument('--key', required=True)
    v = sub.add_parser('verify'); v.add_argument('--out', required=True); v.add_argument('--allowed-signers',
                                                                                         required=True)
    v.add_argument('--repo-dir', required=True); v.add_argument('--head', required=True)
    v.add_argument('--base', required=True)
    c = sub.add_parser('compare'); c.add_argument('a'); c.add_argument('b')
    a = ap.parse_args()
    try:
        return {'run': cmd_run, 'sign': cmd_sign, 'verify': cmd_verify, 'compare': cmd_compare}[a.cmd](a)
    except Refusal as e:
        print(f'REFUSED: {e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
