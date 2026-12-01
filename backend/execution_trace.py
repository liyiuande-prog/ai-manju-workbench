"""Persistent, bounded execution summaries; never store prompts or model reasoning."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import time
import uuid

from . import task_store

CURRENT = ContextVar('execution_trace', default=None)
PROCESS_ID = uuid.uuid4().hex
FIELDS = {'tool', 'model', 'attempt', 'maxTokens', 'inputCharacters', 'outputCharacters',
          'imageCount', 'elapsedSeconds', 'httpStatus', 'errorType', 'finishReason',
          'completionTokens', 'count', 'jobId', 'phase', 'receivedChunks', 'apiType'}


def emit(kind, message, **details):
    current = CURRENT.get()
    if current is None:
        return
    store, record = current
    if kind == 'task.paused':
        record['status'] = 'paused'
    event = {'time': datetime.now(timezone.utc).isoformat(), 'kind': kind,
             'message': str(message)[:1500],
             **{k: v for k, v in details.items() if k in FIELDS and isinstance(v, (str, int, float, bool))}}
    if kind == 'model.progress' and record['events'] and record['events'][-1]['kind'] == kind:
        record['events'][-1] = event
    else:
        record['events'] = (record['events'] + [event])[-120:]
    record['message'] = event['message']
    record['elapsedSeconds'] = round(time.monotonic() - record['_start'], 1)
    task_store.write(store, record['id'], {k: v for k, v in record.items() if k != '_start'})


@contextmanager
def scope(store, title, job_id=None, request_id=None):
    record = {'id': 'trace_' + uuid.uuid4().hex, 'kind': 'activity', 'title': title,
              'status': 'running', 'events': [], 'owner': PROCESS_ID,
              'startedAt': datetime.now(timezone.utc).isoformat(), '_start': time.monotonic()}
    if job_id:
        record['jobId'] = job_id
    if request_id:
        record['requestId'] = request_id
    token = CURRENT.set((store, record))
    try:
        emit('task.start', title)
        yield record
    except BaseException as exc:
        record['status'] = 'error'
        # Only deliberate application errors are displayable; transport errors may contain secrets.
        message = str(exc) if isinstance(exc, ValueError) else '执行异常，请核对任务状态'
        emit('task.error', message, errorType=type(exc).__name__)
        raise
    else:
        if record['status'] == 'running':
            record['status'] = 'complete'
            emit('task.complete', '本次处理已完成')
    finally:
        CURRENT.reset(token)


def fail(message):
    current = CURRENT.get()
    if current:
        current[1]['status'] = 'error'
        emit('task.error', message)


def snapshot(record=None):
    if record is None:
        current = CURRENT.get()
        record = current[1] if current else None
    if not record:
        return None
    result = {k: v for k, v in record.items() if k not in ('owner', '_start')}
    if result['status'] == 'running':
        if record.get('owner') != PROCESS_ID:
            result.update(status='interrupted', message='服务重启中断了此次处理，请核对任务后继续')
        else:
            result['elapsedSeconds'] = round((datetime.now(timezone.utc) - datetime.fromisoformat(record['startedAt'])).total_seconds(), 1)
    return result


def get(store, trace_id):
    if not isinstance(trace_id, str) or not trace_id.startswith('trace_'):
        raise ValueError('执行记录标识无效')
    record = task_store.read(store, trace_id)
    return snapshot(record) if record else None


def recent(store, limit=12, request_id=None):
    summaries = task_store.summaries(store, limit=80 if request_id else limit, prefix='trace_')
    result = []
    for row in summaries:
        record = task_store.read(store, row['id'])
        if not record:
            continue
        if request_id and record.get('requestId') != request_id:
            continue
        result.append(snapshot(record))
        if len(result) >= limit:
            break
    return result
