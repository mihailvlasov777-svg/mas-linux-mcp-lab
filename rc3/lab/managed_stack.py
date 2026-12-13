"""Private CI-only stack. systemd owns both listeners and their cgroup.
Not a deployable service. Never opens a non-loopback listener.
"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from lab_core import Policy

UNIT = 'mas-rc3-stack.service'
RUNTIME = Path('/run/mas-rc3-runtime')
FRONT = 18081
BACK = 18082
MARGIN = 4.0


def require_context():
    if os.geteuid() == 0 or sys.platform != 'linux':
        raise RuntimeError('LOCAL_UNPRIVILEGED_ONLY')
    if Path('/proc/1/comm').read_text().strip() != 'systemd':
        raise RuntimeError('SYSTEMD_REQUIRED')
    if '0::/system.slice/' + UNIT not in Path('/proc/self/cgroup').read_text().splitlines():
        raise RuntimeError('UNIT_REQUIRED')
    if {name for _, name in socket.if_nameindex()} != {'lo'}:
        raise RuntimeError('PRIVATE_NETWORK_REQUIRED')


def child_env(env):
    if env.get('MAS_LAB_MODE') != 'local' or not env.get('MAS_LAB_LEASE_END_NS'):
        raise ValueError('MANAGED_LOCAL_LEASE_REQUIRED')
    selected = {k: env[k] for k in ('MAS_LAB_MODE','MAS_LAB_BUILD','MAS_LAB_EXPIRES_UNIX','MAS_LAB_LEASE_END_NS')}
    selected.update(MAS_LAB_HOST=f'127.0.0.1:{BACK}', PATH='/usr/bin:/bin', LANG='C.UTF-8')
    Policy.from_env(selected)
    return selected


def main():
    require_context()
    env = child_env(os.environ)
    lease = Policy.from_env(env)
    if lease.remaining() <= MARGIN:
        raise RuntimeError('LEASE_TOO_SHORT')
    if Path.cwd() != RUNTIME or not RUNTIME.is_dir():
        raise RuntimeError('RUNTIME_DIRECTORY_REQUIRED')
    root = Path(__file__).resolve().parent
    template = (root.parent/'ingress/nginx-loopback.conf.template').read_text('ascii')
    cfg = RUNTIME/'nginx.conf'
    # RuntimeDirectory is private to the disposable unit; no installation into /etc.
    with cfg.open('x',encoding='ascii') as f:
        f.write(template.replace('@FRONT@',str(FRONT)).replace('@BACK@',str(BACK)))
    children = []
    try:
        children.append(subprocess.Popen([sys.executable,'-I','-B',str(root/'serve_local.py')], env=env, stdin=subprocess.DEVNULL, close_fds=True))
        children.append(subprocess.Popen(['/usr/sbin/nginx','-p',str(RUNTIME)+'/', '-c',str(cfg)], env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}, stdin=subprocess.DEVNULL, close_fds=True))
        # Do not implement an independent restart mechanism. A main-process exit
        # transfers cleanup to systemd KillMode=control-group, including on SIGKILL.
        while lease.remaining() > MARGIN:
            if any(p.poll() is not None for p in children):
                raise RuntimeError('STACK_CHILD_EXIT')
            time.sleep(.05)
    finally:
        # Best effort on orderly exit; systemd is the actual tree-cleanup owner.
        for p in children:
            if p.poll() is None: p.terminate()
    print('MANAGED_LEASE_CLOSED',flush=True)


if __name__ == '__main__':
    try: main()
    except (OSError,ValueError,RuntimeError) as exc:
        print('MANAGED_STACK_REFUSED',type(exc).__name__,flush=True)
        sys.exit(2)
