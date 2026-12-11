"""Console entry point. GUI startup remains video_upscaler_gui.py / VideoUpscaler.exe."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import subprocess
import time

from external_control import (VERSION, SCHEMAS, JOB_SCHEMA, JobStore, TERMINAL,
                              load_json, probe_media, core)


def emit(value):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def configuration(client):
    if getattr(sys, 'frozen', False):
        command, arguments = str(Path(sys.executable).resolve()), ['mcp']
    else:
        command, arguments = sys.executable, [str(Path(__file__).resolve()), 'mcp']
    if client in {'claude-desktop', 'claude-code'}:
        return {'mcpServers': {'video-upscaler': {'command': command, 'args': arguments}}}
    return {'toml': '[mcp_servers.video-upscaler]\ncommand = ' + json.dumps(command) +
            '\nargs = ' + json.dumps(arguments) + '\n'}


def parser():
    result = Parser(description='Video/image upscaler CLI and local stdio MCP server. JSON output; diagnostics on stderr.')
    result.add_argument('--version', action='version', version=VERSION)
    commands = result.add_subparsers(dest='command', required=True)
    commands.add_parser('options', help='List actions, defaults and JSON schemas')
    commands.add_parser('doctor', help='Check installed processing engines; does not install anything')
    probe = commands.add_parser('probe', help='Inspect a local video/image file')
    probe.add_argument('path')
    for action, schema in SCHEMAS.items():
        command = commands.add_parser(action, aliases=['upscale'] if action == 'upscale-video' else [],
                                      help=f'Process {action}; use options for the full schema')
        command.set_defaults(action=action)
        command.add_argument('--input', required=True, **({'nargs': '+'} if action.endswith('-image') else {}), help='File/folder; image actions accept multiple files')
        command.add_argument('--output', required=True)
        command.add_argument('--options-file', help='JSON object of processing options')
        command.add_argument('--overwrite', action='store_true', help='Replace an existing single output file; never the input')
        command.add_argument('--background', action='store_true', help='Return a durable job ID immediately')
        command.add_argument('--events', action='store_true', help='Emit NDJSON progress and final result')
        for key, definition in schema['properties'].items():
            if definition['type'] == 'array':
                command.add_argument('--' + key.replace('_', '-'), nargs='+', choices=definition['items']['enum'])
            elif definition['type'] == 'object':
                command.add_argument('--' + key, type=json.loads, help='JSON object; see options schema')
            elif definition['type'] == 'boolean':
                command.add_argument('--' + key.replace('_', '-'), action=argparse.BooleanOptionalAction, default=None)
            else:
                kind = int if definition['type'] == 'integer' else float if definition['type'] == 'number' else str
                command.add_argument('--' + key.replace('_', '-'), type=kind, choices=definition.get('enum'))
    for name in ('run', 'submit'):
        command = commands.add_parser(name, help='Run a JSON job (paths relative to the job file)')
        command.add_argument('--job', required=True)
        command.add_argument('--events', action='store_true')
    for name in ('status', 'cancel'):
        command = commands.add_parser(name)
        command.add_argument('job_id')
    command = commands.add_parser('list-jobs')
    command.add_argument('--limit', type=int, default=20)
    command = commands.add_parser('mcp', help='Run the MCP server over stdin/stdout; no network listener')
    command.add_argument('--stdio', action='store_true', help='Explicit stdio transport (the default)')
    command = commands.add_parser('mcp-config', help='Print a client configuration snippet; does not change client settings')
    command.add_argument('--client', choices=['claude-desktop', 'claude-code', 'codex'], required=True)
    command = commands.add_parser('_worker', help=argparse.SUPPRESS)
    command.add_argument('job_id')
    return result


def wait_job(store, state, events=False):
    previous = None
    try:
        while True:
            current = (state['state'], state['progress'], state['message'])
            if events and current != previous:
                emit({'type': 'progress', **{key: state[key] for key in ('job_id', 'state', 'progress', 'message')}})
                previous = current
            if state['state'] in TERMINAL:
                emit({'type': 'result', **state})
                return 0 if state['state'] == 'completed' else 130 if state['state'] == 'cancelled' else 1
            time.sleep(.25)
            state = store.status(state['job_id'])
    except KeyboardInterrupt:
        store.cancel(state['job_id'])
        emit({'type': 'cancel_requested', 'job_id': state['job_id'],
              'message': 'Cancellation requested; use status to confirm completion.'})
        return 130


def main(argv=None):
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='strict')
    try:
        args = parser().parse_args(argv)
        store = JobStore()
        if args.command == 'mcp':
            from upscaler_mcp import serve
            return serve(store)
        if args.command == '_worker':
            return store.run_worker(args.job_id)
        if args.command == 'options':
            emit({'version': VERSION, 'actions': SCHEMAS, 'job_schema': JOB_SCHEMA,
                  'notes': ['GUI processing defaults are used.', 'MCP requires absolute paths.',
                            'Video denoising HEVC is 10-bit.', 'Outputs are staged and only published on success.']})
        elif args.command == 'doctor':
            emit({'version': VERSION, 'engines': core.engine_status(), 'job_directory': str(store.root)})
        elif args.command == 'probe':
            emit(probe_media(args.path))
        elif args.command == 'mcp-config':
            emit(configuration(args.client))
        elif args.command == 'status':
            emit(store.status(args.job_id))
        elif args.command == 'cancel':
            emit(store.cancel(args.job_id))
        elif args.command == 'list-jobs':
            emit({'jobs': store.list_jobs(args.limit)})
        else:
            if args.command in {'run', 'submit'}:
                job_path = Path(args.job).expanduser().resolve()
                spec = load_json(job_path)
                base = job_path.parent
            else:
                options = load_json(args.options_file) if args.options_file else {}
                if not isinstance(options, dict):
                    raise ValueError('Options file must contain a JSON object')
                for key in SCHEMAS[args.action]['properties']:
                    value = getattr(args, key)
                    if value is not None:
                        options[key] = value
                spec = dict(action=args.action, input=args.input[0] if isinstance(args.input, list) and len(args.input)==1 else args.input, output=args.output,
                            options=options, overwrite=args.overwrite)
                base = None
            state = store.submit(spec, base=base)
            if args.command == 'submit' or getattr(args, 'background', False):
                emit(state)
            else:
                return wait_job(store, state, args.events)
        return 0
    except (ValueError, OSError, core.PipelineError, TimeoutError, subprocess.TimeoutExpired) as exc:
        emit({'error': str(exc), 'type': 'error'})
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
