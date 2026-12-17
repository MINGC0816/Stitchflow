"""Project direction constrains retrieval before any model or coverage fallback."""
import threading
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.production.production_media import display_metadata
from app.video.video_fast_planning import FastPlanning
from app.video.video_matching_policy import matching_asset_ids,first_person


class OrientationScopeTests(unittest.TestCase):
    def setUp(self):
        self.metadata={
            'portrait':dict(width=1080,height=1920),
            'landscape':dict(width=1920,height=1080),
            'square':dict(width=1080,height=1080),
            'rotated':dict(width=1920,height=1080,display_width=1080,display_height=1920),
        }
        self.production=SimpleNamespace(asset=lambda aid:dict(store_id='gaoxin',metadata=display_metadata(self.metadata[aid])))
        self.ids=list(self.metadata)

    def test_display_direction_includes_rotated_phone_and_excludes_square(self):
        self.assertEqual(matching_asset_ids(self.production,dict(aspect_ratio='9:16'),self.ids),['portrait','rotated'])
        self.assertEqual(matching_asset_ids(self.production,dict(aspect_ratio='16:9'),self.ids),['landscape'])

    def test_empty_direction_scope_requests_same_direction_material(self):
        with self.assertRaisesRegex(ValueError,'竖屏素材'):
            matching_asset_ids(self.production,dict(aspect_ratio='9:16'),['landscape','square'])

    def test_first_person_directory_is_blocked_for_every_store_and_separator(self):
        for store in ('高新店','经四路店','万象城店'):
            for separator in ('/','\\'):
                path=separator.join(['D:','实体店素材',store,'第一视角','桃子','11.23'])
                self.assertTrue(first_person(dict(metadata=dict(source_directory=path))))
        self.assertTrue(first_person(dict(category='第一视角')))
        self.assertFalse(first_person(dict(name='第一视角.mp4',description='第一视角',metadata=dict(source_directory='D:/实体店素材/高新店/店铺空镜素材'))))
        self.assertFalse(first_person(dict(source_directory='D:/素材/第一视角备份之外')))

    def test_matching_excludes_first_person_before_task_or_model_submission(self):
        original=self.production.asset
        self.production.asset=lambda aid:dict(original(aid),metadata=dict(original(aid)['metadata'],source_directory='D:/高新店/第一视角' if aid=='portrait' else 'D:/高新店/店铺空镜素材'))
        self.assertEqual(matching_asset_ids(self.production,dict(aspect_ratio='9:16'),self.ids),['rotated'])
        with self.assertRaisesRegex(ValueError,'已屏蔽第一视角'):
            matching_asset_ids(self.production,dict(aspect_ratio='9:16'),['portrait'])
        owner,db=self.owner();planner=object.__new__(FastPlanning);planner.owner=owner;planner.projects=owner.projects;planner.store=owner.store
        with self.assertRaisesRegex(ValueError,'已屏蔽第一视角'):
            planner.start('p',dict(request_id='first-person-only',expected_revision=1,asset_ids=['portrait']))
        owner.executor.submit.assert_not_called()

    def owner(self):
        project=dict(id='p',revision=1,store_id='gaoxin',template_id='customer_story',aspect_ratio='9:16',duration_ms=1000,shots=[],filled_count=0,slot_count=1)
        db=MagicMock();db.execute.return_value.fetchone.return_value=None
        owner=SimpleNamespace(projects=SimpleNamespace(get=lambda pid:project),raw=SimpleNamespace(production=self.production),
            store=SimpleNamespace(connect=lambda *args:nullcontext(db)),lock=threading.RLock(),active_plan=lambda pid:None,
            llm=SimpleNamespace(get=lambda:dict(has_api_key=True)),futures={},executor=MagicMock(),execute=MagicMock())
        return owner,db

    def test_fast_plan_persists_only_same_direction_ids_even_with_unfiltered_client(self):
        import json
        owner,db=self.owner();planner=object.__new__(FastPlanning)
        planner.owner=owner;planner.projects=owner.projects;planner.store=owner.store
        planner.start('p',dict(request_id='orientation-test',expected_revision=1,asset_ids=self.ids))
        inserts=[c.args for c in db.execute.call_args_list if c.args[0].startswith('INSERT')]
        inp=json.loads(inserts[0][1][5])
        self.assertEqual(inp['asset_ids'],['portrait','rotated'])
        self.assertEqual(inp['source_orientation'],'portrait')



if __name__=='__main__':unittest.main()
