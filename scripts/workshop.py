"""Interactive local setup and repeatable build/import/deploy commands. No shell interpolation."""
import argparse
import base64
import csv
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import urlsplit
import webbrowser

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = ROOT / '.local'
INTERNAL = 'http://litellm.litellm.svc.cluster.local:4000/v1'
VPN = 'https://litellm.htp-ai-ai-application.awanheitech.local/v1'
MODELS = ('deepseek-ai/deepseek-v4.1-flash', 'qwen2.5:32b', 'gpt-oss:20b', 'llama3.2:3b')


def private_directory():
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    if os.name == 'nt':
        info = subprocess.run(['whoami', '/user', '/fo', 'csv', '/nh'], check=True, capture_output=True, text=True)
        sid = next(csv.reader(info.stdout.strip().splitlines()))[1]
        subprocess.run(['icacls', str(PRIVATE), '/inheritance:r', '/grant:r', f'*{sid}:(OI)(CI)F'], check=True, capture_output=True)
    else:
        PRIVATE.chmod(0o700)


def save_private(path, data):
    private_directory()
    payload = json.dumps(data, indent=2) + '\n'
    if path.exists() and path.read_text(encoding='utf-8') == payload:
        return
    fd, temporary = tempfile.mkstemp(prefix='pcai-', dir=PRIVATE)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(payload)
        Path(temporary).replace(path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_private(name):
    path = PRIVATE / name
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def ask(label, default='', validator=None):
    while True:
        value = input(label + (f' [{default}]' if default else '') + ': ').strip() or default
        if value and (validator is None or validator(value)):
            return value
        print('Enter a valid value for this field.')


def key(label, existing=''):
    value = getpass.getpass(label + (' (Enter keeps the saved value)' if existing else '') + ': ').strip() or existing
    if not value or any(c.isspace() for c in value):
        raise ValueError('Enter the credential without spaces or a Bearer prefix.')
    return value


def https_url(value):
    parsed = urlsplit(value)
    return parsed.scheme == 'https' and bool(parsed.hostname) and not any((parsed.username, parsed.password, parsed.query, parsed.fragment))


def hostname(value):
    return len(value) <= 253 and '.' in value and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in value.split('.'))


def dns_name(value):
    return bool(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,51}[a-z0-9])?', value))


def setup():
    old = read_private('app.json')
    print('Connect to PCAI VPN. The key prompt stays hidden; paste your own LiteLLM key.')
    model = old.get('model', MODELS[0])
    print('Chat models: ' + ', '.join(MODELS))
    model = ask('Model', model, lambda value: value in MODELS)
    values = {'base_url': VPN, 'api_key': key('LiteLLM virtual key', old.get('api_key', '')), 'model': model, 'auth_mode': 'local'}
    save_private(PRIVATE / 'app.json', values)
    print('SETUP COMPLETE. Run Run App.cmd. No API key was added to the sharing pack.')


def configure():
    values = read_private('values.json') or json.loads((ROOT / 'deploy/chart/values.yaml').read_text())
    old = read_private('deployment.json')
    release = ask('Release name', old.get('release', 'pcai-app'), dns_name)
    namespace = ask('PCAI project namespace', old.get('namespace', 'project-genai-platform'), dns_name)
    context = ask('kubectl context name supplied by IT', old.get('context', ''))
    repository = ask('Full image repository, without tag (registry/team/app)', values['image']['repository'], lambda value: bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.:-]*/[A-Za-z0-9_./-]+', value)) and '@' not in value)
    tag = ask('Image tag', values['image']['tag'], lambda value: bool(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', value)))
    endpoint = ask('App hostname supplied by IT', values['ezua']['virtualService']['endpoint'], hostname)
    auth = values['auth']
    auth.setdefault('mode', 'platform')
    values['ezua'].setdefault('authorizationPolicy', {'namespace': 'istio-system', 'providerName': 'oauth2-proxy', 'matchLabels': {'istio': 'ingressgateway'}})
    auth_mode = ask('Authentication: platform (PCAI SSO, no Keycloak client) or app (own Keycloak client)', auth['mode'], lambda value: value in ('platform', 'app'))
    auth['mode'] = auth_mode
    if auth_mode == 'app':
        issuer = ask('Keycloak realm issuer URL (https://.../realms/...)', auth['issuerURL'], https_url).rstrip('/')
        client = ask('Keycloak client ID supplied by IT', auth['clientID'])
        group = ask('Allowed Keycloak group claim (for example /pcai-workshop)', (auth['allowedGroups'] or [''])[0])
        auth.update(issuerURL=issuer, clientID=client, allowedGroups=[group], existingSecret=release + '-oidc')
        mode = ask('Routing mode: istio or ingress', values['routing']['mode'], lambda value: value in ('istio', 'ingress'))
    else:
        mode = 'istio'
    values['routing']['mode'] = mode
    if mode == 'istio':
        values['ezua']['virtualService']['istioGateway'] = ask('PCAI Istio gateway', values['ezua']['virtualService']['istioGateway'])
        values['networkPolicy']['gatewayNamespace'] = ask('Gateway namespace', 'istio-system', dns_name)
        if auth_mode == 'platform':
            policy = values['ezua']['authorizationPolicy']
            policy['providerName'] = ask('PCAI SSO ext_authz provider name', policy['providerName'])
    else:
        values['ingress']['className'] = ask('Ingress class', values['ingress']['className'] or 'nginx')
        values['ingress']['tlsSecretName'] = ask('Existing TLS Secret', values['ingress']['tlsSecretName'], dns_name)
        values['networkPolicy']['gatewayNamespace'] = ask('Ingress controller namespace', 'ingress-nginx', dns_name)
    data = values.setdefault('data', {'claimName': '', 'subPath': 'taxi-data'})
    claim = input(f"AIE Data Volume PVC for extra CSV datasets, e.g. user-pvc (Enter keeps '{data['claimName'] or 'none'}', '-' for none): ").strip()
    if claim == '-':
        data['claimName'] = ''
    elif claim:
        if not dns_name(claim):
            raise ValueError('Enter a valid PVC name.')
        data['claimName'] = claim
    if data['claimName']:
        folder = input(f"Folder inside that volume [{data['subPath']}]: ").strip() or data['subPath']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,62}', folder):
            raise ValueError('Enter a single folder name without slashes.')
        data['subPath'] = folder
    pull_secret = input('Existing image-pull Secret name (Enter for none): ').strip()
    values['imagePullSecrets'] = [{'name': pull_secret}] if pull_secret else []
    values['image'].update(repository=repository, tag=tag)
    values['ezua']['virtualService']['endpoint'] = endpoint
    values['litellm']['existingSecret'] = release + '-litellm'
    values['litellm']['baseURL'] = ask('Cluster LiteLLM base URL', values['litellm']['baseURL'] or INTERNAL, lambda value: value == INTERNAL or https_url(value))
    values['litellm']['model'] = ask('Deployment model', values['litellm']['model'], lambda value: value in MODELS)
    saved = read_private('secrets.json')
    local_key = read_private('app.json').get('api_key', '')
    saved['api-key'] = key('Deployment LiteLLM key', saved.get('api-key', local_key))
    if auth_mode == 'app':
        saved['client-secret'] = key('Keycloak client secret', saved.get('client-secret', ''))
        saved.setdefault('cookie-secret', base64.b64encode(secrets.token_bytes(32)).decode())
    save_private(PRIVATE / 'values.json', values)
    save_private(PRIVATE / 'deployment.json', {'release': release, 'namespace': namespace, 'context': context})
    save_private(PRIVATE / 'secrets.json', saved)
    if auth_mode == 'app':
        print('CONFIGURATION SAVED. Callback URL: https://' + endpoint + '/oauth2/callback')
        print('IT must register this exact callback and the audience/groups mappers in Keycloak.')
    else:
        print('CONFIGURATION SAVED. Authentication: PCAI platform SSO at the Istio gateway.')
        print('No Keycloak client is needed. Only the LiteLLM Secret is created by Prepare PCAI Secrets.cmd.')


def deployment():
    values, target = read_private('values.json'), read_private('deployment.json')
    if not values or not target:
        raise ValueError('Run Configure PCAI.cmd first.')
    return values, target


def executable(name):
    value = shutil.which(name)
    if not value:
        raise ValueError(f'Install {name} or ask IT to run this deployment step.')
    return value


def run(command, **kwargs):
    return subprocess.run(command, check=True, cwd=ROOT, **kwargs)


def render():
    _, target = deployment()
    private_directory()
    with (PRIVATE / 'rendered.yaml').open('w', encoding='utf-8') as output:
        run([executable('helm'), 'template', target['release'], str(ROOT / 'deploy/chart'), '--namespace', target['namespace'], '-f', str(PRIVATE / 'values.json')], stdout=output)
    print('Rendered .local/rendered.yaml. It contains Secret references, never credential values.')


def to_yaml(value, indent=0):
    """Plain block YAML for chart values. JSON-quoted strings are valid YAML scalars."""
    pad = '  ' * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f'{pad}{key}:')
                lines.append(to_yaml(item, indent + 1))
            else:
                lines.append(f'{pad}{key}: {to_yaml_scalar(item)}')
    else:
        for item in value:
            if isinstance(item, dict) and item:
                first, *rest = to_yaml(item, indent + 1).split('\n')
                lines.append(f'{pad}- {first.strip()}')
                lines.extend(rest)
            else:
                lines.append(f'{pad}- {to_yaml_scalar(item)}')
    return '\n'.join(lines)


def to_yaml_scalar(value):
    if isinstance(value, dict):
        return '{}'
    if isinstance(value, list):
        return '[]'
    return json.dumps(value)


def prepare_import():
    values, _ = deployment()
    render()
    meta = (ROOT / 'deploy/chart/Chart.yaml').read_text()
    version = re.search(r'^version:\s*([^\s]+)', meta, re.M).group(1)
    # AIE rejects an upload whose chart name it already stores, so the archive follows Chart.yaml's name.
    name = re.search(r'^name:\s*([^\s]+)', meta, re.M).group(1)
    archive = PRIVATE / f'{name}-{version}.tgz'
    with tempfile.TemporaryDirectory(dir=PRIVATE) as directory:
        chart = Path(directory) / name
        shutil.copytree(ROOT / 'deploy/chart', chart)
        # The AIE Edit Chart screen expects HPE-style charts: block-YAML values and no JSON schema.
        (chart / 'values.yaml').write_text(to_yaml(values) + '\n', encoding='utf-8')
        (chart / 'values.schema.json').unlink(missing_ok=True)
        with tarfile.open(archive, 'w:gz') as package:
            package.add(chart, arcname=name)
    print('IMPORT CHART READY: ' + str(archive))
    print('Run Prepare PCAI Secrets.cmd before importing. Select assets/app-icon.png in the PCAI wizard.')


def kube(target):
    return [executable('kubectl'), '--context', target['context'], '--namespace', target['namespace']]


def prepare_secrets():
    values, target = deployment()
    saved = read_private('secrets.json')
    if not saved:
        raise ValueError('Run Configure PCAI.cmd first.')
    wanted = [(values['litellm']['existingSecret'], {'api-key': saved['api-key']})]
    if values['auth'].get('mode', 'app') == 'app':
        wanted.append((values['auth']['existingSecret'], {k: saved[k] for k in ('client-secret', 'cookie-secret')}))
    print(f"Target: {target['context']} / {target['namespace']}. This updates the app's {len(wanted)} Secret(s).")
    if input('Type the namespace to apply: ').strip() != target['namespace']:
        raise ValueError('Secret update cancelled.')
    for name, data in wanted:
        resource = {'apiVersion': 'v1', 'kind': 'Secret', 'metadata': {'name': name, 'namespace': target['namespace']}, 'type': 'Opaque', 'data': {field: base64.b64encode(value.encode()).decode() for field, value in data.items()}}
        completed = subprocess.run([*kube(target), 'apply', '--server-side', '--field-manager=pcai-app-pack', '-f', '-'], input=json.dumps(resource), text=True, capture_output=True)
        if completed.returncode:
            raise ValueError('Secret update failed. Ask IT to check the context, namespace, ownership and RBAC. No credential output was printed.')
        print(name + ': applied')


def build():
    values, _ = deployment()
    image = values['image']['repository'] + ':' + values['image']['tag']
    run([executable('docker'), 'build', '--platform', 'linux/amd64', '-t', image, '.'])
    print('Image built: ' + image)
    if input('Push this image to the registry? [y/N]: ').strip().lower() == 'y':
        run([executable('docker'), 'push', image])


def deploy():
    _, target = deployment()
    render()
    print(f"Target: {target['context']} / {target['namespace']} / {target['release']}")
    if input('Type the release name to install or upgrade: ').strip() != target['release']:
        raise ValueError('Deployment cancelled.')
    run([executable('helm'), 'upgrade', '--install', target['release'], str(ROOT / 'deploy/chart'), '--kube-context', target['context'], '--namespace', target['namespace'], '-f', str(PRIVATE / 'values.json'), '--atomic', '--wait', '--timeout', '5m'])
    print('Rollout complete. Check browser login and a real model answer before accepting deployment.')


def doctor():
    print('Python:', sys.version.split()[0])
    for name in ('git', 'node', 'docker', 'helm', 'kubectl'):
        print(name + ':', shutil.which(name) or 'not installed (deployment tools are needed only for platform operators)')
    print('Public CA SHA256:', hashlib.sha256((ROOT / 'certs/pcai-ca.crt').read_bytes()).hexdigest())
    print('App key:', 'saved' if read_private('app.json').get('api_key') else 'not configured')


def tools():
    config_path = ROOT / 'opencode.json'
    config = json.loads(config_path.read_text(encoding='utf-8'))
    servers = config['mcp']['servers']
    if ask('Enable Playwright browser MCP? y/n', 'y', lambda value: value in ('y', 'n')) == 'y':
        if not shutil.which('node') or not shutil.which('npx'):
            raise ValueError('Install an approved Node.js LTS release, close this console and rerun Enable Workshop Tools.cmd.')
        servers['playwright']['command'] = (['cmd.exe', '/d', '/c'] if os.name == 'nt' else []) + ['npx', '-y', '@playwright/mcp@0.0.86', '--isolated']
        servers['playwright']['disabled'] = False
    else:
        servers['playwright']['disabled'] = True
    servers['context7']['disabled'] = ask('Enable external Context7 documentation MCP? y/n', 'n', lambda value: value in ('y', 'n')) == 'n'
    fd, temporary = tempfile.mkstemp(prefix='opencode-', suffix='.json', dir=ROOT)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            json.dump(config, output, indent=2)
            output.write('\n')
        Path(temporary).replace(config_path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    print('MCP settings saved. Reopen this project in OpenCode and check /mcps. Complete any service login there.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['setup', 'run', 'configure', 'render', 'prepare-import', 'secrets', 'build', 'deploy', 'doctor', 'tools'])
    args = parser.parse_args()
    if args.command == 'run':
        if not read_private('app.json').get('api_key'):
            setup()
        env = dict(os.environ,
                   APP_AUTH_MODE=os.environ.get('APP_AUTH_MODE', 'local'),
                   IKAWAL_HOST=os.environ.get('IKAWAL_HOST', '127.0.0.1'),
                   IKAWAL_PORT=os.environ.get('IKAWAL_PORT', '5000'))
        host, port = env['IKAWAL_HOST'], env['IKAWAL_PORT']
        print('Open http://' + host + ':' + port + ' . Press Ctrl+C to stop.')
        subprocess.run([sys.executable, '-m', 'app.main'], check=False, env=env)
    else:
        {'setup': setup, 'configure': configure, 'render': render, 'prepare-import': prepare_import, 'secrets': prepare_secrets, 'build': build, 'deploy': deploy, 'doctor': doctor, 'tools': tools}[args.command]()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError, KeyboardInterrupt) as exc:
        print(str(exc) if isinstance(exc, ValueError) else 'The command stopped. Check prerequisites and the preceding output.', file=sys.stderr)
        sys.exit(1)
