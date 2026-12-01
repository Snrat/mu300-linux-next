#!/usr/bin/env python3
"""Run independent release checks at once and report each as one block.

Reads one check per line from stdin: NAME<TAB>SHELL COMMAND. Blank lines and
lines starting with # are ignored. Each command runs with /bin/sh -c in the
caller's environment; its stdout and stderr are kept together and printed when
it ends, so concurrent checks never interleave. After a failure no further
check starts; the running ones finish, then the runner exits 1 and names every
failed check. U30PRO_CHECK_JOBS sets how many run at once (default 4: with 8,
podman exec/run contention made a container-heavy check fail once).
"""
import os
import subprocess
import sys
import tempfile
import time


def parse(lines):
    checks = []
    for number, line in enumerate(lines, 1):
        line = line.rstrip('\r\n')
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        name, tab, command = line.partition('\t')
        if not tab or not name.strip() or not command.strip():
            raise ValueError(f'check line {number}: expected NAME<TAB>COMMAND')
        checks.append((name.strip(), command))
    names = [name for name, _ in checks]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError('repeated check names: ' + ', '.join(repeated))
    if not checks:
        raise ValueError('no checks given')
    return checks


def run_all(checks, jobs, out=sys.stdout, poll=0.2):
    """Run checks with at most jobs at once; return the names that failed."""
    if jobs < 1:
        raise ValueError('jobs must be at least 1')
    pending, running, failed = list(checks), {}, []
    try:
        while pending or running:
            while pending and len(running) < jobs and not failed:
                name, command = pending.pop(0)
                log = tempfile.TemporaryFile()
                process = subprocess.Popen(['/bin/sh', '-c', command], stdin=subprocess.DEVNULL,
                                           stdout=log, stderr=subprocess.STDOUT)
                running[name] = (process, log, time.monotonic())
            if pending and failed and not running:
                break
            done = [name for name, (process, _, _) in running.items() if process.poll() is not None]
            if not done:
                time.sleep(poll)
                continue
            for name in done:
                process, log, started = running.pop(name)
                log.seek(0)
                output = log.read().decode('utf-8', 'replace')
                log.close()
                verdict = 'passed' if process.returncode == 0 else f'FAILED (exit {process.returncode})'
                out.write(f'=== {name}: {verdict} in {time.monotonic() - started:.0f} s\n{output}')
                if output and not output.endswith('\n'):
                    out.write('\n')
                out.flush()
                if process.returncode:
                    failed.append(name)
    finally:
        for process, log, _ in running.values():
            process.kill()
            process.wait()
            log.close()
    skipped = [name for name, _ in pending]
    if skipped:
        out.write('Not started after the failure: ' + ', '.join(skipped) + '\n')
    return failed


def main():
    checks = parse(sys.stdin)
    jobs = int(os.environ.get('U30PRO_CHECK_JOBS') or 4)
    started = time.monotonic()
    failed = run_all(checks, jobs)
    print(f'{len(checks)} checks, {jobs} at a time, {time.monotonic() - started:.0f} s', flush=True)
    if failed:
        sys.exit('Failed checks: ' + ', '.join(failed))


if __name__ == '__main__':
    main()
