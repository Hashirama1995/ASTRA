"""Read-only comparison of ASTRA inputs with the original installation."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
PATTERNS = ('*.ps1', 'opencode.json', 'scripts/*.py', 'scripts/*.ps1',
            '.opencode/skills/*/SKILL.md', 'projects/thermolog-cpp/*.json',
            'projects/thermolog-cpp/*.md', 'projects/logbook-cpp/*.json',
            'projects/logbook-cpp/*.md')


def inputs(root):
    return {p.relative_to(root): p.read_bytes() for pattern in PATTERNS
            for p in root.glob(pattern) if p.is_file()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('installation', type=Path, nargs='?', default=ROOT.parent)
    args = parser.parse_args()
    expected, actual = inputs(ROOT), inputs(args.installation.resolve())
    changes = sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))
    for name in changes:
        print('DIFF', name)
    print(f'{len(expected)} repository inputs, {len(changes)} differences')
    sys.exit(bool(changes))
