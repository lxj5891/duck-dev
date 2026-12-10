"""Build the 1 GB profile from the exact official R14 IMG. Never edits a disk device."""
from pathlib import Path
import argparse, ast, hashlib, json, os, re, shutil, struct, subprocess as sp, sys, tempfile, tomllib
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
STOCK='bc26bf7eba026177cf9cf7f5c1b0a2174e7cacfff9ebdaef7a259a239425d63b'
MODEL_HASH={'walk':'44f77173a3ed14b8c53a384f9d69ae924f8fa6519338270c2b9f7b99b347b62c','stand':'dd90c0de95b1d865ea267869d78f44caa2be4f987eeacfdb1bce3a4c82d757b7','sitstand':'9131319b735d18a626804dc6cbc9f83cd33e963513a8edb3db7fb5ac893af698'}
ROBOTD='05db51807433fbb54f167066bc7751ccd83b2580e90db4902d5ac55e6144ebf4'
BOOT0='5ec7f17be1f2f653496529f0b2cd19a18977d4d122d458969a7cd855ab6d35fb'
H='/home/orangepi/'
R=H+'robot/'
U=H+'.config/systemd/user/'
def sha(data): return hashlib.sha256(data).hexdigest()
def file_sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def one(s,a,b):
    if s.count(a)!=1:raise ValueError('unexpected R14 source: '+a[:80])
    return s.replace(a,b)
def lan_service_helper():
    src=(ROOT/'tools/bringup/agent.py').read_text()
    names={'procs','robotd_pids','user_unit','image_config_command','configured_duck_model','robotd_params_path','op_robotd_start','op_enable_duck_services'}
    tree=ast.parse(src)
    defs={n.name:ast.get_source_segment(src,n) for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names}
    assert set(defs)==names
    var=next(n for n in tree.body if isinstance(n,ast.Assign) and getattr(n.targets[0],'id',None)=='DUCK_MODELS')
    return one((HERE/'lan_services_template.py').read_text(),'# GENERATED_WORKBENCH_OPERATIONS',ast.get_source_segment(src,var)+'\n'+'\n\n'.join(defs.values())).encode()
def e2(name):
    return shutil.which(name) or '/opt/homebrew/opt/e2fsprogs/sbin/'+name
def debug(fs,cmd,write=False):
    result=sp.run([e2('debugfs'),*(['-w'] if write else []),'-R',cmd,fs],capture_output=True,check=True)
    if result.stderr.splitlines()[1:]:raise ValueError((cmd,result.stderr.decode()[:300]))
    return result.stdout
def motion_contract(fs):
    get=lambda p:debug(fs,'cat '+p)
    assert b'r14' in get('/etc/duckbuddy-image-release')
    conf=tomllib.loads(get(R+'duck.toml').decode());prof=tomllib.loads((HERE/'hd1910-pd.toml').read_text())
    assert all(conf['bus'][k]==v for k,v in prof['bus'].items()) and conf['battery']==prof['battery']
    assert conf['bus']['joint_offsets']==[0]*15 and 'policy' not in conf
    for path,target in [('robotd','robotd-runtime/hd1910/robotd'),('walk.toml','walk-hd1910.toml'),('active.toml','duck.toml')]:
        assert ('"'+target+'"').encode() in debug(fs,'stat '+R+path),(path,target)
    assert sha(get(R+'robotd-runtime/hd1910/robotd'))==ROBOTD
    policy=tomllib.loads(get(R+'walk-hd1910.toml').decode())['policy']
    for slot,h in MODEL_HASH.items():assert sha(get(policy[slot]))==h,(slot,policy[slot])
    return {p:sha(get(p)) for p in [R+'duck.toml',R+'walk-hd1910.toml',R+'robotd-runtime/hd1910/robotd','/usr/local/bin/duck-model','/usr/local/bin/duck-services',U+'robotd-dev.service',*list(policy[k] for k in MODEL_HASH)]}
def adapt(stock,output,boot_source,peer):
    assert stock.is_file() and stock.resolve()!=output.resolve() and not output.exists() and output.name.endswith('.img')
    assert file_sha(stock)==STOCK,'unexpected R14 base'
    part=output.with_suffix('.partial')
    assert not part.exists()
    if sys.platform=='darwin':sp.run(['/bin/cp','-c',stock,part],check=True)
    else:sp.run(['cp','--reflink=auto','--sparse=always',stock,part],check=True)
    with part.open('r+b') as f,boot_source.open('rb') as boot:
        head=f.read(32<<20); lba,count=struct.unpack_from('<II',head,454)
        assert lba*512==len(head) and (lba+count)*512==part.stat().st_size
        boot.seek(8192); new=boot.read(258048); assert sha(new)==BOOT0
        c=bytearray(new); checksum,length=struct.unpack_from('<II',c,12);struct.pack_into('<I',c,12,0x5f0a6c39)
        assert new[4:12]==b'eGON.BT0' and length==len(c) and sum(v for v, in struct.iter_unpack('<I',c))&0xffffffff==checksum
        if head[8192:8192+len(new)]!=new:
            assert sha(head[8192:8192+245760])=='829ea8e3b65d71a02f2d0e094bc073de3a10869f948f62db49dbf023d07fabe3' and not any(head[8192+245760:8192+len(new)])
            f.seek(8192);f.write(new);f.flush();os.fsync(f.fileno())
        f.seek(0);assert f.read(len(head))==head[:8192]+new+head[8192+len(new):]
    fs=str(part)+'?offset='+str(lba*512)
    before=motion_contract(fs)
    def read(p):return debug(fs,'cat '+p).decode()
    def write(p,data,*,new=False,uid=1000,gid=None,mode='0100644'):
        if isinstance(data,str):data=data.encode()
        if p.endswith('.py'):compile(data,p,'exec')
        if not new:debug(fs,'rm '+p,True)
        with tempfile.NamedTemporaryFile(dir=part.parent) as f:
            f.write(data);f.flush();debug(fs,f'write "{f.name}" {p}',True)
        for k,v in [('uid',uid),('gid',uid if gid is None else gid),('mode',mode)]:debug(fs,f'set_inode_field {p} {k} {v}',True)
        assert debug(fs,'cat '+p)==data,p
    print('已核对原生 R14 运动参数、三模型及启动引导',flush=True)
    vad=H+'voiced/'; lib=H+'.local/lib/'
    s=read(vad+'hearing.py');i=s.index('def make_recognizer(');j=s.index('def make_vad(',i)
    s=s[:i]+'from standalone_asr import Recognizer\n\ndef make_recognizer(d):\n    return Recognizer()\n\n'+s[j:]
    i=s.index('def transcribe(');j=s.index('def noise_text(',i)
    s=s[:i]+'def transcribe(rec,samples):\n    return rec.decode(samples,ADDRESSED_S)\n\n'+s[j:]
    s=one(s,'queue.Queue(maxsize=8)','queue.Queue(maxsize=1)').replace('SenseVoice ready','本地唤醒就绪').replace('SenseVoice failed to load','唤醒模型未就绪')
    write(vad+'hearing.py',s);write(vad+'standalone_asr.py',(HERE/'standalone_asr.py').read_bytes(),new=True)
    debug(fs,'mkdir '+vad+'wake-zh',True)
    spec=json.loads((HERE/'wake-zh/SOURCE.json').read_text())
    for name,h in spec['files'].items():
        data=(HERE/'wake-zh'/name).read_bytes();assert sha(data)==h
        write(vad+'wake-zh/'+name,data,new=True)
    sys.path[:0]=[str(HERE),str(HERE.parent)]
    from standalone_asr import keyword_file
    write(vad+'wake-zh/keywords.txt',keyword_file(),new=True)
    assert json.loads(read(H+'persona/example.json'))['name']=='豆豆'
    s=one(read(H+'lifed/core.py'),'def intent_of(text: str) -> str | None:\n    t = text.lower()','def intent_of(text: str) -> str | None:\n    t = text.lower()\n    if t == "热点配网": return "hotspot_help"')
    write(H+'lifed/core.py',one(s,'            elif name == "addr":','            elif name == "hotspot_help":\n                out.append(Action("voice", {"clip": "hotspot_status", "pinyin": "", "mood": "开心"}))\n            elif name == "addr":'))
    s=one(read(H+'lifed/lifed.py'),'def address_wav(self)','def address_wav(self, hotspot=False)')
    s=one(s,'        if ip is None:\n            return os.path.join(self.voice_dir, "addr_none.wav")','        if hotspot and ip == "10.42.0.1":\n            return os.path.join(self.voice_dir, "hotspot-ready.wav"), "hotspot-ready"\n        if ip is None:\n            return os.path.join(self.voice_dir, "addr_none.wav")')
    write(H+'lifed/lifed.py',one(s,'if clip == "address":\n            wav, said = self.address_wav()','if clip in ("address","hotspot_status"):\n            wav, said = self.address_wav(hotspot=clip == "hotspot_status")'))
    write(H+'duckbrain/ai_settings.py',(HERE.parent/'ai_settings.py').read_bytes())
    for name in ('console.html','console.css','console.js','duckweb.py','lan-remote.html'):
        write(H+'duckweb/'+name,(HERE/'console'/name).read_bytes(),new=name=='lan-remote.html')
    write(H+'visiond/vision_console.py',(HERE/'console/vision_console.py').read_bytes())
    write(H+'visiond/lan_camera.py',(HERE/'lan_camera.py').read_bytes(),new=True)
    # Setup's handler lives outside the normal vision service.
    write(lib+'lan_camera.py',(HERE/'lan_camera.py').read_bytes(),new=True)
    setup=lib+'duck-wifi-setup.py';anchor='        if isinstance(message, dict) and message.get("method") == "life.event":'
    write(setup,one(read(setup),anchor,'        if isinstance(message, dict) and message.get("method") == "vision.rtc_frame":\n            from lan_camera import serve_setup_preview\n            serve_setup_preview(self, message)\n            return\n'+anchor))
    write(lib+'duck-hotspot-voice.py',(HERE/'hotspot/duck-hotspot-voice.py').read_bytes())
    write('/usr/local/lib/duck-hotspot-setup.py',(HERE/'hotspot/duck-hotspot-setup.py').read_bytes(),uid=0,mode='0100755')
    debug(fs,'mkdir '+U+'tofd-dev.service.d',True)
    write(U+'tofd-dev.service.d/no-sensor.conf','[Unit]\nConditionPathExists=/etc/duck-tof-installed\n[Service]\nStandardOutput=journal\nStandardError=journal\nLogRateLimitIntervalSec=60s\nLogRateLimitBurst=3\n',new=True)
    write(H+'duckweb/lan-services.py',lan_service_helper(),new=True)
    binary=peer.read_bytes();assert binary[:6]==b'\x7fELF\x02\x01' and int.from_bytes(binary[18:20],'little')==183
    write(H+'duckweb/duck-lan',binary,new=True,mode='0100755')
    unit='duck-lan-remote.service'
    write(U+unit,'[Unit]\nDescription=Local mobile remote 8080 / 8443\nStartLimitIntervalSec=120\nStartLimitBurst=4\n[Service]\nExecStart=%h/duckweb/duck-lan --lan %h/duckweb/lan-remote.html\nRestart=on-failure\nRestartSec=8\nNoNewPrivileges=true\nEnvironment=GOMAXPROCS=2\n[Install]\nWantedBy=default.target\n',new=True)
    debug(fs,'symlink '+U+'default.target.wants/'+unit+' ../'+unit,True)
    shadow='/etc/shadow';st=debug(fs,'stat '+shadow)
    uid,gid=map(int,re.search(rb'User:\s*(\d+)\s+Group:\s*(\d+)',st).groups())
    mode=re.search(rb'Mode:\s+(0[0-7]{3})',st)[1].decode()
    assert uid==0 and not int(mode,8)&7 and not debug(fs,'ea_list '+shadow).strip()
    key=sp.check_output([('/opt/homebrew/opt/openssl@3/bin/openssl' if sys.platform=='darwin' else 'openssl'),'passwd','-6','-stdin'],input=b'88888888\n').strip().decode()
    old=read(shadow);updated,n=re.subn(r'(?m)^orangepi:[^:\n]+:',lambda _:f'orangepi:{key}:',old);assert n==1
    write(shadow,updated,uid=uid,gid=gid,mode='010'+mode)
    # Upstream's first-run job already generates per-board SSH keys. Never
    # ship an active vendor private host identity, even briefly on first boot.
    first=read('/usr/lib/orangepi/orangepi-firstrun')
    assert 'rm -f /etc/ssh/ssh_host' in first and 'dpkg-reconfigure openssh-server' in first
    assert b'symlink' in debug(fs,'stat /etc/systemd/system/multi-user.target.wants/orangepi-firstrun.service')
    for algorithm in ('ecdsa','ed25519','rsa'):
        for ext in ('','.pub'):
            debug(fs,'rm /etc/ssh/ssh_host_'+algorithm+'_key'+ext,True)
    assert b'ssh_host_' not in debug(fs,'ls /etc/ssh')
    assert not read('/etc/machine-id').strip() and b'.nmconnection' not in debug(fs,'ls /etc/NetworkManager/system-connections')
    cfg=json.loads(read(H+'.config/duck/ai-settings.json'))
    assert set(cfg)<= {'model','tts','voice_mode'} and all('api_key' not in cfg.get(k,{}) for k in ('model','tts'))
    assert motion_contract(fs)==before
    for job in ['duck-wifi-setup.service','duckweb-dev.service',unit]:
        assert b'symlink' in debug(fs,'stat '+U+'default.target.wants/'+job)
    assert b'robotx' not in debug(fs,'ls '+U+'default.target.wants') and 'duckconsole.py' in read(U+'duckweb-dev.service')
    sp.run([e2('e2fsck'),'-fn',fs],check=True)
    digest=file_sha(part)
    os.rename(part,output)
    output.with_suffix('.sha256').write_text(digest+'  '+output.name+'\n')
    output.with_suffix('.json').write_text(json.dumps(dict(base=STOCK,sha256=digest,bytes=output.stat().st_size,boot0=BOOT0,unmodified_motion=before),indent=2)+'\n')
    print('R14 image verified',digest,flush=True)
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('stock','output','boot_source','peer'):ap.add_argument(name,type=Path)
    adapt(**vars(ap.parse_args()))
