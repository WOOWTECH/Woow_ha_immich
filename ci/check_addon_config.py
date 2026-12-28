#!/usr/bin/env python3
"""config.yaml check of add-ons (WOOW pipeline component-updates/396, Q600).

  python ci/check_addon_config.py <addon dir> [<addon dir> ...]

Checks what a Supervisor install or the App Store would trip on, without a Supervisor:
- config.yaml parses as a mapping and has name, slug, version, description and arch;
- slug is lowercase letters, digits, '_' or '-'; version is a string with no spaces;
- arch lists only Supervisor architectures, includes amd64 (every Intel machine) and has no duplicates;
- image, when set, is a lowercase registry path (an {arch} placeholder is allowed);
- every option key has a schema entry (unless schema is false), and `privileged` is a list of strings;
- build.yaml, when present, parses, and its build_from covers every architecture config.yaml lists;
- CHANGELOG.md, when present, mentions the version (a warning only: mirrored add-ons keep upstream's file).
Exit 1 with one ::error line per problem.
"""
import pathlib, re, sys
import yaml

ARCHES = {'aarch64', 'amd64', 'armhf', 'armv7', 'i386'}
SLUG = re.compile(r'^[a-z0-9_-]+$')
IMAGE = re.compile(r'^[a-z0-9.\-_/:{}]+$')


def check(addon):
    problems = []
    def bad(msg):problems.append(f'{addon}/config.yaml: {msg}')
    path = addon / 'config.yaml'
    if not path.is_file():
        return [f'{addon}: no config.yaml']
    try:config = yaml.safe_load(path.read_text(encoding='utf-8'))
    except yaml.YAMLError as e:
        return [f'{path}: not valid YAML ({e})']
    if not isinstance(config, dict):
        return [f'{path}: not a mapping']
    for key in ('name', 'slug', 'version', 'description', 'arch'):
        if config.get(key) in (None, '', []):bad(f'has no {key}')
    slug, version, arch = config.get('slug'), config.get('version'), config.get('arch') or []
    if slug is not None and not SLUG.match(str(slug)):bad(f'slug {slug!r} has characters Supervisor does not accept')
    if version is not None and (not isinstance(version, str) or not version.strip() or ' ' in version):
        bad(f'version {version!r} must be a quoted string without spaces')
    if not isinstance(arch, list):bad('arch must be a list')
    else:
        unknown = sorted(set(map(str, arch)) - ARCHES)
        if unknown:bad(f'arch has unknown architectures {unknown}')
        if 'amd64' not in arch:bad('arch does not list amd64')
        if len(set(arch)) != len(arch):bad('arch lists an architecture twice')
    image = config.get('image')
    if image is not None and (not isinstance(image, str) or not IMAGE.match(image)):bad(f'image {image!r} is not a lowercase registry path')
    schema, options = config.get('schema'), config.get('options')
    if options is not None and not isinstance(options, dict):bad('options must be a mapping')
    if schema not in (None, False) and not isinstance(schema, dict):bad('schema must be a mapping or false')
    if isinstance(options, dict) and isinstance(schema, dict):
        missing = sorted(set(options) - set(schema))
        if missing:bad(f'options without a schema entry: {missing}')
    privileged = config.get('privileged')
    if privileged is not None and not (isinstance(privileged, list) and all(isinstance(p, str) for p in privileged)):
        bad('privileged must be a list of capability names')
    build = addon / 'build.yaml'
    if build.is_file():
        try:data = yaml.safe_load(build.read_text(encoding='utf-8')) or {}
        except yaml.YAMLError as e:
            problems.append(f'{build}: not valid YAML ({e})'); data = {}
        build_from = data.get('build_from') if isinstance(data, dict) else None
        if isinstance(build_from, dict) and isinstance(arch, list):
            gaps = sorted(set(arch) - set(build_from))
            if gaps:problems.append(f'{build}: build_from has no base image for {gaps}')
    changelog = addon / 'CHANGELOG.md'
    if changelog.is_file() and isinstance(version, str) and version not in changelog.read_text(encoding='utf-8'):
        print(f'::warning title=config.yaml check::{changelog}: does not mention version {version}')
    return problems


def main(argv):
    if not argv:
        print(__doc__); return 2
    problems = [p for d in argv for p in check(pathlib.Path(d))]
    for p in problems:print(f'::error title=config.yaml check::{p}')
    print(f'config.yaml check: {len(argv)} add-on(s), {len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
