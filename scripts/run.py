#!/usr/bin/env python3
"""Run every tool in tools.yml against every case and write results/<date>.json + docs/data/latest.json.
Usage: run.py [--tools TOOLDIR] [--only id,id] [--date YYYY-MM-DD]
TOOLDIR holds node/ (npm installs), py/ (venv) and go/ (go install bin). See README for the install lines."""
import datetime, glob, json, os, re, shutil, subprocess, sys, yaml

# Released Arazzo versions. Declining a document that claims any other version is the right answer: it is invalid.
RELEASED = {'1.0.0', '1.0.1', '1.1.0'}
# OAI marks these pass/ because the schema accepts them; the spec's prose does not.
OAI_OVERRIDES = {
    'oai-1.0.1-pass-bnpl-example': 'Uses $response.body.redirectAuthToken and $response.headers.Location; the runtime expression ABNF allows only $response.body#/<json-pointer> and $response.header.<name>.',
    'oai-1.0.1-pass-oauth-example': 'A jsonpath criterion with condition "$.access_token != null" is not a JSONPath query; a comparison needs a filter selector.',
    'oai-1.1.0-pass-bnpl-example': 'Uses $response.body.redirectAuthToken and $response.headers.Location; the runtime expression ABNF allows only $response.body#/<json-pointer> and $response.header.<name>.',
    'oai-1.1.0-pass-oauth-example': 'A jsonpath criterion with condition "$.access_token != null" is not a JSONPath query; a comparison needs a filter selector.',
    'oai-1.1.0-pass-async-depends-on': 'Uses $message.payload.userId; the ABNF allows only payload#/<json-pointer> after payload.',
    'oai-1.1.0-pass-async-depends-on-cross-workflow': 'Uses $message.payload.<name>; the ABNF allows only payload#/<json-pointer> after payload.',
    'oai-1.1.0-pass-openapi-and-asyncapi': 'Uses $message.payload.orderId; the ABNF allows only payload#/<json-pointer> after payload.',
    'oai-1.1.0-pass-openapi-success-criteria': 'operationId names the source description userAPI; the document declares UserAPI.',
    'oai-1.1.0-pass-workflow-success-criteria': 'operationId names the source description userAPI; the document declares UserAPI.',
    'oai-1.1.0-pass-payload-replacement-using-selector': 'Reads $steps.previous.outputs; no step in the document is called previous.',
    'oai-1.1.0-pass-asyncapi-success-criteria': 'A jsonpath criterion with condition "$.status == \'accepted\'" is not a JSONPath query; a comparison needs a filter selector.',
    'oai-1.1.0-pass-async-with-channel-path': 'channelPath is the plain string createUser; the spec requires a source description reference combined with a JSON Pointer.',
    'oai-1.1.0-pass-openapi-operation-path': 'operationPath is $sourceDescriptions.userAPI#/paths/~1users/get, which is not Runtime Expression syntax: the ABNF needs a field after the source name, as in {$sourceDescriptions.userAPI.url}#/paths/~1users/get.',
}
# Both specs type a Reusable Object value as a string. That is a known mistake in the text: their own example sets the number 1,
# OAI's schemas accept any JSON type, and OAI/Arazzo-Specification#616 corrects it to Any on v1.1-dev. Shown, not scored.
VALUE_CONTESTED_1_0 = 'Contested, not scored: the 1.0.1 spec types a Reusable Object value as string, while its own example sets the number 1 and OAI\'s schema accepts it.'
VALUE_CONTESTED = 'Contested, not scored: the 1.1.0 spec types a Reusable Object value as string, while OAI\'s 1.1.0 tests pass non-string values.'
SUITE = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))

def load_cases():
    cases = []
    for m in sorted(glob.glob(f'{SUITE}/cases/ae/*/manifest.yml')):
        d = os.path.dirname(m)
        for c in yaml.safe_load(open(m))['cases']:
            cases.append(dict(c, suite='ae', path=os.path.join(d, c['file']), file=os.path.relpath(os.path.join(d, c['file']), SUITE)))
    # OAI's own schema tests: pass/ = valid, fail/ = invalid. A characterization-* case passes the schema
    # on purpose while breaking a rule stated in prose, so for a validator the right answer is invalid.
    for f in sorted(glob.glob(f'{SUITE}/cases/oai/*/*/*.yaml')):
        version, kind = f.split('/')[-3], f.split('/')[-2]
        name = os.path.basename(f).replace('.arazzo.yaml', '').replace('.yaml', '')
        charac = name.startswith('characterization-')
        cases.append({'id': f'oai-{version}-{kind}-{name}', 'suite': 'oai', 'version': version, 'path': f, 'file': os.path.relpath(f, SUITE),
                      'expect': 'invalid' if (kind == 'fail' or charac) else 'valid', 'level': 'semantic' if charac else 'schema',
                      'rule': name.replace('-', ' '), 'spec': f'https://spec.openapis.org/arazzo/v{version}.html'})
    for c in cases:
        if c['id'] in OAI_OVERRIDES:
            c.update(expect='invalid', level='semantic', note=OAI_OVERRIDES[c['id']])
        elif c['id'] == 'oai-1.0.1-pass-pet-coupons-example':
            c.update(expect='contested', note=VALUE_CONTESTED_1_0)
        elif re.match(r'oai-1\.1\.0-pass-(reusable-parameter-(array|boolean|integer|null|number|object)-value|pet-coupons-example|openapi-parameter-reusable-reference|workflow-parameter-reusable-reference)$', c['id']):
            c.update(expect='contested', note=VALUE_CONTESTED)
        try: c['declared'] = str((yaml.safe_load(open(c['path'])) or {}).get('arazzo'))
        except Exception: c['declared'] = None
    return cases

def run(cmd, timeout=60):
    env = dict(os.environ, CI='1', NO_COLOR='1', FORCE_COLOR='0', TERM='dumb')
    p = subprocess.Popen(cmd, shell=True, cwd=SUITE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout); return p.returncode, out
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(p.pid), 9); return -1, 'timeout'

def main():
    a = sys.argv[1:]; only = None; date = datetime.date.today().isoformat()
    tooldir = os.environ.get('ARAZZO_TOOLS', os.path.join(SUITE, '.tools'))
    while a:
        k = a.pop(0)
        if k == '--only': only = set(a.pop(0).split(','))
        elif k == '--date': date = a.pop(0)
        elif k == '--tools': tooldir = a.pop(0)
    env = {'suite': SUITE, 'node': f'{tooldir}/node', 'nb': f'{tooldir}/node/node_modules/.bin', 'py': f'{tooldir}/py/bin', 'go': f'{tooldir}/go',
           'unode': f'{tooldir}/node-usearazzo', 'ub': f'{tooldir}/node-usearazzo/node_modules/.bin'}
    shutil.copy(f'{SUITE}/scripts/schema-check.mjs', env['node'])
    tools = [t for t in yaml.safe_load(open(f'{SUITE}/tools.yml'))['tools'] if not only or t['id'] in only]
    cases = load_cases()
    rows, meta = [], {}
    for t in tools:
        if t.get('skip'):
            meta[t['id']] = {k: t.get(k, '') for k in ('name', 'repo', 'role')} | {'version': '', 'notes': t['skip'], 'skipped': True}
            continue
        _, v = run(t['version_cmd'].format(**env))
        meta[t['id']] = {k: t.get(k, '') for k in ('name', 'repo', 'role', 'notes', 'claims')} | {'version': v.strip().splitlines()[-1] if v.strip() else ''}
        for c in cases:
            schema = f"{SUITE}/schemas/{c['version']}/schema.yaml"
            code, out = run(t['cmd'].format(f=c['path'], schema=schema, **env))
            out = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', out).strip()
            if code == -1: verdict = 'timeout'
            elif t.get('error') and re.search(t['error'], out): verdict = 'error'
            elif t.get('unsupported') and re.search(t['unsupported'], out):
                verdict = 'unsupported' if c.get('declared') in RELEASED else 'invalid'
            else: verdict = 'valid' if code == 0 else 'invalid'
            rows.append({'tool': t['id'], 'case': c['id'], 'suite': c['suite'], 'version': c['version'], 'level': c['level'], 'expect': c['expect'],
                         'verdict': verdict, 'pass': None if c['expect'] == 'contested' else verdict == c['expect'], 'exit': code, 'tail': out.replace(SUITE, '.').replace(os.path.expanduser('~'), '~')[-600:]})
            print(f"{t['id']:18s} {c['id'][:60]:60s} expect={c['expect']:7s} got={verdict:7s} {'ok' if verdict == c['expect'] else 'MISS'}")
    # --only re-runs some tools: keep every other tool's rows from the existing run for this date.
    prev = f'{SUITE}/results/{date}.json'
    if only and os.path.exists(prev):
        old = json.load(open(prev))
        meta = {t: m for t, m in old['tools'].items() if t not in meta} | meta
        rows = [r for r in old['results'] if r['tool'] not in only] + rows
        order = [t['id'] for t in yaml.safe_load(open(f'{SUITE}/tools.yml'))['tools']]
        meta = dict(sorted(meta.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99))
    doc = {'date': date, 'tools': meta, 'cases': [{k: c[k] for k in ('id', 'suite', 'version', 'level', 'expect', 'rule', 'spec', 'file', 'note') if k in c} for c in cases], 'results': rows}
    os.makedirs(f'{SUITE}/results', exist_ok=True); os.makedirs(f'{SUITE}/docs/data', exist_ok=True)
    for p in (f'{SUITE}/results/{date}.json', f'{SUITE}/docs/data/latest.json'):
        json.dump(doc, open(p, 'w'), indent=1)
    print(f'{len(rows)} results, {len(tools)} tools, {len(cases)} cases')

if __name__ == '__main__':
    main()
