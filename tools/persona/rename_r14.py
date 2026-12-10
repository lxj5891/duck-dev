"""躺平鸭 R14：设置本机昵称；不会启动服务、上力或改动热点。"""
import json
import os
import re
import tempfile
from pathlib import Path


def atomic_write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def rename(home, name, pinyin=''):
    if not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9]{1,12}', name):
        raise ValueError('昵称限 1–12 个汉字、字母或数字。')
    if pinyin and not re.fullmatch(r'[a-züv]+[1-5]( [a-züv]+[1-5]){0,11}', pinyin):
        raise ValueError('拼音示例：tang3 tang2')
    example = json.loads((home/'persona/example.json').read_text(encoding='utf-8'))
    unit = home/'.config/systemd/user/duckbrain-openrouter.service'
    if not unit.is_file() or not (home/'voiced/standalone_asr.py').is_file():
        raise ValueError('此工具只用于躺平鸭 R14 1 GB 独立版。')
    path = home/'.config/duck/persona.json'
    drop = unit.parent/(unit.name+'.d')/'90-owner-name.conf'
    conf = '[Service]\nEnvironment="DUCK_NAME='+name+'"\n'
    if drop.exists() and not re.fullmatch(r'\[Service\]\nEnvironment="DUCK_NAME=[\u3400-\u9fffA-Za-z0-9]{1,12}"\n',drop.read_text()):
        raise ValueError('已有其他同名配置，保留原文件。')
    old = path.read_bytes() if path.is_file() else None
    own = json.loads(old) if old is not None else {}
    if not isinstance(own, dict):
        raise ValueError('现有人设不是 JSON 对象，已保留原文件。')
    current = own.get('name', example['name'])
    aliases = own.get('name_aliases', example['name_aliases'])
    if not isinstance(aliases,list) or not all(isinstance(a,str) for a in aliases):
        raise ValueError('现有别名不是文字列表，已保留原文件。')
    own['name']=name
    own['name_aliases']=list(dict.fromkeys(['豆豆',*aliases]))
    if pinyin: own['name_pinyin']=pinyin
    for key in ('description','character','chat_character'):
        value=own.get(key,example.get(key))
        if isinstance(value,str) and current: own[key]=value.replace(current,name)
        elif isinstance(value,list) and current: own[key]=[s.replace(current,name) for s in value]
    atomic_write(path,(json.dumps(own,ensure_ascii=False,indent=2)+'\n').encode())
    try:
        atomic_write(drop,conf.encode())
    except BaseException:
        if old is None:path.unlink(missing_ok=True)
        else:atomic_write(path,old)
        raise


if __name__=='__main__':
    try:
        rename(Path.home(),input('新昵称：').strip(),input('带声调拼音（如 tang3 tang2，回车保留原读音）：').strip())
    except (OSError, ValueError, KeyError) as e:
        raise SystemExit(str(e))
    print('昵称已保存。托稳并卸力后正常重启生效；离线仍说「豆豆」唤醒。')
