"""Offline contracts for the standalone card; never issue real model requests."""
import contextlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import numpy as np
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import ai_settings
import standalone_asr as asr

HERE=Path(__file__).resolve().parent
class StandaloneSpeech(unittest.TestCase):
    def test_separate_settings_store_preserves_keys_but_does_not_expose_them(self):
        scope={};exec((HERE.parent/'ai_settings.py').read_text(),scope)
        with tempfile.TemporaryDirectory() as tmp:
            scope['CONFIG']=Path(tmp)
            a=dict(provider='siliconflow',model=asr.MODELS[1],api_key='test-only')
            scope['save']({'asr':a})
            scope['save']({'asr':{**a,'api_key':''},'voice_mode':'duck'})
            self.assertEqual(scope['read']()['asr']['api_key'],'test-only')
            self.assertNotIn('test-only',json.dumps(scope['public']()))
            with self.assertRaises(ValueError):scope['save']({'asr':{**a,'provider':'compatible'}})
            scope['save']({'asr':{**a,'clear_key':True}})
            self.assertFalse(scope['public']()['asr']['has_key'])

    def test_unconfigured_or_oversize_never_sends_audio(self):
        with mock.patch.object(ai_settings,'read',return_value={'asr':{}}),mock.patch.object(ai_settings.HTTP,'open') as send:
            self.assertEqual(asr.recognize(np.ones(16000)), '');send.assert_not_called()
        with mock.patch.object(ai_settings,'read',return_value={'asr':dict(model=asr.MODELS[1],api_key='test-only')}),mock.patch.object(ai_settings.HTTP,'open') as send:
            self.assertEqual(asr.recognize(np.ones(230000)), '');send.assert_not_called()

    def test_provider_receives_single_wav_and_only_the_asr_key(self):
        import io,wave
        from email.parser import BytesParser
        from email.policy import default
        def transport(req,timeout):
            self.assertEqual(req.full_url,'https://api.siliconflow.cn/v1/audio/transcriptions')
            self.assertEqual(req.get_header('Authorization'),'Bearer asr-only')
            self.assertLessEqual(timeout,8)
            r=BytesParser(policy=default).parsebytes(('Content-Type: '+req.get_header('Content-type')+'\r\n\r\n').encode()+req.data)
            parts={p.get_param('name',header='content-disposition'):p.get_payload(decode=True) for p in r.iter_parts()}
            self.assertEqual(parts['model'],asr.MODELS[1].encode())
            with wave.open(io.BytesIO(parts['file']),'rb') as wav:self.assertEqual((wav.getframerate(),wav.getsampwidth(),wav.getnchannels(),wav.getnframes()),(16000,2,1,16000))
            return contextlib.closing(io.BytesIO(json.dumps({'text':'你好'}).encode()))
        with mock.patch.object(ai_settings,'read',return_value={'model':{'api_key':'never-forward'},'asr':{'api_key':'asr-only','model':asr.MODELS[1]}}),mock.patch.object(ai_settings.HTTP,'open',side_effect=transport) as send:
            self.assertEqual(asr.recognize(np.zeros(16000)),'你好');self.assertEqual(send.call_count,1)
    def test_ambient_speech_does_not_open_provider(self):
        rec=asr.Recognizer.__new__(asr.Recognizer);rec.until=0;rec.k=mock.Mock()
        rec.k.is_ready.return_value=False
        with mock.patch.object(asr,'recognize') as provider:
            self.assertEqual(rec.decode(np.zeros(10000),8),'');provider.assert_not_called()

    def test_local_commands_require_wake_order_or_fresh_window(self):
        rec=asr.Recognizer.__new__(asr.Recognizer);rec.until=rec.command_until=0;rec.k=mock.Mock()
        def turn(hits):
            rec.k.is_ready.side_effect=[v for _ in hits for v in (True,False)]+[False,False]
            rec.k.get_result.side_effect=hits
            return rec.decode(np.zeros(3200*len(hits)),8)
        with mock.patch.object(asr,'recognize',side_effect=AssertionError('unexpected cloud call')),mock.patch.object(asr.time,'monotonic',return_value=10) as clock:
            self.assertEqual(turn(['热点配网']),'')
            self.assertEqual(turn(['地址是多少','豆豆']),'豆豆')
            self.assertEqual(turn(['热点配网']),'热点配网')
            self.assertEqual(turn(['豆豆地址是多少']),'豆豆，地址是多少')
            self.assertEqual(turn(['豆豆','热点配网']),'豆豆，热点配网')
            self.assertEqual(turn(['豆豆']),'豆豆')
            clock.return_value=19
            self.assertEqual(turn(['地址是多少']),'')

    def test_unrelated_conversation_still_uses_owner_asr(self):
        rec=asr.Recognizer.__new__(asr.Recognizer);rec.until=rec.command_until=float('inf');rec.k=mock.Mock()
        rec.k.is_ready.return_value=False
        with mock.patch.object(asr,'recognize',return_value='今天天气怎么样') as provider:
            self.assertEqual(rec.decode(np.zeros(16000),8),'今天天气怎么样')
            provider.assert_called_once()
if __name__=='__main__':unittest.main()
