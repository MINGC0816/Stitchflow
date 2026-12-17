import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from scripts.maintenance import ensure_qwen_embedding as startup


class StartupTests(unittest.TestCase):
    def test_existing_service_is_checked_once_without_spawning(self):
        response=io.BytesIO(json.dumps(dict(status='ok',model='Qwen3-Embedding-0.6B')).encode())
        with patch.object(startup,'urlopen',return_value=response) as health,patch.object(startup.subprocess,'Popen') as spawn:
            self.assertTrue(startup.ensure()['reused']);health.assert_called_once();spawn.assert_not_called()

    def test_cold_start_waits_on_one_ready_line_and_hides_child_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for file in ['deps/qwen-embedding-env/Scripts/python.exe','models/qwen3-embedding-0.6b/model.safetensors']:
                path=root/file;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'filesystem fixture')
            class Ready(io.StringIO):
                reads=0
                def readline(self,*args):self.reads+=1;return super().readline(*args)
            stream=Ready('Qwen3-Embedding-0.6B ready on cpu, port 8792\n')
            child=SimpleNamespace(pid=123,stdout=stream)
            with patch.object(startup,'urlopen',side_effect=OSError('not listening')) as health,patch.object(startup.subprocess,'Popen',return_value=child) as spawn:
                result=startup.ensure(root,port=8792,device='cpu')
            self.assertFalse(result['reused']);self.assertEqual(stream.reads,1);health.assert_called_once()
            self.assertEqual(spawn.call_args.kwargs['env']['PYTHONPATH'],'')
            self.assertEqual(spawn.call_args.kwargs['creationflags'],getattr(startup.subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(spawn.call_args.args[0][-4:],['--port','8792','--device','cpu'])
            self.assertEqual(json.loads((root/'data/video_match_v2/local-embedding-8792/startup.json').read_text(encoding='utf8'))['pid'],123)
            self.assertFalse((root/'data/video_match_v2/local-embedding').exists())

    def test_wrong_service_never_gets_silently_replaced(self):
        with patch.object(startup,'urlopen',return_value=io.BytesIO(b'{"status":"ok","model":"other"}')),patch.object(startup.subprocess,'Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError,'不是预期'):startup.ensure()
            spawn.assert_not_called()


if __name__=='__main__':unittest.main()
