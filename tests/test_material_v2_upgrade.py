import tempfile
import unittest
from pathlib import Path

from app.production.material_understanding import (
    MaterialUnderstandingService,
    _parse_vlm_response,
    snap_window_to_speech,
)
from app.production.production_service import ProductionService
from app.video.editing_style_templates import EditingStyleTemplateStore
from app.video.video_material_integration import (
    _apply_interleaved_layout,
    _apply_understanding_and_style,
)


class MaterialV2UpgradeTests(unittest.TestCase):
    def test_speech_safe_highlight_snapping(self):
        speech = {
            'has_speech': True,
            'runs': [
                {'start_ms': 1100, 'end_ms': 3400, 'text': '这件灰色连帽卫衣版型特别显瘦'},
                {'start_ms': 3600, 'end_ms': 5900, 'text': '内里加绒手感非常柔软'},
                {'start_ms': 7200, 'end_ms': 10200, 'text': '继续看下一款'},
            ],
        }
        # Raw highlight starts mid-first-sentence (1500) and ends mid-second-sentence (4500)
        s, e, snapped = snap_window_to_speech(1500, 4500, 15000, speech, target_max_ms=7000)
        self.assertTrue(snapped)
        self.assertLessEqual(s, 1100)  # never cuts off start of clause 1
        self.assertGreaterEqual(e, 5900)  # includes full clause 2

    def test_parse_vlm_response_produces_stage_garments_and_highlights(self):
        body = {
            'stage': 'fold',
            'stage_confidence': 0.95,
            'visual_summary': '桌面上抚平并折叠米白色针织开衫',
            'garments': [{'color': '米', 'kind': '开衫', 'details': ['长毛', '黑扣']}],
            'hands': ['黑色长袖'],
            'highlights': [
                {'start_s': 1.2, 'end_s': 5.8, 'action_type': 'fold_action', 'description': '铺平抚平袖口并对折', 'score': 0.92}
            ],
        }
        res = _parse_vlm_response(body, 16000, {'has_speech': False, 'runs': []}, folder_stage='fold')
        self.assertEqual(res['stage'], 'fold')
        self.assertEqual(res['garments'][0]['label'], '米开衫·长毛/黑扣')
        self.assertEqual(res['best_window']['start_ms'], 1200)
        self.assertEqual(res['best_window']['end_ms'], 5800)

    def test_interleaved_layout_groups_outfits_into_laisen_rounds(self):
        shots = [
            {'stage': 'pick', 'outfit_index': 1, 'duration_ms': 3000, 'frames': 90},
            {'stage': 'pick', 'outfit_index': 2, 'duration_ms': 3000, 'frames': 90},
            {'stage': 'pick', 'outfit_index': 3, 'duration_ms': 3000, 'frames': 90},
            {'stage': 'pick', 'outfit_index': 4, 'duration_ms': 3000, 'frames': 90},
            {'stage': 'fold', 'outfit_index': 1, 'duration_ms': 5000, 'frames': 150},
            {'stage': 'fold', 'outfit_index': 2, 'duration_ms': 5000, 'frames': 150},
            {'stage': 'fold', 'outfit_index': 3, 'duration_ms': 5000, 'frames': 150},
            {'stage': 'fold', 'outfit_index': 4, 'duration_ms': 5000, 'frames': 150},
            {'stage': 'pack', 'outfit_index': None, 'duration_ms': 3500, 'frames': 105},
            {'stage': 'pack', 'outfit_index': None, 'duration_ms': 3500, 'frames': 105},
        ]
        out = _apply_interleaved_layout(shots, group_size=2)
        seq = [(s['stage'], s['outfit_index']) for s in out]
        self.assertEqual(seq, [
            ('pick', 1), ('pick', 2), ('fold', 1), ('fold', 2), ('pack', None),
            ('pick', 3), ('pick', 4), ('fold', 3), ('fold', 4), ('pack', None),
        ])
        self.assertEqual(out[-1]['timeline_end_ms'], sum(s['duration_ms'] for s in shots))

    def test_understanding_trims_long_fold_clip_in_integration(self):
        with tempfile.TemporaryDirectory() as td:
            prod = ProductionService(Path(td))
            aid = 'a' * 32
            with prod.store.connect(True) as db:
                db.execute(
                    "INSERT INTO video_assets(id,fingerprint,name,path,metadata,category,tags,description,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (aid, 'fp', '款式1_整理.mov', 'assets/a.mov', '{"duration_ms":17000,"store_id":"jingsilu"}', '第一视角', '[]', '', '2026-12-12T00:00:00Z'),
                )
            prod.understanding.save_understanding(aid, {
                'stage': 'fold',
                'visual_summary': '桌面折叠开衫',
                'garments': [{'color': '米', 'kind': '开衫', 'details': [], 'label': '米开衫'}],
                'highlights': [{'start_ms': 1000, 'end_ms': 6200, 'action_type': 'fold_action', 'description': '折叠', 'score': 0.9, 'has_speech': True}],
                'best_window': {'start_ms': 1000, 'end_ms': 6200, 'action_type': 'fold_action', 'reason': '精华区间', 'speech_snapped': True},
                'speech': {'has_speech': True, 'runs': []},
                'source': 'vlm',
            }, confirmed=True)
            shots = [{'asset_id': aid, 'stage': 'fold', 'source_start_ms': 0, 'source_end_ms': 17000, 'duration_ms': 17000, 'shot_ms': 17000, 'frames': 510}]
            trimmed = _apply_understanding_and_style(prod, shots, {'rhythm': {'fold_max_ms': 8500}}, 6000)
            self.assertEqual(trimmed[0]['source_start_ms'], 1000)
            self.assertEqual(trimmed[0]['source_end_ms'], 6200)
            self.assertEqual(trimmed[0]['duration_ms'], 5200)

    def test_laisen_editing_style_template_learns_from_real_db(self):
        with tempfile.TemporaryDirectory() as td:
            prod = ProductionService(Path(td))
            est = EditingStyleTemplateStore(prod.store)
            tpl = est.learn_from_account(account_name='Laisen韩国女装')
            self.assertIn('Laisen', tpl['account_name'])
            self.assertGreaterEqual(tpl['sample_video_count'], 1)
            self.assertGreater(tpl['rhythm']['observed_shots'], 0)
            self.assertTrue(tpl['patterns'])



    def test_remove_material_clears_tags_understanding_and_pairs(self):
        import tempfile, json
        from pathlib import Path
        from app.production.production_store import ProductionStore
        from app.production.production_material_v2 import MaterialLibrary
        from app.production.material_understanding import MaterialUnderstandingService
        with tempfile.TemporaryDirectory() as td:
            store = ProductionStore(Path(td) / 'prod.db')
            lib = MaterialLibrary(store)
            aid = 'a' * 32
            bid = 'b' * 32
            with store.connect(True) as db:
                db.execute('''CREATE TABLE IF NOT EXISTS video_assets(
                    id TEXT PRIMARY KEY, name TEXT, path TEXT, category TEXT,
                    metadata TEXT, fingerprint TEXT, created_at TEXT, updated_at TEXT)''')
                db.execute('''CREATE TABLE IF NOT EXISTS material_pairs(
                    id TEXT PRIMARY KEY, store_id TEXT, shoot_date TEXT, outfit_index INT,
                    pick_asset_id TEXT, fold_asset_id TEXT, status TEXT, score REAL,
                    note TEXT, created_at TEXT, updated_at TEXT)''')
                meta = json.dumps({'store_id': 'jingsilu', 'store_name': '经四路店', 'duration_ms': 8000})
                for xid, nm in ((aid, '2026-12-05 100000.mov'), (bid, '2026-12-05 100500.mov')):
                    cols = [c[1] for c in db.execute('PRAGMA table_info(video_assets)')]
                    row_map = {'id': xid, 'name': nm, 'path': f'assets/{xid}.mov', 'category': '第一视角',
                               'metadata': meta, 'fingerprint': xid, 'created_at': '2026-12-05', 'updated_at': '2026-12-05'}
                    use_cols = [c for c in cols if c in row_map]
                    db.execute(f"INSERT INTO video_assets({','.join(use_cols)}) VALUES ({','.join('?'*len(use_cols))})",
                               [row_map[c] for c in use_cols])
                db.execute('INSERT INTO material_pairs VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           ('p' * 32, 'jingsilu', '2026-12-05', 1, aid, bid, 'paired', 3.0, '', '2026-12-05', '2026-12-05'))
            lib.tag(aid, stage='pick', shoot_date='2026-12-05', garments=[{'color': '米', 'kind': '外套'}])
            lib.tag(bid, stage='fold', shoot_date='2026-12-05', garments=[{'color': '米', 'kind': '外套'}])
            class FakeProd:
                def __init__(self, st, lb): self.store, self.library = st, lb
            usvc = MaterialUnderstandingService(FakeProd(store, lib))
            usvc.save_understanding(aid, {'stage': 'pick', 'visual_summary': 'ok', 'garments': [], 'highlights': [], 'best_window': {}})
            res = lib.remove(aid)
            self.assertTrue(res['deleted'])
            self.assertEqual(res['removed_understanding'], 1)
            self.assertEqual(res['removed_pairs'], 1)
            self.assertIsNone(lib.tags(aid))
            self.assertIsNotNone(lib.tags(bid))
            self.assertIsNone(usvc.get(aid))
            with self.assertRaises(LookupError):
                lib.remove(aid)


if __name__ == '__main__':
    unittest.main()
