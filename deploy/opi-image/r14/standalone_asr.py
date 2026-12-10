"""Local keyword spotting and owner-configured direct ASR for the standalone 1 GB image."""
import io
import json
import secrets
import sys
import time
import wave
from pathlib import Path
from urllib.request import Request

MODELS = ('XingChenAGI/XingChenASR-V3.2', 'FunAudioLLM/SenseVoiceSmall',
          'XingChenAGI/XingChenASR-Diarize-V3.0', 'XingChenAGI/XingChenGSR-V1.0')
BASE = 'https://api.siliconflow.cn/v1'
# Labels are understood by the stock provisioning service and lifed. The model
# already includes Mandarin and English tokens; these are phrases, not weights.
WAKE = '豆豆'
LOCAL = (
    ('b ào d ì zh ǐ', '地址是多少'),
    ('d ì zh ǐ sh ì d uō sh ǎo', '地址是多少'),
    ('AY1 P IY1 sh ì d uō sh ǎo', '地址是多少'),
    ('ài p ī sh ì d uō sh ǎo', '地址是多少'),
    ('ài p í sh ì d uō sh ǎo', '地址是多少'),
    ('r è d iǎn', '热点配网'),
    ('r è d iǎn l ián w ǎng', '热点配网'),
    ('r è d iǎn p èi w ǎng', '热点配网'),
    ('sh ǒu j ī p èi w ǎng', '热点配网'),
    ('y òng r è d iǎn p èi w ǎng', '热点配网'),
    ('y òng r è d iǎn l ián w ǎng', '热点配网'),
)

def keyword_file():
    wake = 'd òu d òu'
    rows = [f'{wake} @{WAKE}']
    for tokens, label in LOCAL:
        rows += [f'{tokens} @{label}', f'{wake} {tokens} @{WAKE}{label}']
    return '\n'.join(rows)+'\n'
# The stock model settings module owns persistence and rejects cross-endpoint redirects.
sys.path.insert(0, str(Path.home()/'duckbrain'))
import ai_settings

def recognize(samples):
    import numpy as np
    cfg=ai_settings.read().get('asr',{})
    key=cfg.get('api_key','')
    if not key or cfg.get('model') not in MODELS or not 0<len(samples)<=224000:return ''
    data=io.BytesIO()
    with wave.open(data,'wb') as w:
        w.setparams((1,2,16000,0,'NONE','not compressed'))
        w.writeframes((np.clip(samples,-1,1)*32767).astype('<i2').tobytes())
    boundary=secrets.token_hex(18)
    h=('--'+boundary+'\r\nContent-Disposition: form-data; name="model"\r\n\r\n'+cfg['model']+
       '\r\n--'+boundary+'\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n').encode()
    req=Request(BASE+'/audio/transcriptions',data=h+data.getvalue()+('\r\n--'+boundary+'--\r\n').encode(),
                headers={'Authorization':'Bearer '+key,'Content-Type':'multipart/form-data; boundary='+boundary})
    try:
        with ai_settings.HTTP.open(req,timeout=7) as r: raw=r.read(16385)
        if len(raw)>16384:return ''
        t=json.loads(raw).get('text')
        return t.strip() if isinstance(t,str) else ''
    except (OSError,ValueError):
        return ''

class Recognizer:
    def __init__(self):
        import sherpa_onnx
        self.folder=Path(__file__).parent/'wake-zh'
        self.k=sherpa_onnx.KeywordSpotter(encoder=str(next(self.folder.glob('encoder*.onnx'))),
             decoder=str(next(self.folder.glob('decoder*.onnx'))),joiner=str(next(self.folder.glob('joiner*.onnx'))),
             tokens=str(self.folder/'tokens.txt'),keywords_file=str(self.folder/'keywords.txt'),num_threads=1)
        self.until=0
        self.command_until=0

    def decode(self,samples,window):
        import numpy as np
        if not 0<len(samples)<=224000:return ''
        st=self.k.create_stream()
        end=len(samples); chunks=np.concatenate((samples,np.zeros(6400,np.float32)))
        now=time.monotonic()
        called=False; command=''; at=0; cmd_at=0
        for i in range(0,len(chunks),3200):
            st.accept_waveform(16000,chunks[i:i+3200])
            if i+3200>=len(chunks):st.input_finished()
            while self.k.is_ready(st):
                self.k.decode_stream(st)
                found=self.k.get_result(st)
                if found:
                    if found.startswith(WAKE):
                        called=True;at=min(end,i+3200)
                    word=found.removeprefix(WAKE)
                    if word and (called or now<self.command_until):
                        command=word;cmd_at=min(end,i+3200)
                    self.k.reset_stream(st)
        if called:
            self.command_until=now+window
            self.until=now+window
        if command and end-cmd_at<=9600:
            self.command_until=0
            return (WAKE+'，' if called else '')+command
        if called:
            # A single turn may contain both the name and the question.
            if (end-at)/16000>.30:
                text=recognize(samples)
                return text if WAKE in text else WAKE+'，'+text if text else WAKE
            return WAKE
        if now>self.until:return ''
        text=recognize(samples)
        if text:self.until=time.monotonic()+window
        return text
