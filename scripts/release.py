"""Build only the named clean commit. Publish by exclusive link in dist/."""

import gzip
from hashlib import md5, sha256
from io import BytesIO
from pathlib import Path
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / 'dist'


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def require(condition, problem):
    if not condition:
        raise SystemExit(problem)


def versions():
    app = output('./Launch', '--version')
    deb = output('dpkg-parsechangelog', '-S', 'Version')
    require(re.fullmatch(r'\d+\.\d+\.\d+(-stage\d+(?:\.\d+)?)?', app) and
            re.fullmatch(re.escape(app.replace('-stage', '~stage')) + r'-[1-9]\d*', deb)
            and output('dpkg-parsechangelog', '-S', 'Source') == 'propan-track',
            f'Несовместимые версии: {app} / {deb}')
    print(app, deb, flush=True)
    return app, deb


def members(deb, option, names):
    """Inspect tar headers before reading contents. Never follow archive links."""
    directories = {str(parent) for name in names for parent in Path(name).parents}
    remaining = directories | names
    files = {}
    with tarfile.open(fileobj=BytesIO(subprocess.check_output(['dpkg-deb', option, deb]))) as archive:
        for item in archive:
            name = item.name.removeprefix('./')
            require(name in remaining, f'Лишний или повторный путь: {name}')
            remaining.remove(name)
            directory = name in directories
            mode = 0o755 if directory or name == 'usr/bin/propan-track' else 0o644
            require((item.uid, item.gid, item.mode) == (0, 0, mode), f'Права: {name}')
            require(item.isdir() if directory else item.isreg(), f'Тип: {name}')
            if not directory:
                files[name] = archive.extractfile(item).read()
    require(not remaining, f'Нет путей: {sorted(remaining)}')
    return files, len(directories)


def check_control(source, control, size):
    # Ask dpkg to resolve alternatives, versions and debhelper substitutions
    # with the same rules that produced this binary. -O never updates debian/files.
    expected = subprocess.run(
        ['dpkg-gencontrol', '-O', '-ppropan-track', '-Tdebian/propan-track.substvars',
         f'-VInstalled-Size={size}'], cwd=source, capture_output=True, check=True)
    require(not expected.stderr, expected.stderr.decode())
    require(control == expected.stdout, 'control отличается от результата dpkg-gencontrol')
    require(not re.search(rb'^(Pre-Depends|Conflicts|Breaks|Replaces|Provides|Enhances):',
                          control, re.I | re.M), 'Неожиданные отношения пакетов')


def check_metainfo(xml, desktop):
    """Verify our component contract even when source and package agree."""
    try:
        component = ET.fromstring(xml)
    except ET.ParseError as error:
        raise SystemExit('MetaInfo XML') from error
    require(component.tag == 'component' and component.get('type') == 'desktop-application',
            'MetaInfo component')

    def single(path, text, **attributes):
        nodes = component.findall(path)
        require(len(nodes) == 1 and nodes[0].text == text and nodes[0].attrib == attributes,
                f'MetaInfo {path}')

    # Software 48's PackageKit plugin looks up the desktop path by component ID.
    desktop_id = 'dev.propan.Track.desktop'
    single('id', desktop_id)
    single('name', 'Propan Track')
    single('metadata_license', 'CC0-1.0')
    single('project_license', 'MPL-2.0')
    single('launchable', desktop_id, type='desktop-id')
    project = 'https://github.com/PropanVibe/propan-track'
    single("url[@type='homepage']", project, type='homepage')
    single("url[@type='vcs-browser']", project, type='vcs-browser')
    single("content_rating/content_attribute[@id='social-info']", 'mild', id='social-info')
    ratings = component.findall('content_rating')
    require(len(ratings) == 1 and ratings[0].get('type') == 'oars-1.1', 'MetaInfo rating')
    single('developer/name', 'PropanVibe')
    require(len(component.findall('developer')) == 1 and
            component.find('developer').get('id') == 'dev.propan', 'MetaInfo developer')

    lang = '{http://www.w3.org/XML/1998/namespace}lang'
    languages = ('', 'ru', 'de', 'es', 'fr')
    fields = dict(line.split('=', 1) for line in desktop.splitlines() if '=' in line)
    require(len(component.findall('description')) == 1 and
            not component.find('description').attrib, 'MetaInfo description')
    for path, count in [('summary', 1), ('description/p', 2)]:
        nodes = component.findall(path)
        require(len(nodes) == len(languages) * count, f'MetaInfo {path}')
        for code in languages:
            texts = [n.text.strip() for n in nodes if n.get(lang, '') == code and n.text]
            require(len(texts) == len(set(texts)) == count and all(texts),
                    f'MetaInfo {path} {code}')
            if path == 'summary':
                key = f'Comment[{code}]' if code else 'Comment'
                require(texts[0] == fields.get(key), f'MetaInfo {key}')


MANUAL = 'usr/share/man/man1/propan-track.1.gz'


def check_manual(source, payload):
    require(MANUAL in payload, MANUAL)
    require(gzip.decompress(payload[MANUAL]) == (source/'debian/propan-track.1').read_bytes(),
            'propan-track(1)')


METAINFO = 'usr/share/metainfo/dev.propan.Track.metainfo.xml'


def package_files(source):
    wing = 'propan_track/ui/assets/propan-wing-symbolic.svg'
    files = {METAINFO: source/'data/dev.propan.Track.metainfo.xml',
             'usr/share/propan-track/' + wing: source/wing,
             'usr/bin/propan-track': source/'debian/launcher/propan-track',
             'usr/share/applications/dev.propan.Track.desktop': source/'data/dev.propan.Track.desktop',
             'usr/share/icons/hicolor/scalable/apps/dev.propan.Track.svg': source/'data/dev.propan.Track.svg'}
    for path in (source/'propan_track').rglob('*.py'):
        files['usr/share/propan-track/' + str(path.relative_to(source))] = path
    files['usr/share/doc/propan-track/copyright'] = source/'debian/copyright'
    for lang in ('ru', 'de', 'es', 'fr'):
        relative = f'{lang}/LC_MESSAGES/propan-track.mo'
        files['usr/share/locale/' + relative] = source/'build/locale'/relative
    return files


def check_files(files, payload):
    for name, original in files.items():
        require(name in payload and payload[name] == original.read_bytes(), name)


def check_deb(source, deb, version):
    for key, value in [('Package', 'propan-track'), ('Version', version), ('Architecture', 'all')]:
        require(output('dpkg-deb', '-f', deb, key) == value, key)
    files = package_files(source)
    changelog = 'usr/share/doc/propan-track/changelog.Debian.gz'
    allowed = set(files) | {changelog, MANUAL}
    payload, directories = members(deb, '--fsys-tarfile', allowed)
    check_metainfo(payload[METAINFO], payload['usr/share/applications/dev.propan.Track.desktop'].decode())
    metadata, _ = members(deb, '--ctrl-tarfile', {'control', 'md5sums'})
    # dh_gencontrol counts the package root and the empty DEBIAN directory.
    size = directories + 1 + sum((len(data) + 1023) // 1024 for data in payload.values())
    check_control(source, metadata['control'], size)
    sums = [f'{md5(data).hexdigest()}  {name}' for name, data in payload.items()]
    require(sorted(metadata['md5sums'].decode().splitlines()) == sorted(sums), 'md5sums')
    require(gzip.decompress(payload[changelog]) == (source/'debian/changelog').read_bytes(),
            'changelog')
    check_manual(source, payload)
    check_files(files, payload)
    print('Verified package files:', len(allowed))


def clean_head():
    require(Path(output('git', 'rev-parse', '--show-toplevel')) == ROOT and
            not output('git', 'status', '--porcelain', '--untracked-files=all'),
            'Нужно чистое рабочее дерево Git')
    return output('git', 'rev-parse', '--verify', 'HEAD')


def produce(action):
    app, version = versions()
    check_metainfo((ROOT/'data/dev.propan.Track.metainfo.xml').read_bytes(),
                   (ROOT/'data/dev.propan.Track.desktop').read_text())
    if action == 'version':
        return
    head = clean_head()
    print(head, flush=True)
    prefix = f'propan-track-{app}'
    name = f'{prefix}-src.tar.gz' if action == 'snapshot' else f'propan-track_{version}_all.deb'
    DIST.mkdir(exist_ok=True)
    require(not (DIST/name).exists(), f'Уже существует: {name}')
    with tempfile.TemporaryDirectory(dir=DIST) as tmp:
        work = Path(tmp)
        archive = work/f'{prefix}-src.tar.gz'
        subprocess.run(['git', 'archive', '--format=tar.gz', f'--prefix={prefix}/',
                        '-o', archive, head], check=True)
        source = work/prefix
        subprocess.run(['tar', '-xzf', archive, '-C', work], check=True)
        require(output(source/'Launch', '--version') == app, 'Версия архива')
        require((source/'LICENSE').read_bytes() == Path('/usr/share/common-licenses/MPL-2.0').read_bytes(),
                'MPL-2.0')
        require(f'{prefix}-src.tar.gz' in (source/'debian/copyright').read_text(), 'Source')
        subprocess.run(['./scripts/catalogs.py', 'build'], cwd=source, check=True)
        results = [work/name]
        if action == 'deb':
            subprocess.run(['./scripts/check.sh'], cwd=source, check=True)
            subprocess.run(['dpkg-buildpackage', '-us', '-uc', '-b'], cwd=source, check=True)
            check_deb(source, work/name, version)
        require(clean_head() == head, 'HEAD изменился')
        sums = work/(name + '.sha256')
        with sums.open('x') as log:
            for path in results:
                print(sha256(path.read_bytes()).hexdigest(), '', path.name, file=log)
                print(path.name, path.stat().st_size)
        results.append(sums)
        for path in results:
            require(not os.path.lexists(DIST/path.name), f'Уже существует: {path.name}')
        for path in results:
            os.link(path, DIST/path.name)


if __name__ == '__main__':
    os.chdir(ROOT)
    action, = sys.argv[1:]
    require(action in ('version', 'snapshot', 'deb'), 'version | snapshot | deb')
    produce(action)
