"""Small dependency-free MCP stdio server. Processing lives in durable workers."""
import json
import subprocess
from pathlib import Path
import sys

from external_control import VERSION, JOB_SCHEMA, SCHEMAS, core, obj, probe_media

PROTOCOLS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')


def tool(name, description, schema, readonly=True, destructive=False):
    return {'name': name, 'description': description, 'inputSchema': schema,
            'annotations': {'readOnlyHint': readonly, 'destructiveHint': destructive,
                            'idempotentHint': readonly or name == 'upscaler_cancel', 'openWorldHint': False}}


JOB_ID = dict(obj({'job_id': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}}), required=['job_id'])
TOOLS = [
    tool('upscaler_options', 'List supported processing actions, options and GUI-aligned defaults. No processing.', obj({})),
    tool('upscaler_doctor', 'Check installed local engines and GPU/NVENC availability. Does not install engines.', obj({})),
    tool('upscaler_probe', 'Read local video/image metadata including codec, pixel format and bit depth.',
         dict(obj({'path': {'type': 'string', 'description': 'Absolute local media path'}}), required=['path'])),
    tool('upscaler_submit', 'Start one background upscale/denoise/image-correction job. Returns a job ID immediately. '
         'Poll upscaler_status until completed/failed/cancelled; do not claim success before completed. '
         'Absolute paths required. Existing output protected by default. Image directory output must be a new separate directory. '
         'Only one GUI or external processing pipeline at a time. No automatic engine installation.',
         JOB_SCHEMA, readonly=False, destructive=True),
    tool('upscaler_status', 'Get job state, progress (0..1), output paths, errors and recent logs. Works across server restarts.', JOB_ID),
    tool('upscaler_list_jobs', 'List recent local jobs.', obj({'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'default': 20}})),
    tool('upscaler_cancel', 'Request cooperative cancellation. Poll status to confirm. Completed output is not deleted.',
         JOB_ID, readonly=False, destructive=True),
]


class RpcError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def call_tool(store, name, args):
    definition = next((t for t in TOOLS if t['name'] == name), None)
    if not definition:
        raise RpcError(-32602, 'Unknown tool')
    if not isinstance(args, dict):
        raise RpcError(-32602, 'Tool arguments must be an object')
    try:
        if name != 'upscaler_submit':
            schema = definition['inputSchema']
            if set(args) - set(schema['properties']) or any(key not in args for key in schema.get('required', [])):
                raise ValueError('Unexpected or missing tool arguments')
        if name == 'upscaler_options':
            result = {'version': VERSION, 'actions': SCHEMAS, 'job_schema': JOB_SCHEMA}
        elif name == 'upscaler_doctor':
            result = {'engines': core.engine_status(), 'job_directory': str(store.root)}
        elif name == 'upscaler_probe':
            if not isinstance(args['path'], str) or not Path(args['path']).is_absolute():
                raise ValueError('An absolute local media path is required')
            result = probe_media(args['path'])
        elif name == 'upscaler_submit':
            result = store.submit(args, absolute=True)
        elif name == 'upscaler_status':
            result = store.status(args['job_id'])
        elif name == 'upscaler_cancel':
            result = store.cancel(args['job_id'])
        else:
            result = {'jobs': store.list_jobs(args.get('limit', 20))}
        return {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)}],
                'structuredContent': result, 'isError': False}
    except (ValueError, OSError, core.PipelineError, TimeoutError, subprocess.TimeoutExpired) as exc:
        return {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True}


def serve(store):
    initialized = False
    ready = False
    for line in iter(lambda: sys.stdin.readline(1024 * 1024 + 1), ''):
        if not line.strip():
            continue
        request_id = None
        try:
            if len(line) > 1024 * 1024:
                raise RpcError(-32600, 'Message too large')
            try:
                request = json.loads(line, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            except ValueError:
                raise RpcError(-32700, 'Invalid JSON')
            if not isinstance(request, dict) or request.get('jsonrpc') != '2.0' or not isinstance(request.get('method'), str):
                raise RpcError(-32600, 'Invalid JSON-RPC request')
            request_id = request.get('id')
            if 'id' in request and (not isinstance(request_id, (int, str)) or isinstance(request_id, bool)):
                request_id = None
                raise RpcError(-32600, 'Request ID must be a string or integer')
            method = request['method']
            params = request.get('params', {})
            if not isinstance(params, dict):
                raise RpcError(-32602, 'params must be an object')
            if 'id' not in request:
                if method == 'notifications/initialized' and initialized:
                    ready = True
                continue
            if method == 'initialize':
                if initialized or not isinstance(params.get('protocolVersion'), str):
                    raise RpcError(-32602, 'Invalid initialization')
                protocol = params['protocolVersion']
                result = {'protocolVersion': protocol if protocol in PROTOCOLS else PROTOCOLS[0],
                          'capabilities': {'tools': {}}, 'serverInfo': {'name': 'video-upscaler', 'version': VERSION},
                          'instructions': 'Local processing. Submit jobs, then poll status. Jobs survive MCP disconnect. '
                          'Use absolute paths; original files are protected. No automatic engine installation.'}
                initialized = True
            elif method == 'ping':
                result = {}
            elif not ready:
                raise RpcError(-32000, 'Initialize the MCP session first')
            elif method == 'tools/list':
                if params.get('cursor'):
                    raise RpcError(-32602, 'No further tool pages')
                result = {'tools': TOOLS}
            elif method == 'tools/call':
                result = call_tool(store, params.get('name'), params.get('arguments', {}))
            else:
                raise RpcError(-32601, 'Method not found')
            response = {'jsonrpc': '2.0', 'id': request_id, 'result': result}
        except RpcError as exc:
            response = {'jsonrpc': '2.0', 'id': request_id, 'error': {'code': exc.code, 'message': exc.message}}
        except Exception as exc:
            print(f'MCP internal error: {exc}', file=sys.stderr, flush=True)
            response = {'jsonrpc': '2.0', 'id': request_id, 'error': {'code': -32603, 'message': 'Internal error'}}
        print(json.dumps(response, ensure_ascii=False, allow_nan=False), flush=True)
        if len(line) > 1024 * 1024:
            return 1
    return 0
