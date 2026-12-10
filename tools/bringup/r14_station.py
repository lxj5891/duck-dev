"""Local operator interface for the standalone R14 image; uses the verified Mac raw writer."""
import datetime, errno, re, fcntl, hashlib, hmac, json, os, secrets, subprocess, sys, threading, time, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sd_station as raw

DIGEST = '762a39bf7ad7b672ef99976cd5d6a8be60b38c769de74be16dcf3ebeda134d5c'
NAME = '躺平鸭-R14-HD1910-1GB.img'
ROOT = Path(sys.argv[0]).resolve().parent
OUT = ROOT/'批量刷卡回执'
PORT = 8796
ORIGIN = 'http://127.0.0.1:'+str(PORT)
lock = threading.Lock()
job = {}
nonce = secrets.token_urlsafe(32)
instance = secrets.token_hex(8)

def selected_card(cards, disk, slot):
    if not isinstance(disk,str) or type(slot) is not int:
        raise ValueError('请选择要写入的 SD 卡。')
    matches=[c for c in cards if (c['disk'],c['slot'])==(disk,slot)]
    if len(matches)!=1:
        raise ValueError('所选卡已拔出或更换，请刷新列表并重新选择。')
    return matches[0]

IMAGE_BYTES = 9504292864

def protected_disks(image):
    names=set()
    for path in ('/',str(Path(image).resolve().parent)):
        dev=subprocess.check_output(['/bin/df','-P',path],text=True,timeout=8).splitlines()[-1].split()[0]
        info=raw.plist(['/usr/sbin/diskutil','info','-plist',dev])
        names.add(info['ParentWholeDisk'])
        if info.get('FilesystemType')=='apfs':
            stores=info.get('APFSPhysicalStores')
            if not stores:raise ValueError('无法确认镜像或系统所在的物理盘')
            for st in stores:
                m=re.fullmatch(r'(disk[0-9]+)s[0-9]+',st['APFSPhysicalStore'])
                if not m:raise ValueError('无法识别工作盘')
                names.add(m.group(1))
    return names

def suitable(d,blocked):
    name=d.get('DeviceIdentifier','')
    return (name not in blocked and re.fullmatch(r'disk[1-9][0-9]*',name) is not None
            and d.get('WholeDisk') is True and d.get('RemovableMedia') is True
            and d.get('Internal') is False and d.get('VirtualOrPhysical')=='Physical'
            and d.get('WritableMedia') is True and d.get('BusProtocol') in ('USB','Secure Digital','SD')
            and d.get('DeviceBlockSize') in (512,4096) and d.get('TotalSize',0)>=IMAGE_BYTES)

def media_cards(image):
    blocked=protected_disks(image)
    result=[]
    for m in raw.plist(['/usr/sbin/ioreg','-a','-r','-c','IOMedia','-d','1']):
        disk=m.get('BSD Name','')
        if not (m.get('Whole') and m.get('Removable') and m.get('IORegistryEntryID') and
                re.fullmatch(r'disk[1-9][0-9]*',disk) and disk not in blocked):continue
        try:d=raw.plist(['/usr/sbin/diskutil','info','-plist',disk])
        except (OSError,subprocess.SubprocessError):continue
        if suitable(d,blocked) and d['DeviceIdentifier']==disk and d['TotalSize']==m['Size']:
            result.append(dict(disk=disk,slot=m['IORegistryEntryID'],size=d['TotalSize'],name=d['MediaName']))
    return result

def clean_start(n,capacity,mode):
    if mode=='quick-format':return max(n,capacity-1024*1024)
    raise ValueError('未知写卡方式，请重新选择。')

def program_and_clean(copy,source,device,n,expected,progress,flush,capacity,identity,mode='quick-format',**kwargs):
    start=clean_start(n,capacity,mode)
    def clear_unused():
        identity()
        report=lambda phase,done,total:progress('核对卡末尾的分区信息',done,total)
        raw.clear_card_tail(device,start,capacity,report,flush)
        identity()
    kwargs['before_readback']=clear_unused
    return copy(source,device,n,expected,progress,flush,**kwargs)

def standalone_worker():
    _,_,disk,slot,cap,uid,gid,image,digest,progress,*rest=sys.argv
    if len(rest)>1:raise ValueError('写盘参数错误')
    mode=rest[0] if rest else 'quick-format'
    slot,cap=int(slot),int(cap)
    clean_start(IMAGE_BYTES,cap,mode)
    if digest!=DIGEST or Path(image).name!=NAME:raise ValueError('镜像版本不符')
    def identify(target,ins,size):
        c=selected_card(media_cards(image),target,ins)
        if c['size']!=size:raise ValueError('卡容量已改变，未放行')
    # These hooks live only in this isolated child. The original worker still owns the
    # raw device, identity rechecks, privilege drop and uncached final readback.
    raw.identify=identify
    copy=raw.copy_verify
    raw.copy_verify=lambda *a,**kw:program_and_clean(copy,*a,capacity=cap,identity=lambda:identify(disk,slot,cap),mode=mode,**kw)
    raw.worker(disk,slot,cap,int(uid),int(gid),image,digest,progress)

def child_program(raw_source,station_source):
    return ("import types,sys\nraw=types.ModuleType('sd_station')\nsys.modules['sd_station']=raw\n"
            +"exec(compile("+repr(raw_source)+",'<sd_station>','exec'),raw.__dict__)\n"+station_source)

def main():
    global job
    if os.geteuid()==0:raise SystemExit('请用 Mac 普通账户启动。')
    archive=Path(sys.argv[0]).resolve()
    with zipfile.ZipFile(archive) as z:
        worker=child_program(z.read('sd_station.py').decode(),z.read('__main__.py').decode())
        page=z.read('r14_station.html').replace(b'__TOKEN__',nonce.encode()).replace(b'__INSTANCE__',instance.encode())
    image=ROOT/NAME
    if not image.is_file() or image.stat().st_size!=9504292864:raise SystemExit('缺少随包 R14 完整镜像')
    OUT.mkdir(exist_ok=True)
    exclusive=(OUT/'.station.lock').open('a')
    fcntl.flock(exclusive,fcntl.LOCK_EX|fcntl.LOCK_NB)
    boot=subprocess.check_output(['/usr/sbin/sysctl','-n','kern.bootsessionuuid'],text=True).strip()
    def receipt_for(slot):return OUT/f'{boot}-{slot}.json'
    # The signed-off readback is recorded before eject; do not infer eject from a receipt.
    def previous_receipt():
        for p in sorted(OUT.glob('*.json'),key=lambda x:x.stat().st_mtime,reverse=True):
            try:
                r=json.loads(p.read_bytes())
                if r['sha256']==DIGEST and r['bytes']==9504292864:
                    return dict(name=p.name,disk=r['disk'],time=r['time'])
            except (ValueError,KeyError,TypeError,OSError):pass
    last=previous_receipt()
    try:
        ejected=json.loads((OUT/'.last-eject').read_bytes())
        if last and ejected.get('receipt')==last['name']:
            job.update(busy=False,phase='上一张完整读回一致，已弹出。请换下一张卡。',percent=100)
    except (ValueError,OSError,TypeError,AttributeError):pass
    def state():
        with lock:j=dict(job)
        if j.get('busy') and Path(j['progress']).is_file():
            try:j.update(json.loads(Path(j['progress']).read_bytes()))
            except (OSError,ValueError):pass
        candidates=[] if j.get('busy') else [dict(c,verified=receipt_for(c['slot']).is_file()) for c in media_cards(image)]
        return dict(ui='card-quick-format-v4',instance=instance,image=NAME,sha256=DIGEST,bytes=image.stat().st_size,cards=candidates,last_receipt=last,job={k:v for k,v in j.items() if k!='progress'})
    submitted=set()
    def start(disk,slot,attempt_id,mode):
        with lock:
            if not isinstance(attempt_id,str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',attempt_id):raise ValueError('页面已更新，请刷新后重新选择卡。')
            if attempt_id in submitted:raise ValueError('这一点击已提交；请查看工位状态。')
            if job.get('busy'):raise ValueError('正在写卡，请等待完成。')
            card=selected_card(media_cards(image),disk,slot)
            tail_bytes=card['size']-clean_start(IMAGE_BYTES,card['size'],mode)
            tag=f'{boot}-{slot}';attempt=secrets.token_hex(6);receipt=receipt_for(slot) if not receipt_for(slot).exists() else OUT/(tag+'-'+attempt+'.json');progress=OUT/(tag+'-'+attempt+'.progress')
            running=subprocess.check_output(['ps','-Ao','command='],text=True)
            if any(any(x+' '+disk+' ' in l for x in ('--raw','--produce','--card-id','--r14-write')) for l in running.splitlines()):raise ValueError('另一工位正在占用该卡。')
            submitted.add(attempt_id)
            job.clear();job.update(busy=True,phase='等待本机写盘授权',percent=0,slot=slot,disk=disk,card=dict(card),progress=str(progress),mode=mode)
        def work():
            nonlocal last
            try:
                selected_card(media_cards(image),disk,slot)
                args=['/usr/bin/sudo','-p','躺平鸭写卡 — Mac 登录密码：','--','/usr/bin/python3','-I','-c',worker,'--r14-write',disk,str(slot),str(card['size']),str(os.getuid()),str(os.getgid()),str(image),DIGEST,str(progress),mode]
                print(f"目标 {disk}，容量 {card['size']/1e9:.1f} GB。若提示，请输入本机 Mac 密码。",flush=True)
                p=subprocess.run(args,stdout=subprocess.PIPE,stderr=None,text=True,timeout=max(4*3600,1800+(3*card['size']+2*IMAGE_BYTES)//(3*1024*1024)))
                if p.returncode:
                    try:detail=json.loads(p.stdout).get('error')
                    except (TypeError,ValueError):detail=None
                    raise RuntimeError(detail or '未完成写卡，请检查启动终端；本卡不能上机。')
                r=json.loads(p.stdout)
                if (r['disk'],r['slot'],r['bytes'],r['sha256'])!=(disk,slot,9504292864,DIGEST):raise ValueError('读回结果不匹配。')
                selected_card(media_cards(image),disk,slot)
                r.update(image=NAME,boot=boot,capacity=card['size'],time=datetime.datetime.now().astimezone().isoformat(),method='full uncached SHA-256 readback',write_mode=mode,tail_zero_verified_bytes=tail_bytes)
                raw.atomic(receipt,r)
                with lock:last=dict(name=receipt.name,disk=disk,time=r['time'])
                subprocess.run(['/usr/sbin/diskutil','eject','/dev/'+disk],check=True,timeout=30)
                try:raw.atomic(OUT/'.last-eject',dict(receipt=receipt.name))
                except OSError:pass
                with lock:job.update(busy=False,percent=100,phase='完整读回一致，已弹出。请换下一张卡。',receipt=receipt.name)
                print('读回一致，已弹出：'+receipt.name,flush=True)
            except Exception as e:
                with lock:job.update(busy=False,phase='未放行：'+str(e),percent=0)
                print('未放行：'+str(e),flush=True)
        threading.Thread(target=work,daemon=False).start()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send(self,status,data,mime='application/json'):
            if mime=='application/json':data=json.dumps(data,ensure_ascii=False).encode()
            self.send_response(status);self.send_header('Content-Type',mime+'; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('X-Frame-Options','DENY');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        def allowed(self):return self.headers.get('Host')=='127.0.0.1:'+str(PORT)
        def do_GET(self):
            if not self.allowed():return self.send(403,{})
            if self.path in ('/','/?view=cards','/?view=overwrite'):return self.send(200,page,'text/html')
            if self.path=='/status':return self.send(200,state())
            return self.send(404,{})
        def do_POST(self):
            if not self.allowed() or self.path!='/write' or self.headers.get('Origin')!=ORIGIN or self.headers.get_content_type()!='application/json':return self.send(403,{})
            if not hmac.compare_digest(self.headers.get('X-Station',''),nonce):return self.send(403,{'error':'工位已重新启动，请刷新页面后选卡。'})
            try:
                n=int(self.headers.get('Content-Length',0));assert 0<n<1024
                body=json.loads(self.rfile.read(n));start(body['disk'],body['slot'],body.get('attempt'),body.get('mode','quick-format'))
            except (ValueError,KeyError,AssertionError,TypeError) as e:return self.send(409,{'error':str(e)})
            return self.send(202,{'ok':True})
    print('躺平鸭 · 批量写卡  '+ORIGIN,flush=True)
    try:
        with ThreadingHTTPServer(('127.0.0.1',PORT),Handler) as server:server.serve_forever()
    finally:exclusive.close()
if __name__=='__main__':
    if sys.argv[1:2]==['--r14-write']:
        try:standalone_worker()
        except Exception as exc:
            detail=('读写时连接中断或介质故障（EIO）。请更换接口、读卡器或卡后重新刷入。'
                    if isinstance(exc,OSError) and exc.errno==errno.EIO else
                    str(exc) if isinstance(exc,ValueError) else '写盘失败，详情见启动终端。')
            print(json.dumps({'error':detail}),flush=True)
            raise
    else:main()
