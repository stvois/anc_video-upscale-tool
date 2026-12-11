"""One processing pipeline per user-data directory, shared by GUI and automation."""
from contextlib import contextmanager
import os
from pathlib import Path


@contextmanager
def file_lock(path: Path, message: str = '다른 작업이 처리 중입니다. 완료하거나 취소한 뒤 다시 실행하세요.'):
    from video_upscaler_core import PipelineError
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open('a+b')
    locked = False
    try:
        if handle.seek(0, 2) == 0:
            handle.write(b'0'); handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as exc:
            raise PipelineError(message) from exc
        yield
    finally:
        if locked:
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def processing_lock():
    from video_upscaler_core import USER_DATA_DIR
    return file_lock(USER_DATA_DIR / 'processing.lock')
