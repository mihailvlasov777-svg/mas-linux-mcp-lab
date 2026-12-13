"""Local Linux prototype: persistent one-shot admission, no external listener.
State directory must be preprovisioned, durable, trusted, and not writable by app.
Not protection against host administrator, storage rollback or supervisor loss.
"""
import os
import re
import stat
import time
from pathlib import Path


def claim_once(directory, build):
    if not re.fullmatch(r'[a-f0-9]{32}', build):
        raise ValueError('BUILD_INVALID')
    # No automatic creation, cleanup, or reuse. Linux only.
    if not hasattr(os, 'O_NOFOLLOW') or not hasattr(time, 'CLOCK_BOOTTIME'):
        raise RuntimeError('LINUX_REQUIRED')
    fd = os.open(Path(directory), os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError('STATE_DIR_UNTRUSTED')
        marker = os.open('consumed', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(marker, 'wb') as f:
                f.write((build+'\n').encode('ascii'))
                f.flush(); os.fsync(f.fileno())
            os.fsync(fd)
        except BaseException:
            # Never remove a partially created marker; fail closed.
            raise
    finally:
        os.close(fd)


def remaining(expires, start_wall, start_elapsed, wall, elapsed):
    """Independent bounds, rollback relative to start is refusal."""
    if wall < start_wall or elapsed < start_elapsed:
        return 0
    return max(0, min(expires - wall, min(3600, expires-start_wall) - (elapsed-start_elapsed)))


def watch_child(proc, expires, start_wall, start_elapsed, stop_requested=lambda:False):
    """Prototype monitors an owned direct child only; no restart or tree claim.
    Caller must consume the durable lease BEFORE spawn and supply initial clocks.
    Not a replacement for provider-side stop/cleanup or service containment.
    """
    import subprocess
    previous_wall, previous_elapsed = start_wall, start_elapsed
    try:
        while True:
            if stop_requested():
                return 'STOP_REQUESTED'
            wall = time.time()
            elapsed = time.clock_gettime(time.CLOCK_BOOTTIME)
            if wall < previous_wall or elapsed < previous_elapsed:
                return 'CLOCK_ROLLBACK'
            previous_wall, previous_elapsed = wall, elapsed
            left = remaining(expires,start_wall,start_elapsed,wall,elapsed)
            if left <= 0:
                return 'DEADLINE'
            try:
                proc.wait(timeout=min(left,0.05))
                return 'CHILD_EXIT'
            except subprocess.TimeoutExpired:
                continue
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
