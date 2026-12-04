"""JSON command-line interface for the offline teaching model."""
import argparse
import sqlite3

from . import audit, demo
from .protocol import COMMANDS, ProtocolError, encode, load
from .store import Store


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ProtocolError(message)


def parse(argv):
    parser = Parser(prog='python -m cablelay')
    parser.add_argument('--db', required=True)
    commands = parser.add_subparsers(dest='group', required=True)
    commands.add_parser('init')
    commands.add_parser('seed').add_argument('--file', required=True)
    for group in ('deck', 'shape', 'bed'):
        actions = commands.add_parser(group).add_subparsers(dest='action', required=True)
        for command in COMMANDS:
            if command.startswith(group + ' '):
                actions.add_parser(command.split()[1]).add_argument('--file', required=True)
    for name in ('show', 'audit'):
        commands.add_parser(name).add_argument('--scene', required=True)
    commands.add_parser('demo').add_argument('--case', choices=['all'], required=True)
    return parser.parse_args(argv)


def dispatch(args):
    if args.group == 'demo':
        return demo.run(args.db)
    if args.group in ('show', 'audit'):
        with Store(args.db, readonly=True) as store:
            if args.group == 'audit':
                return audit.audit(store, args.scene)
            return 0, {'reason': 'OK', **store.show(args.scene)}
    if args.group == 'init':
        with Store(args.db) as store:
            store.init()
        return 0, {'reason': 'OK'}
    command = args.group if args.group == 'seed' else f'{args.group} {args.action}'
    try:
        req = load(args.file)
    except OSError as exc:
        raise ProtocolError(str(exc)) from exc
    with Store(args.db) as store:
        return store.apply(command, req)


def main(argv=None):
    try:
        code, result = dispatch(parse(argv))
    except ProtocolError as exc:
        code, result = 2, {'reason': 'PROTOCOL_ERROR', 'detail': str(exc)}
    except (sqlite3.Error, OSError) as exc:
        code, result = 3, {'reason': 'STORAGE_ERROR', 'detail': str(exc)}
    print(encode(result))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
