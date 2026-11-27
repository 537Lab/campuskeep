#!/usr/bin/env python3
"""Offline explicit backup/migration CLI. Existing targets are never overwritten."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import data_lifecycle as lifecycle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('preflight'); p.add_argument('--source', required=True)
    p = commands.add_parser('backup'); p.add_argument('--source', required=True); p.add_argument('--destination', required=True); p.add_argument('--allow-running', action='store_true')
    for name in ('migrate', 'restore'):
        p = commands.add_parser(name)
        p.add_argument('--source' if name == 'migrate' else '--snapshot', required=True)
        p.add_argument('--target', required=True)
        p.add_argument('--channel', choices=lifecycle.CHANNELS, required=True)
        p.add_argument('--test-root', action='store_true', help='Allow an explicitly isolated fresh test directory')
        if name == 'migrate': p.add_argument('--allow-running', action='store_true')
    p = commands.add_parser('activate-restore'); p.add_argument('--snapshot', required=True); p.add_argument('--channel', choices=lifecycle.CHANNELS, default='beta'); p.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        if args.command == 'preflight': result = lifecycle.preflight(args.source)
        elif args.command == 'backup': result = lifecycle.backup(args.source, args.destination, allow_running=args.allow_running)
        elif args.command == 'activate-restore': result = lifecycle.activate_restore(args.snapshot, args.channel, apply=args.apply)
        elif args.command == 'restore': result = lifecycle.restore(args.snapshot, args.target, args.channel, allow_test_root=args.test_root)
        else: result = lifecycle.migrate(args.source, args.target, args.channel, allow_running=args.allow_running, allow_test_root=args.test_root)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, 'Data operation refused: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
