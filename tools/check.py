"""Run syntax checks and regression tests from any working directory."""
from pathlib import Path
import ast
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def run(command):
    print('\n> ' + ' '.join(map(str, command)), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main():
    for folder in ('backend', 'tests'):
        for path in (ROOT / folder).glob('*.py'):
            ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    for path in [*(ROOT / 'frontend/js').glob('*.js'), ROOT / 'tools/workflow_bridge.cjs']:
        run(['node', '--check', str(path.relative_to(ROOT))])
    run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*.py'])
    run(['node', '--test', *[str(p.relative_to(ROOT)) for p in sorted((ROOT / 'tests').glob('*.test.cjs'))]])
    print('\nAll checks passed.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode)
