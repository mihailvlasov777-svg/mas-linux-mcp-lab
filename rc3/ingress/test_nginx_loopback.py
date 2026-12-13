"""Local-only Nginx smoke against fixed HTTP stub; no system config changes."""
import http.client
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import os, socket, subprocess, tempfile, threading, time, unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

class Stub(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        n=int(self.headers.get('Content-Length',0)); data=self.rfile.read(n)
        with self.server.lock:self.server.calls+=1
        if data==b'hold':self.server.release.wait(5)
        try:
            self.send_response(200);self.send_header('Content-Length','2');self.end_headers();self.wfile.write(b'ok')
        except (BrokenPipeError, ConnectionResetError):
            # The slow-body negative scenario deliberately closes the peer.
            pass

class NginxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid()==0:raise RuntimeError('ROOT_FORBIDDEN')
        cls.backend=ThreadingHTTPServer(('127.0.0.1',0),Stub);cls.backend.lock=threading.Lock();cls.backend.calls=0;cls.backend.release=threading.Event()
        cls.addClassCleanup(cls.backend.server_close)
        thread=threading.Thread(target=cls.backend.serve_forever,daemon=True);thread.start();cls.addClassCleanup(cls.backend.shutdown)
        with socket.socket() as s:s.bind(('127.0.0.1',0));cls.port=s.getsockname()[1]
        td=tempfile.TemporaryDirectory();cls.addClassCleanup(td.cleanup);prefix=Path(td.name)
        conf=(Path(__file__).with_name('nginx-loopback.conf.template').read_text().replace('@FRONT@',str(cls.port)).replace('@BACK@',str(cls.backend.server_port)))
        (prefix/'nginx.conf').write_text(conf)
        cmd=['/usr/sbin/nginx','-p',str(prefix)+'/', '-c',str(prefix/'nginx.conf')]
        check=subprocess.run(cmd+['-t'],capture_output=True,timeout=5); assert check.returncode==0,check.stderr.decode('utf-8','replace')
        p=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def cleanup():
            if p.poll() is None:p.terminate()
            try:p.wait(5)
            except subprocess.TimeoutExpired:p.kill();p.wait()
        cls.addClassCleanup(cleanup)
        end=time.monotonic()+3
        while time.monotonic()<end:
            try:
                with socket.create_connection(('127.0.0.1',cls.port),timeout=.2):return
            except OSError:time.sleep(.03)
        raise RuntimeError('NGINX_NOT_READY')
    def request(self,body=b'{}',path='/mcp',method='POST',headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=8)
        try:
            c.request(method,path,body=body,headers=headers or {});r=c.getresponse();r.read();return r.status
        finally:c.close()
    def test_forward_fixed(self):self.assertEqual(self.request(),200)
    def test_body_limit(self):self.assertEqual(self.request(b'x'*8193),413)
    def test_header_limit(self):self.assertEqual(self.request(headers={'X-Test':'x'*5000}),400)
    def test_host_refused(self):self.assertEqual(self.request(headers={'Host':'bad.invalid'}),421)
    def test_route_method_query(self):
        self.assertEqual(self.request(path='/other'),404);self.assertEqual(self.request(method='GET'),405);self.assertEqual(self.request(path='/mcp?x=1'),404)
    def test_origin_refused(self):self.assertEqual(self.request(headers={'Origin':'https://example.invalid'}),403)
    def test_slow_header_closed(self):
        with socket.create_connection(('127.0.0.1',self.port),timeout=5) as s:
            s.sendall(b'POST /mcp HTTP/1.1\r\nHost: ')
            start=time.monotonic();raw=s.recv(4096)
            self.assertTrue(not raw or b'408' in raw);self.assertLess(time.monotonic()-start,4)
    def test_slow_body_closed(self):
        with socket.create_connection(('127.0.0.1',self.port),timeout=5) as s:
            s.sendall(f'POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Length: 8\r\n\r\nx'.encode())
            raw=s.recv(4096);self.assertTrue(not raw or b'408' in raw)
    def test_concurrent_rejected(self):
        self.backend.release.clear()
        with self.backend.lock:before=self.backend.calls
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(self.request,b'hold') for _ in range(4)]
            try:
                until=time.monotonic()+3
                while time.monotonic()<until:
                    with self.backend.lock:
                        if self.backend.calls>=before+4:break
                    time.sleep(.02)
                with self.backend.lock:self.assertEqual(self.backend.calls,before+4)
                self.assertEqual(self.request(),429)
            finally:self.backend.release.set()
            self.assertEqual([f.result() for f in futures],[200]*4)

if __name__=='__main__':unittest.main(verbosity=2)
