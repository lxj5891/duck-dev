#!/bin/zsh
set -eu
# A reconnect authenticates only the transport; never replay a remote command.
if [[ "${1:-}" == --transport ]]; then
  shift
  exec /usr/bin/python3 -c '
import errno,fcntl,os,pathlib,socket,subprocess as sp,sys,time
cm=pathlib.Path(os.environ["DUCK_LOCAL_CM"]); dest=(cm.parent/"host").read_text().strip()
if dest not in sys.argv[1:]:sys.exit("工作台连接目标不匹配")
ssh="/usr/bin/ssh"; base=[ssh,"-F",str(cm.parent/"ssh_config"),"-S",str(cm)]
def live():
 if not cm.exists():return False
 try:return sp.run(base+["-O","check",dest],stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=2).returncode==0
 except sp.TimeoutExpired:sys.exit("SSH 连接尚未响应，请稍后重连")
if not live():
 if (cm.parent/"first-login").exists():sys.exit("请先在 Mac 启动工作台的终端完成首次 SSH 登录，然后刷新总览。")
 with (cm.parent/"transport.lock").open("a") as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if not live():
   cooldown=cm.parent/"retry-after"
   if cooldown.exists() and float(cooldown.read_text() or "0")>time.time():sys.exit("上次 SSH 认证或连接失败，稍后可重试；若密码已更改，请重新打开启动脚本")
   if cm.exists():
    with socket.socket(socket.AF_UNIX) as probe:
     probe.settimeout(1)
     if probe.connect_ex(str(cm))!=errno.ECONNREFUSED:sys.exit("现有 SSH 连接仍在交接")
    cm.unlink(missing_ok=True)
   env=dict(os.environ,DUCK_WB_HOST=dest,SSH_ASKPASS_REQUIRE="force",SSH_ASKPASS=str(cm.parent/"ask"),DISPLAY="workbench",LC_ALL="C")
   r=sp.run(base+["-M","-N","-f","-o","StrictHostKeyChecking=yes","-o","HostKeyAlgorithms=ssh-ed25519","-o","UpdateHostKeys=no","-o","ConnectTimeout=5","-o","ServerAliveInterval=10","-o","ServerAliveCountMax=2","-o","NumberOfPasswordPrompts=1",dest],stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.PIPE,env=env,timeout=12)
   if r.returncode:
    cooldown.write_text(str(time.time()+(300 if b"Permission denied" in r.stderr else 5)));sys.exit(r.stderr.decode(errors="replace").strip() or "SSH 未连接")
   cooldown.unlink(missing_ok=True)
os.execv(ssh,base+["-o","ControlMaster=no","-o","BatchMode=yes","-o","ProxyCommand=false",*sys.argv[1:]])' "$@"
fi
if [[ -n "${DUCK_WB_HOST:-}" && ( "${1:-}" == "$DUCK_WB_HOST's password: " || "${1:-}" == "$DUCK_WB_HOST's password:" ) ]]; then
  print -r -- 88888888
  exit 0
fi
typeset duck_ip="${1:-}"
if [[ -z "$duck_ip" ]]; then read "duck_ip?请输入配网后机器人在本地路由器上的 IPv4 地址：" ; fi
duck_route=$(/usr/bin/python3 - "$duck_ip" <<'CHECK'
import sys,ipaddress,socket,json
from contextlib import ExitStack
from http.client import HTTPConnection, HTTPException
a=ipaddress.IPv4Address(sys.argv[1])
assert any(a in ipaddress.IPv4Network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')), '请输入局域网 IP'
free=None
for port in (8780,8782,8790,8792,8794):
 with ExitStack() as stack:
  try:
   for p in (port,port+1):
    s=stack.enter_context(socket.socket())
    s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    s.bind(('127.0.0.1',p));s.listen(1)
   if free is None:free=port
   continue
  except OSError:pass
 c=HTTPConnection('127.0.0.1',port,timeout=.5)
 try:
  c.request('GET','/api/info');r=c.getresponse()
  if r.status==200:
   info=json.loads(r.read(8192))
   if info.get('workbench_release')=='r14' and info.get('host')=='orangepi@'+str(a) and info.get('config')=='~/robot/active.toml' and 'calib_port' in info:
    c.close()
    c=HTTPConnection('127.0.0.1',port,timeout=8)
    c.request('POST','/api/call',body='{"op":"hello"}',headers={'Content-Type':'application/json'})
    reply=json.loads(c.getresponse().read(65536))
    if reply.get('ok') and (reply.get('result') or {}).get('hostname'):
     print('reuse:'+str(port));break
 except (OSError,ValueError,AttributeError,EOFError,HTTPException):pass
 finally:c.close()
else:
 if free is None:sys.exit('本机没有可用的工作台端口，请先退出闲置工作台。')
 print('start:'+str(free))
CHECK
)
duck_port="${duck_route#*:}"
duck_url="http://127.0.0.1:$duck_port/"
if [[ "$duck_route" == reuse:* ]]; then
  print "此机器人的工作台已打开：$duck_url"
  [[ "${DUCK_WB_SIDEBAR:-0}" == 1 ]] || /usr/bin/open "$duck_url"
  exit 0
fi
duck_host=orangepi@"$duck_ip"
duck_tmp=$(mktemp -d /tmp/duck-local.XXXXXX)
duck_app="${0:A:h}/../../../tools/bringup/app.py"
duck_py="${DUCK_WORKBENCH_PYTHON:-$HOME/.local/share/tangpingya/workbench-python}"
if ! [[ -x "$duck_py" ]]; then duck_py=$(command -v python3); fi
"$duck_py" -I -c 'import numpy,mujoco,serial,tomllib' || { print '请用包含 numpy、mujoco、pyserial 的 Python 3.11+ 设置 DUCK_WORKBENCH_PYTHON'; exit 1; }
[[ -r "$duck_app" && -x "$duck_py" ]] || { print '未找到原版工作台或其本机 Python 环境'; exit 1; }
duck_cm="$duck_tmp/cm"
# A card generates new host keys at first boot. Trust the entered LAN IP on
# this launch and pin the key for this session only, including reconnects.
umask 077
: > "$duck_tmp/known_hosts"
cat > "$duck_tmp/ssh_config" <<CONF
Host *
    UserKnownHostsFile "$duck_tmp/known_hosts"
    GlobalKnownHostsFile /dev/null
    StrictHostKeyChecking yes
    HostKeyAlgorithms ssh-ed25519
    UpdateHostKeys no
    PreferredAuthentications password
    PasswordAuthentication yes
    PubkeyAuthentication no
    ForwardAgent no
    ForwardX11 no
    ClearAllForwardings yes
CONF
duck_pid=''
trap '[[ -z "$duck_pid" ]] || kill "$duck_pid" 2>/dev/null || true; /usr/bin/ssh -S "$duck_cm" -O exit "$duck_host" >/dev/null 2>&1 || true; rm -f -- "$duck_tmp/known_hosts" "$duck_tmp/ssh_config" "$duck_tmp/ssh" "$duck_tmp/ask" "$duck_tmp/host" "$duck_tmp/transport.lock" "$duck_tmp/retry-after" "$duck_tmp/first-login"; rmdir "$duck_tmp" 2>/dev/null || true' EXIT
: > "$duck_tmp/first-login"
print -r -- "$duck_host" > "$duck_tmp/host"
ln -s -- "${0:A}" "$duck_tmp/ask"
cat > "$duck_tmp/ssh" <<'SH'
#!/bin/sh
exec "$DUCK_WORKBENCH_LAUNCHER" --transport "$@"
SH
chmod 700 "$duck_tmp/ssh"
export DUCK_WORKBENCH_LAUNCHER="${0:A}" DUCK_LOCAL_CM="$duck_cm" PATH="$duck_tmp:$PATH"
print "连接 $duck_host，请输入机器人的 SSH 密码。"
# Only the first master may learn a key. Reconnects use the cached session key.
if ! LC_ALL=C /usr/bin/ssh -F "$duck_tmp/ssh_config" -M -N -f -S "$duck_cm" -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR -o ConnectTimeout=6 -o ServerAliveInterval=10 -o ServerAliveCountMax=2 "$duck_host"; then
  print -u2 "SSH 登录失败，请检查机器人 IP 和 SSH 密码。"
  exit 1
fi
"$duck_py" -I "$duck_app" --host "$duck_host" --port "$duck_port" --listen 127.0.0.1 &
duck_pid=$!
rm -f -- "$duck_tmp/first-login"
duck_ready=no
for _ in {1..50}; do
    if /usr/bin/curl --noproxy '*' -fsS --max-time 1 "${duck_url}api/info" 2>/dev/null | /usr/bin/python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("host")!=sys.argv[1])' "$duck_host" 2>/dev/null; then
      if ! /usr/bin/curl --noproxy '*' -fsS --max-time 30 -H 'Content-Type: application/json' -d '{"op":"hello"}' "${duck_url}api/call" | /usr/bin/python3 -c 'import json,sys; x=json.load(sys.stdin); sys.exit(0 if x.get("ok") and (x.get("result") or {}).get("hostname") else x.get("error","未收到机器人回执"))'; then
      print -u2 "机器人代理未连通，工作台未打开。"; exit 1
    fi
    duck_ready=yes
    [[ "${DUCK_WB_SIDEBAR:-0}" == 1 ]] || /usr/bin/open "$duck_url"
    break
    fi
    sleep 0.2
  done
[[ "$duck_ready" == yes ]] || { print -u2 "工作台未能启动：$duck_url"; exit 1; }
print "工作台：$duck_url 。结束时退出校零，回到这个终端按 Ctrl-C。"
wait "$duck_pid"
