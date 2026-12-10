"""No device writes: run with the production sd_station module on PYTHONPATH."""
import hashlib, io, unittest, json, subprocess, tempfile, threading, urllib.request, urllib.error, time, uuid, zipfile
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch
import r14_station as app

class StationTest(unittest.TestCase):
    def test_which_media_are_eligible(self):
        base=dict(DeviceIdentifier='disk4',WholeDisk=True,Internal=False,RemovableMedia=True,WritableMedia=True,
                  VirtualOrPhysical='Physical',BusProtocol='USB',DeviceBlockSize=512,TotalSize=16000000000)
        for size in (16000000000,32000000000,64000000000,128000000000):
            self.assertTrue(app.suitable(dict(base,TotalSize=size),{'disk5'}))
        for changed in (dict(TotalSize=8000000000),dict(Internal=True),dict(RemovableMedia=False),
                        dict(WholeDisk=False),dict(WritableMedia=False),dict(VirtualOrPhysical='Virtual')):
            self.assertFalse(app.suitable(dict(base,**changed),{'disk5'}))
        self.assertFalse(app.suitable(base,{'disk4'}))

    def test_blank_and_used_after_tail_and_digest(self):
        data=b'm'*8192;digest=hashlib.sha256(data).hexdigest()
        for tail in (bytes(8192), b'x'*8192):
            dev=io.BytesIO(b'?'*len(data)+tail);phases=[];checks=[]
            got=app.program_and_clean(app.raw.copy_verify,io.BytesIO(data),dev,len(data),digest,
                      lambda s,*_:phases.append(s),lambda _:None,len(data)+len(tail),lambda:checks.append(1))
            self.assertEqual(got,digest);self.assertEqual(checks,[1,1])
            self.assertEqual(dev.getvalue(),data+bytes(len(tail)))
            self.assertLess(phases.index('核对卡末尾的分区信息'),phases.index('正在读回'))

    def test_used_card_skips_free_space_and_full_readback_detects_corruption(self):
        n=8192;cap=n+3*1024*1024;data=b'm'*n;digest=hashlib.sha256(data).hexdigest()
        dev=io.BytesIO(b'x'*cap);phases=[]
        got=app.program_and_clean(app.raw.copy_verify,io.BytesIO(data),dev,n,digest,
            lambda phase,*_:phases.append(phase),lambda _:None,cap,lambda:None,mode='quick-format')
        self.assertEqual(got,digest)
        self.assertEqual(dev.getvalue(),data+b'x'*(2*1024*1024)+bytes(1024*1024))
        self.assertIn('正在读回',phases)
        self.assertEqual(app.clean_start(n,n,'quick-format'),n)
        with self.assertRaises(ValueError):app.clean_start(n,cap,'unknown')
        def corrupt(phase,done,total):
            if phase=='正在读回' and not done:
                at=dev.tell();dev.seek(5);dev.write(b'?');dev.seek(at)
        with self.assertRaisesRegex(ValueError,'读回校验失败'):
            app.program_and_clean(app.raw.copy_verify,io.BytesIO(data),dev,n,digest,
                 corrupt,lambda _:None,cap,lambda:None,mode='quick-format')

    def test_old_64gb_card_does_not_scan_its_unallocated_space(self):
        # A device with a small image and a large empty address range. Any I/O
        # outside the image or last MiB is a production-time regression.
        n=8192;cap=64_000_000_000;last=cap-1024*1024;data=b'm'*n
        class Device:
            def __init__(self):
                self.pos=0;self.image=bytearray(b'x'*n);self.end=bytearray(b'y'*(cap-last))
            def seek(self,pos):self.pos=pos
            def tell(self):return self.pos
            def region(self,length):
                at=self.pos;self.pos+=length
                if 0<=at and self.pos<=n:return self.image,at
                if last<=at and self.pos<=cap:return self.end,at-last
                raise AssertionError(f'unexpected access at {at} size {length}')
            def read(self,size):
                buf,at=self.region(size);return bytes(buf[at:at+size])
            def write(self,block):
                size=len(block);buf,at=self.region(size);buf[at:at+size]=block;return size
        dev=Device()
        expected=hashlib.sha256(data).hexdigest()
        result=app.program_and_clean(app.raw.copy_verify,io.BytesIO(data),dev,n,expected,
                                     lambda *_:None,lambda _:None,cap,lambda:None)
        self.assertEqual((result,dev.image,dev.end),(expected,data,bytes(cap-last)))

    def test_swap_stops_tail_and_rejects_digest(self):
        data=b'0'*4096;dev=io.BytesIO(data+b'z'*4096)
        def swap():raise ValueError('换卡')
        with self.assertRaisesRegex(ValueError,'换卡'):
            app.program_and_clean(app.raw.copy_verify,io.BytesIO(data),dev,len(data),hashlib.sha256(data).hexdigest(),
                lambda *_:None,lambda _:None,8192,swap)
        self.assertEqual(dev.getvalue()[4096:],b'z'*4096)
        with self.assertRaises(ValueError):
            app.selected_card([dict(disk='disk4',slot=3)],'disk4',2)

    def test_worker_uses_same_mode_in_isolation(self):
        src=app.child_program('MARK=True', "assert raw.MARK\nraise SystemExit(23)")
        with self.assertRaises(SystemExit) as e:
            import sys
            with patch.dict(sys.modules):
                exec(src,{})
        self.assertEqual(e.exception.code,23)

    def test_full_child_process_card_on_regular_files(self):
        from contextlib import redirect_stdout
        payload=b'M'*8192;digest=hashlib.sha256(payload).hexdigest();cap=16384
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as ctx:
            root=Path(tmp);img=root/app.NAME;img.write_bytes(payload)
            output=root/'device';output.write_bytes(b'X'*cap);pg=root/'progress'
            def fixture_worker(disk,slot,size,uid,gid,image,expected,progress):
                with output.open('r+b',buffering=0) as dev:
                    app.raw.process_card(dev,disk,slot,size,image,expected,progress,'',(),'',())
            ctx.enter_context(patch.object(app,'DIGEST',digest))
            ctx.enter_context(patch.object(app,'media_cards',return_value=[dict(disk='disk99',size=cap,slot=22)]))
            ctx.enter_context(patch.object(app.raw,'worker',side_effect=fixture_worker))
            ctx.enter_context(patch.object(app.raw,'identify'))
            ctx.enter_context(patch.object(app.raw,'copy_verify',app.raw.copy_verify))
            ctx.enter_context(patch.object(app.sys,'argv',['worker','--r14-write','disk99','22',str(cap),'501','20',str(img),digest,str(pg)]))
            log=io.StringIO()
            with redirect_stdout(log):app.standalone_worker()
            self.assertEqual(json.loads(log.getvalue())['sha256'],digest)
            self.assertEqual(output.read_bytes(),payload+bytes(cap-len(payload)))

    def test_http_retry_overwrites_old_card_once_per_click(self):
        from http.server import ThreadingHTTPServer
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root=Path(tmp);out=root/'receipts';out.mkdir()
            with (root/app.NAME).open('wb') as img:img.truncate(app.IMAGE_BYTES)
            archive=root/'fixture.pyz'
            with zipfile.ZipFile(archive,'w') as z:
                for n in ('sd_station.py','r14_station.html','__main__.py'):z.writestr(n,'')
            card=dict(disk='disk99',slot=123,size=16000000000,name='test')
            (out/'testboot-123.json').write_text(json.dumps(dict(sha256=app.DIGEST,bytes=app.IMAGE_BYTES,disk='disk99',time='previous')))
            listener=ThreadingHTTPServer(('127.0.0.1',0),app.BaseHTTPRequestHandler)
            port=listener.server_port;base='http://127.0.0.1:'+str(port);started=threading.Event()
            def factory(addr,handler):
                listener.RequestHandlerClass=handler;started.set();return listener
            writes=[]
            def run(cmd,**kwargs):
                if cmd[0]=='/usr/bin/sudo':
                    writes.append(cmd)
                    self.assertIn('--r14-write',cmd)
                    return subprocess.CompletedProcess(cmd,0,json.dumps(dict(bytes=app.IMAGE_BYTES,sha256=app.DIGEST,disk='disk99',slot=int(cmd[cmd.index('--r14-write')+2]))))
                self.assertEqual(cmd[:2],['/usr/sbin/diskutil','eject'])
                return subprocess.CompletedProcess(cmd,0)
            for k,v in dict(ROOT=root,OUT=out,PORT=port,ORIGIN=base,job={},ThreadingHTTPServer=factory,media_cards=lambda img:[card]).items():
                stack.enter_context(patch.object(app,k,v))
            stack.enter_context(patch.object(app.sys,'argv',[str(archive)]))
            stack.enter_context(patch.object(app.subprocess,'check_output',side_effect=lambda cmd,**_: 'testboot' if 'kern.bootsessionuuid' in cmd else ''))
            stack.enter_context(patch.object(app.subprocess,'run',side_effect=run))
            server=threading.Thread(target=app.main,daemon=True);server.start();self.assertTrue(started.wait(2))
            def post(d,slot,token,mode="quick-format"):
                payload=json.dumps(dict(disk=d,slot=slot,attempt=token,mode=mode)).encode()
                req=urllib.request.Request(base+'/write',data=payload,headers={'Origin':base,'X-Station':app.nonce,'Content-Type':'application/json'})
                try:
                    with urllib.request.urlopen(req,timeout=2) as r:return r.status
                except urllib.error.HTTPError as e:return e.code
            try:
                token=str(uuid.uuid4())
                self.assertEqual(post('disk99',123,token,'reuse'),409)
                self.assertEqual(post('disk99',123,token,'invalid-mode'),409)
                self.assertEqual(post('disk99',999,token),409)
                self.assertEqual(post('disk99',123,token),202)
                for _ in range(100):
                    if not app.job['busy']:break
                    time.sleep(.01)
                self.assertIn('已弹出',app.job['phase'])
                self.assertEqual(post('disk99',123,token),409)
                self.assertEqual(post('disk99',123,str(uuid.uuid4())),202)
                for _ in range(100):
                    if not app.job['busy']:break
                    time.sleep(.01)
                self.assertEqual(len(list(out.glob('*.json'))),3)
                self.assertEqual(len(writes),2)
                card['slot']=124
                self.assertEqual(post('disk99',124,str(uuid.uuid4()),'quick-format'),202)
                for _ in range(100):
                    if not app.job['busy']:break
                    time.sleep(.01)
                rec=json.loads((out/app.job['receipt']).read_text())
                self.assertEqual((writes[-1][-1],rec['write_mode'],rec['tail_zero_verified_bytes']),
                                 ('quick-format','quick-format',1024*1024))
            finally:listener.shutdown();server.join(2)

if __name__=='__main__':unittest.main()
