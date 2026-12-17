"""Build an explicit source-only overlay ZIP, preserving repository paths."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[2]
FILES=[
    'app/server.py','app/shared/visual_model.py','app/shared/visual_knowledge.py','app/shared/visual_knowledge_migration.py',
    'app/production/production_visual.py','app/production/production_store.py','app/production/production_service.py','app/production/production_api.py',
    'app/reference_av/reference_av_retrieval.py','app/reference_av/reference_av_media.py',
    'app/reference_av/reference_av_learning.py','app/reference_av/reference_av_visual.py','app/reference_av/reference_av_store.py','app/reference_av/reference_av_service.py',
    'app/video/video_visual_planning.py','app/video/video_project_api.py','app/video/video_project_store.py','app/video/video_export.py',
    'frontend/js/video_projects.js','frontend/js/production.js','frontend/js/reference_av.js','frontend/css/video_projects.css','frontend/css/production.css','frontend/pages/production.html','frontend/pages/reference_av.html',
    'tests/test_video_fast_planning.py','tests/test_production_assets.py','tests/test_reference_av_stage08.py','tests/test_reference_av_visual.py','tests/test_visual_knowledge.py',
    'scripts/maintenance/package_visual_stage09.py',
    'docs/VIDEO_CREATION_STAGE09_DESIGN.md','docs/VIDEO_CREATION_STAGE09.md','docs/VIDEO_CREATION_STAGE09_ACCEPTANCE.md','docs/visual-planning-api.http']


def main():
    output=ROOT/'archives'/'stage09_visual_planning.zip'
    output.parent.mkdir(exist_ok=True)
    for name in FILES:
        if not (ROOT/name).is_file():raise FileNotFoundError(name)
    with ZipFile(output,'w',ZIP_DEFLATED) as archive:
        for name in FILES:archive.write(ROOT/name,name)
    with ZipFile(output) as archive:
        if sorted(archive.namelist())!=sorted(FILES) or archive.testzip() is not None:
            raise ValueError('更新包校验失败')
    print(json.dumps(dict(path=str(output),files=len(FILES),sha256=hashlib.sha256(output.read_bytes()).hexdigest())))


if __name__=='__main__':main()
