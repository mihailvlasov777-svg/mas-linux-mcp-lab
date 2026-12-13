"""One-shot local Linux MCP launcher. No external bind or deployment mode."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
from lab_core import Policy
from once_guard import claim_once, watch_child, remaining


def launch(env, state_dir):
    if sys.platform != 'linux' or os.geteuid() == 0:
        raise RuntimeError('UNPRIVILEGED_LINUX_REQUIRED')
    if env.get('MAS_LAB_MODE', 'local') != 'local':
        raise RuntimeError('PUBLIC_DEPLOYMENT_NO_GO')
    wall, elapsed = time.time(), time.clock_gettime(time.CLOCK_BOOTTIME)
    policy = Policy.from_env(env, now=int(wall))
    child_env = {'MAS_LAB_MODE':'local','MAS_LAB_HOST':policy.host,
                 'MAS_LAB_BUILD':policy.build,'MAS_LAB_EXPIRES_UNIX':str(policy.expires),
                 'LANG':'C.UTF-8','PATH':'/usr/bin:/bin'}
    # Signal handlers set a flag; never interrupt between Popen and ownership tracking.
    stopping = False
    def stop(signum, frame):
        nonlocal stopping
        stopping = True
    old = {s:signal.signal(s,stop) for s in (signal.SIGTERM,signal.SIGINT)}
    proc = None
    try:
        claim_once(state_dir,policy.build)
        if stopping or remaining(policy.expires,wall,elapsed,time.time(),time.clock_gettime(time.CLOCK_BOOTTIME)) <= 0:
            return 'NOT_STARTED'
        proc = subprocess.Popen([sys.executable,'-I','-B',str(Path(__file__).resolve().with_name('serve_local.py'))],env=child_env,stdin=subprocess.DEVNULL,close_fds=True)
        reason = watch_child(proc,policy.expires,wall,elapsed,stop_requested=lambda:stopping)
        if reason == 'CHILD_EXIT' and proc.returncode != 0:
            raise RuntimeError('CHILD_FAILED')
        return reason
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill();proc.wait(timeout=5)
        for s,handler in old.items():signal.signal(s,handler)


if __name__ == '__main__':
    try:
        if len(sys.argv)!=2: raise ValueError('STATE_DIR_REQUIRED')
        print(launch(os.environ,sys.argv[1]),flush=True)
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as e:
        print('LAUNCH_REFUSED',type(e).__name__,flush=True);sys.exit(2)
