"""Fixed loopback worker. Public mode remains hard-disabled."""
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from lab_core import Policy


def main():
    if os.geteuid()==0 or os.environ.get('MAS_LAB_MODE')!='local':
        raise RuntimeError('LOCAL_UNPRIVILEGED_ONLY')
    if os.environ.get('MAS_LAB_LEASE_END_NS'):
        from managed_stack import require_context
        require_context()
    policy=Policy.from_env(os.environ)
    from server import create_app
    import uvicorn
    config=uvicorn.Config(create_app(),host='127.0.0.1',port=int(policy.host.split(':')[1]),workers=1,
        http='h11',ws='none',proxy_headers=False,access_log=False,log_level='critical',
        backlog=16,limit_concurrency=8,h11_max_incomplete_event_size=8192,timeout_keep_alive=2,
        timeout_graceful_shutdown=1,lifespan='on')
    server=uvicorn.Server(config);server.run()
    if not server.started:raise RuntimeError('SERVER_NOT_STARTED')

if __name__=='__main__':main()
