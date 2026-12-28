#!/usr/bin/env python3
"""Start smoke test of one add-on image (WOOW pipeline component-updates/396, Q600).

Starts IMAGE once, the way the App Store's upgrade test starts a version: under the Store's mock Supervisor
(.addon-sync/mock_supervisor.py), with /data/options.json from config.yaml's defaults plus
upgrade-check/options.yaml, the config.yaml `privileged` capabilities, host_network and init as Supervisor applies
them (with --ha-core, also the Store's test HA Core, onboarded, behind the mock: the Store registry's
upgrade_comparison.ha_core), and the same startup probe (watchdog, else ingress, else webui, else none) and stable_seconds
(upgrade-check/settings.yaml may change both). No real Supervisor or HA Core runs.

With --hooks, the repo's upgrade-check hooks (seed, then verify, then smoke, the ones present) then run against
that same running container, as the Store runs them (from the mock Supervisor's container): seed writes data and
verify reads it back, on one version instead of across an upgrade. A hook that fails fails the test.

It fails when the add-on did not start, or when its log up to the end of the start (before any hook runs) has an
error line: one with an error level, the rule of version_control's rebuild start check (tools/rebuild.py LOG_ERROR /
LOG_EXPECTED), or a lowercase `error:` or Node/JavaScript-style `Error:` / `TypeError:` line, which that rule misses
(a count such as "0 errors" is not an error line). Error lines logged later, while the hooks run, are only warnings:
the hooks judge their own work, and some of it (Immich's verify deletes an upload while Immich still indexes it) makes
the add-on log an error.

  python ci/addon_smoke.py --tooling <Store checkout>/.addon-sync --addon-dir knxd --image local/knxd:0.6.1

An add-on with host_network: true runs in the host's network namespace, so it would serve DHCP, DNS or KNX on the
machine's real network: the script refuses it (exit 2) unless GITHUB_ACTIONS=true, that is, outside a GitHub-hosted
runner.

--tooling is a checkout of WOOWTECH/Woow_HA_App_Store at a fixed commit (the workflow pins it). Needs Docker and
PyYAML. Exit 0: started with no error line; 1: did not start or logged an error; 2: the test could not run.
"""
import argparse, os, pathlib, re, subprocess, sys, tempfile

# version_control tools/rebuild.py: an error *level* (bashio/Python logging, Go level=, nginx [error]), not the word;
# plus a lowercase `error:` and a Node/JavaScript `Error:` / `TypeError:` / `PostgresError:` (component-updates/396
# review), which have no level. The colon must follow the word directly: "0 errors", "lastError:" and "on_error:" are
# not error lines.
LOG_ERROR = re.compile(r'\b(?:ERROR|FATAL|CRITICAL)\b|\blevel=(?:error|fatal)\b|\[(?:error|crit|alert|emerg)\]'
                       r'|\berror:|\b(?:[A-Z][A-Za-z]*)?Error:')
# Lines that tools/rebuild.py also accepts on a first start from empty data.
LOG_EXPECTED = re.compile(r'ERROR:\s+relation "system_metadata" does not exist|FATAL:\s+the database system is starting up')
ANSI = re.compile(r'\x1b\[[0-9;]*m')


def error_lines(log):
    """The log lines that carry an error level and are not an expected first-start line."""
    return [line for line in (ANSI.sub('', l) for l in log.splitlines()) if LOG_ERROR.search(line) and not LOG_EXPECTED.search(line)]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--tooling', required=True, type=pathlib.Path, help="the Store checkout's .addon-sync directory")
    p.add_argument('--addon-dir', required=True, type=pathlib.Path)
    p.add_argument('--image', required=True)
    p.add_argument('--log', type=pathlib.Path, help='also write the whole container log here')
    p.add_argument('--ha-core', action='store_true', help="start the Store's test HA Core first (registry upgrade_comparison.ha_core)")
    p.add_argument('--hooks', action='store_true', help="also run upgrade-check/seed, verify and smoke against the started add-on")
    a = p.parse_args(argv)
    sys.path.insert(0, str(a.tooling.resolve()))
    import yaml

    config = yaml.safe_load((a.addon_dir / 'config.yaml').read_text(encoding='utf-8'))
    # Checked before anything is imported or started from the Store tooling.
    if config.get('host_network') is True and os.environ.get('GITHUB_ACTIONS') != 'true':
        print(f'::error title=Smoke test refused::{config.get("slug")} has host_network: true, so it would run on this '
              "machine's real network (DHCP, DNS, KNX...); it runs only on a GitHub-hosted runner (GITHUB_ACTIONS=true)")
        return 2
    import upgrade_runtime as rt
    from upgrade_check import startup_probe, upgrade_settings
    hooks = a.addon_dir / 'upgrade-check'
    settings_path = hooks / 'settings.yaml'
    settings = yaml.safe_load(settings_path.read_text(encoding='utf-8')) if settings_path.exists() else None
    given = rt.read_test_options(hooks) if hooks.is_dir() else None
    if given:
        rt.check_test_options(given, (config,))
    (options,), _ = rt.build_test_options((config,), given)
    rt.capabilities(config, config.get('slug'), str(config.get('version')))
    probe = startup_probe(config, settings)
    hook_timeout = upgrade_settings(settings)['hook_timeout']
    hook_runs = []
    with tempfile.TemporaryDirectory(prefix='addon-smoke-') as work:
        env = rt.UpgradeTestEnv(work, hooks.resolve() if hooks.is_dir() else None, a.ha_core)
        try:
            env.open()
            if rt.with_audio(config):
                env.start_audio()
            if a.ha_core:
                core_ok, core_detail, _, core_logs = env.start_core()
                print(f'test HA Core ({rt.CORE_IMAGE}): {core_detail}')
                if not core_ok:
                    print(f'::error title=Test HA Core did not start::{core_detail}\n{core_logs}')
                    return 1
            container = env.start('new', a.image, config, options)
            ok, detail, _ = rt.wait_started(env, container, probe, rt.addon_ip(config))
            start_log = rt._logs(container, 'all')
            if ok and a.hooks:
                for hook in ('seed', 'verify', 'smoke'):
                    if (hooks / hook).is_file():
                        hook_runs.append(env.run_hook(hook, 'new', a.image, config, hook_timeout))
            log = rt._logs(container, 'all')
            calls = env.supervisor_calls()
        finally:
            env.close()
    if a.log:
        a.log.write_text(log, encoding='utf-8')
    print(f'{config.get("slug")} {config.get("version")} ({a.image}), probe {probe["method"]}: {detail}')
    unmocked = calls.get('unmocked') if isinstance(calls, dict) else None
    if unmocked:
        print(f'note: Supervisor calls the mock does not answer: {unmocked}')
    for run in hook_runs:
        print(f'hook {run["hook"]}: {"passed" if run["passed"] else "FAILED"} ({run["detail"]})')
        for check in run['checks']:
            print(f'  {check.get("result")}: {check.get("name")} {check.get("detail") or ""}'.rstrip())
        if not run['passed']:
            print(f'::error title=Hook {run["hook"]} failed::{run["detail"]}')
            print(run['output'])
    hooks_ok = all(run['passed'] for run in hook_runs)
    errors = error_lines(start_log)
    for line in errors:
        print(f'::error title=Error line in the add-on log::{line[:500]}')
    later = error_lines(log)[len(errors):]
    for line in later:
        print(f'::warning title=Error line logged while the hooks ran::{line[:500]}')
    if not ok:
        print(f'::error title=Add-on did not start::{detail}')
        print('--- last 60 log lines ---\n' + '\n'.join(log.splitlines()[-60:]))
    passed = ok and hooks_ok and not errors
    print(f'smoke: {"passed" if passed else "FAILED"} (started: {ok}, hooks: {len([r for r in hook_runs if r["passed"]])}/{len(hook_runs)} passed, '
          f'error lines at start: {len(errors)}, later: {len(later)}, log lines: {len(log.splitlines())})')
    return 0 if passed else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as e:
        print(f'::error title=Smoke test could not run::{type(e).__name__}: {e}')
        raise SystemExit(2)
