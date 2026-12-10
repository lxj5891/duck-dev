"""Portable console entry and per-process SSH transport for the R14 assembly UI."""
import base64, getpass, hashlib, ipaddress, json, os, runpy, socket, sys, threading, time, urllib.request, webbrowser
from contextlib import ExitStack
from pathlib import Path
HERE = Path(__file__).resolve().parent
APP = HERE/'tools'/'bringup'/'app.py'
if not APP.exists():
    APP = HERE.parent/'app.py'

def lan(text):
    ip=ipaddress.IPv4Address(text.strip())
    if not any(ip in ipaddress.IPv4Network(n) for n in ('192.168.0.0/16','172.16.0.0/12','10.0.0.0/8')):
        raise ValueError('请输入本地路由器分配的 IPv4 地址，不加 http、端口或用户名。')
    return str(ip)

def handshake(ip):
    import paramiko
    s=socket.create_connection((ip,22),timeout=8)
    t=paramiko.Transport(s)
    try:
        t.get_security_options().key_types=('ssh-ed25519',)
        t.start_client(timeout=8)
        key=t.get_remote_server_key()
        return t,base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')
    except BaseException:t.close();raise

def stdio(argv):
    host='orangepi@'+lan(os.environ['DUCK_R14_IP'])
    while len(argv)>=2 and argv[0]=='-o':argv=argv[2:]
    if len(argv)<2 or argv[0]!=host:raise ValueError('本次会话的 SSH 目标不符')
    t,fp=handshake(os.environ['DUCK_R14_IP'])
    try:
        if fp!=os.environ['DUCK_R14_FP']:raise ValueError('本次连接的设备指纹已改变，请检查 IP 并重新启动工作台')
        t.auth_password('orangepi',os.environ['DUCK_R14_PASS']);t.set_keepalive(15);ch=t.open_session(timeout=8)
        ch.exec_command(' '.join(argv[1:]))
        if os.name=='nt':
            import msvcrt
            for fd in (0,1,2):msvcrt.setmode(fd,os.O_BINARY)
        def feed():
            try:
                while True:
                    b=os.read(0,65536)
                    if not b:break
                    ch.sendall(b)
                ch.shutdown_write()
            except (OSError,EOFError):pass
        def err():
            try:
                while True:
                    b=ch.recv_stderr(32768)
                    if not b:break
                    sys.stderr.buffer.write(b);sys.stderr.buffer.flush()
            except (EOFError,OSError):pass
        threading.Thread(target=feed,daemon=True).start()
        e=threading.Thread(target=err,daemon=True);e.start()
        while True:
            b=ch.recv(65536)
            if not b:break
            sys.stdout.buffer.write(b);sys.stdout.buffer.flush()
        rc=ch.recv_exit_status();e.join(1);return rc
    finally:t.close()

def port_pair():
    for port in (8780,8782,8790,8792,8794):
        with ExitStack() as stack:
            try:
                for n in (port,port+1):
                    s=stack.enter_context(socket.socket())
                    if os.name=='nt':s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                    s.bind(('127.0.0.1',n));s.listen(1)
                return port
            except OSError:continue
    raise RuntimeError('工作台端口已被占用，请退出不再使用的工位。')

def launch(ip_text=None):
    import paramiko
    if not sys.stdin.isatty():raise RuntimeError('请双击启动文件，并在弹出的终端输入 IP。')
    print('躺平鸭 R14 装机工作台\n电脑与机器人须连接同一个 Wi-Fi。结束前先卸力、退出校零，再关闭本窗口。',flush=True)
    ip=lan(ip_text or input('机器人局域网 IPv4：'));t,fp=handshake(ip)
    try:
        print(f'连接 orangepi@{ip}，本次 SSH 指纹 SHA256:{fp}')
        pw=getpass.getpass('机器人 SSH 密码（出厂为 88888888，输入不显示）：')
        t.auth_password('orangepi',pw)
    except paramiko.AuthenticationException as exc:raise RuntimeError('机器人 SSH 密码不正确。') from exc
    finally:t.close()
    os.environ.update(DUCK_R14_IP=ip,DUCK_R14_PASS=pw,DUCK_R14_FP=fp,DUCK_R14_SSH_BRIDGE=str(Path(__file__).resolve()))
    port=port_pair();base=f'http://127.0.0.1:{port}/';host='orangepi@'+ip
    def open_ready():
        for _ in range(40):
            try:
                with urllib.request.urlopen(base+'api/info',timeout=.5) as f:state=json.load(f)
                if state.get('host')==host and state.get('workbench_release')=='r14':
                    body=json.dumps({'op':'hello'}).encode()
                    req=urllib.request.Request(base+'api/call',data=body,headers={'Content-Type':'application/json'})
                    with urllib.request.urlopen(req,timeout=35) as f:hello=json.load(f)
                    if not hello.get('ok') or not hello.get('result',{}).get('hostname'):
                        print('机器人代理未就绪。检查连接后可在工作台总览刷新：'+base,flush=True);return
                    print('已收到机器人回执。工作台地址：'+base,flush=True)
                    if os.environ.get('DUCK_R14_NO_BROWSER')!='1':webbrowser.open(base)
                    return
            except OSError:time.sleep(.2)
    threading.Thread(target=open_ready,daemon=True).start()
    sys.argv=[str(APP),'--host',host,'--listen','127.0.0.1','--port',str(port)]
    try:runpy.run_path(str(APP),run_name='__main__')
    finally:os.environ.pop('DUCK_R14_PASS',None)
    return 0

if __name__=='__main__':
    try:sys.exit(stdio(sys.argv[2:]) if sys.argv[1:2]==['--stdio'] else launch(sys.argv[1] if len(sys.argv)>1 else None))
    except (KeyboardInterrupt,EOFError):sys.exit(1)
    except Exception as exc:print('连接失败：'+str(exc),file=sys.stderr);sys.exit(1)
