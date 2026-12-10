"""Board-local adapter. The builder inserts the canonical workbench operations below."""
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib

# GENERATED_WORKBENCH_OPERATIONS

class Ctx:
    usb = False
    cfg_path = os.path.realpath(os.path.expanduser("~/robot/active.toml"))

def snapshot():
    r = subprocess.run(["systemctl","--user","show","robotd-dev.service","padd-dev.service",
                        "--property=Id,ActiveState,MainPID"], capture_output=True, text=True, timeout=5, check=True)
    units = {}
    for block in r.stdout.strip().split("\n\n"):
        fields = dict(line.split("=",1) for line in block.splitlines() if "=" in line)
        units[fields["Id"]] = fields
    rd, pad = units["robotd-dev.service"], units["padd-dev.service"]
    with open(Ctx.cfg_path,"rb") as f: conf = tomllib.load(f)
    policy = conf.get("policy",{})
    return dict(robotd=rd["ActiveState"], pid=int(rd["MainPID"]), ready=rd["ActiveState"]=="active" and os.path.exists("/tmp/robotd.sock"),
                padd=pad["ActiveState"], policy=bool(policy), hd1910=configured_duck_model(conf)=="hd1910",
                walk_model=os.path.basename(str(policy.get("walk") or policy.get("path") or policy.get("model") or "")))

def operate(action):
    state=snapshot()
    if action=="status":return state
    if action not in ("start","enable"):raise RuntimeError("不支持的操作")
    if not state["hd1910"] or not image_config_command("duck-services"):
        raise RuntimeError("请在装机工作台确认本机 HD-1910（2S）配置")
    if state["robotd"] not in ("active","inactive","failed") or state["padd"] in ("activating","deactivating"):
        raise RuntimeError("服务正在切换，请稍后刷新")
    pids=robotd_pids()
    if pids and (pids!=[state["pid"]] or robotd_params_path(pids[0])!=Ctx.cfg_path):
        raise RuntimeError("其他运动进程正在使用机器人，请先退出调试")
    if pids and not state["ready"]:raise RuntimeError("运动进程尚未就绪，请稍后刷新")
    with open(Ctx.cfg_path,"rb") as f:port=tomllib.load(f).get("bus",{}).get("port")
    if not port or not os.path.exists(port) or not shutil.which("fuser"):raise RuntimeError("无法确认舵机总线状态")
    owners=subprocess.run(["fuser",port],capture_output=True,timeout=3)
    owners_ok=(owners.returncode==1 and not owners.stdout.strip() and not owners.stderr.strip())
    if owners.returncode==0:
        holders=owners.stdout.split()
        owners_ok=bool(holders) and all(v.isdigit() and int(v) in pids for v in holders)
    if not owners_ok:raise RuntimeError("无法独占总线，请先退出校零保持或总线测试")
    if action=="start":
        result=op_robotd_start({})
    else:
        # R14's system hotspot stays enabled independently. Leave the upstream
        # switch from setup hearing to whole-robot hearing entirely to duck-services.
        if state["ready"] and state["padd"]=="active" and state["policy"] and all(
            user_unit(u,"is-enabled").stdout.strip()=="enabled" for u in
            ("robotd-dev","padd-dev","lifed-dev","voiced-dev","visiond-dev","duckweb-dev","tofd-dev")):
            result={"msg":"整机服务已启用"}
        else:
            result=op_enable_duck_services({})
    state=snapshot()
    if not state["ready"] or (action=="enable" and (state["padd"]!="active" or not state["policy"])):
        raise RuntimeError("未读到完整的启动回执，请刷新服务状态")
    return {**state,"msg":result["msg"]}

if __name__=="__main__":
    try:
        action,=sys.argv[1:]
        print(json.dumps(operate(action),ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"error":str(e)[:230] if isinstance(e,RuntimeError) else "无法读取或启动服务，请检查工作台状态"},ensure_ascii=False))
