"""Directory moves must preserve resources, imports and data locations."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from app.paths import PROJECT_ROOT, PROMPTS_DIR, CONFIG_DIR, RESOURCES_DIR, frontend_file


class ProjectLayoutTests(unittest.TestCase):
    def test_runtime_resources_are_resolved_from_project_root(self):
        for file in [PROMPTS_DIR/'audience_generate_v1.md',
                     CONFIG_DIR/'analysis_fields_defaults.json',
                     CONFIG_DIR/'creative_v11_tag_ids.json',
                     RESOURCES_DIR/'fashion_cases.json']:
            self.assertTrue(file.is_file(), str(file))

    def test_every_frontend_asset_uses_the_public_asset_mapping(self):
        assets=list((PROJECT_ROOT/'frontend').rglob('*'))
        for file in (p for p in assets if p.is_file()):
            self.assertEqual(file, frontend_file(file.name))

    def test_backend_does_not_import_the_old_flat_modules(self):
        names={p.stem for p in (PROJECT_ROOT/'app').rglob('*.py')}
        for file in (PROJECT_ROOT/'app').rglob('*.py'):
            for node in ast.walk(ast.parse(file.read_text(encoding='utf-8'))):
                if isinstance(node, ast.ImportFrom) and node.level==0:
                    self.assertNotIn(node.module, names, str(file))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name, names, str(file))

    def test_launcher_and_database_paths_work_from_another_directory(self):
        code="""
import importlib, json
import server
from app.paths import PROJECT_ROOT
print(json.dumps({'same_module': server is importlib.import_module('app.server'),
                  'data': str(server.DATA),
                  'creative_db': str(server.CONTENT.store.filename),
                  'root': str(PROJECT_ROOT)}))
"""
        with tempfile.TemporaryDirectory() as folder:
            env=dict(os.environ, FASHION_DATA_DIR=folder, PYTHONUTF8='1')
            env['PYTHONPATH']=os.pathsep.join([str(PROJECT_ROOT), str(PROJECT_ROOT/'deps')])
            result=subprocess.run([sys.executable, '-c', code], cwd=folder, env=env,
                                  capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(0, result.returncode, result.stderr)
            observed=json.loads(result.stdout)
            self.assertTrue(observed['same_module'])
            self.assertEqual(Path(folder), Path(observed['data']))
            self.assertEqual(Path(folder)/'content_workbench.db', Path(observed['creative_db']))
            self.assertEqual(PROJECT_ROOT, Path(observed['root']))

    def test_isolated_asr_worker_remains_next_to_its_client(self):
        from app.media.qwen_asr_client import QwenASRClient
        client=QwenASRClient(PROJECT_ROOT)
        self.assertEqual(PROJECT_ROOT/'app/media/qwen_asr_worker.py', client.worker)
        self.assertTrue(client.worker.is_file())
