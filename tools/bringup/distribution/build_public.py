"""Build standalone R14 user workstations from verified PBS runtimes and uv.lock wheels.
Inputs: build_public.py prepared-runtime-directory output-directory
Prepared directory: python-distributions/cpython-3.11.15-macos-{aarch64,x86_64}-none,
windows-standalone/python and deps-{apple,intel,windows} (packages unpacked from the locked wheels).
"""
from pathlib import Path
import zipfile,os,sys,shutil,stat
from concurrent.futures import ThreadPoolExecutor
DIST=Path(__file__).resolve().parent
SRC=DIST.parents[2]
CACHE,OUT=map(Path,sys.argv[1:]);OUT.mkdir(parents=True,exist_ok=True)
def build(target):
 name='macos' if target=='macos' else 'windows-x64'
 fn=OUT/('workbench-'+name+'.zip')
 with zipfile.ZipFile(fn.with_suffix('.tmp'), 'w', zipfile.ZIP_DEFLATED,compresslevel=4) as z:
  root='TangPingYa-R14/'
  def add(f,rel):z.write(f,root+str(rel))
  def txt(n,s,exec=False):
   i=zipfile.ZipInfo(root+n);i.create_system=3;i.external_attr=((0o100755 if exec else 0o100644)<<16);z.writestr(i,s.encode(),compress_type=zipfile.ZIP_DEFLATED)
  def walk(f,rel,mode='ordinary'):
   for a in sorted(f.rglob('*')):
    r=a.relative_to(f);parts=r.parts
    if a.is_symlink() and not a.resolve().is_relative_to(f.resolve()):continue
    if not a.is_file() or any(t in {'__pycache__','.DS_Store','.git','.pytest_cache','target','test','tests','testdata','idlelib','ensurepip','tkinter','turtledemo'} for t in parts) or a.suffix in ('.pyc','.pyo','.a','.pdb') or a.name.endswith('_test.py'):continue
    if mode=='standard' and (parts[0]=='site-packages' or parts[0].startswith('config-3.11') or a.name.startswith('_test') or a.name.startswith('_ctypes_test')):continue
    add(a,Path(rel)/r)
  for f in ('LICENSE','NOTICE','UPSTREAM-CHANGES.md','tools/bringup/app.py','tools/bringup/index.html','tools/bringup/agent.py','tools/joint_align/server.py','tools/joint_align/index.html','tools/joint_align/head-zero-vs-home.png'):add(SRC/f,f)
  for r in ('tools/joint_align/model','hardware/rev-a/mjcf/assets','firmware/imu-feetech'):walk(SRC/r,r)
  add(DIST/'workbench.py','workbench.py');add(DIST/'uv.lock','licenses/dependencies.lock')
  for k in (['apple','intel'] if target=='macos' else ['windows']):
   dest='runtime-'+k
   if k=='windows':
    p=CACHE/'windows-standalone/python';sp=dest+'/Lib/site-packages'
    for f in ['python.exe','python3.dll','python311.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt']:add(p/f,dest+'/'+f)
    walk(p/'Lib',dest+'/Lib','standard');walk(p/'DLLs',dest+'/DLLs','standard')
    msvcp,=list((CACHE/'deps-windows/numpy.libs').glob('msvcp140-*.dll'));add(msvcp,dest+'/MSVCP140.dll')
   else:
    p=CACHE/('python-distributions/cpython-3.11.15-macos-'+('aarch64' if k=='apple' else 'x86_64')+'-none');sp=dest+'/lib/python3.11/site-packages'
    for r in ('bin/python3.11','lib/libpython3.11.dylib'):add(p/r,dest+'/'+r)
    walk(p/'lib/python3.11',dest+'/lib/python3.11','standard')
   deps=CACHE/('deps-'+k);assert len(list(deps.glob('*.dist-info')))==17, k
   walk(deps,sp)
  if target=='macos':
   txt('启动工作台.command','#!/bin/zsh\ncd "${0:A:h}" || exit 1\nif [[ "$(sysctl -in hw.optional.arm64)" == 1 ]]; then arch=arm64; else arch="$(uname -m)"; fi\ncase "$arch" in\n arm64) r=apple;;\n x86_64) r=intel;;\n *) echo "本机处理器不支持"; read -k 1; exit 1;;\nesac\n"./runtime-$r/bin/python3.11" -I ./workbench.py "$@"\ns=$?\nif (( s )); then echo "未连接。请核对地址、密码和网络。按回车关闭。"; read; fi\nexit $s\n',True)
  else:
   txt('启动工作台.cmd','@echo off\r\nchcp 65001 >nul\r\ncd /d "%~dp0" || exit /b 1\r\n"runtime-windows\\python.exe" -I "workbench.py"\r\nif errorlevel 1 pause\r\n')
  txt('先读我.txt','躺平鸭 R14 · 装机工作台（HD-1910 / 2S / 1 GB）\n\n先完整解压本文件夹。双击“启动工作台”；输入机器人在本地路由器上的 IPv4（不加端口），再输入机器人的 SSH 密码。电脑与机器人须同网。工作台在本机运行，浏览器自动打开。结束时托稳、卸力，退出保持，再关闭终端。\n\n图文手册：https://天才码力.vip/products/tangpingya-linux/r14/\n配网热点：躺平鸭 / duck2026。SSH：orangepi / 88888888（出厂；改过用新密码）。\n本包不含机器人标定或用户数据。可选的 IMU 固件编译和 ST-Link 烧录需另备 Rust 与 probe-rs，正常标定无需使用。\n软件及第三方许可见 LICENSE、NOTICE、运行时及各依赖的许可证。包装变化：独立桌面启动器与临时 SSH 会话桥接；原 R14 机器人运动和标定算法不变。\n')
 os.replace(fn.with_suffix('.tmp'),fn);print(fn, fn.stat().st_size,flush=True)
with ThreadPoolExecutor(2) as ex:list(ex.map(build,['windows','macos']))
