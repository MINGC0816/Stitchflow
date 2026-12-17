"""Real local Qwen vectors + configured LLM filter on an isolated stage2 reference corpus."""
import argparse
import json
from pathlib import Path

import numpy as np
from app.paths import PROJECT_ROOT
from app.reference_av.reference_av_service import ReferenceAVService
from app.reference_av.reference_retrieval_v2 import ReferenceRetrieval
from app.shared.embedding_v2 import EmbeddingSettings
from app.shared.llm_settings import LLMSettings


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,required=True,help='Prepared isolated corpus with collections/reference DBs and manual queries')
    parser.add_argument('--positive-control',type=Path,help='Explicitly labeled same-reference visual control, separate from Raw queries')
    args=parser.parse_args();root=args.data_dir.resolve()
    queries=json.loads((root/'manual-queries.json').read_text(encoding='utf8'))
    source_settings=EmbeddingSettings(PROJECT_ROOT/'data/video_match_v2_settings.db').get(include_key=True)
    source_settings.pop('revision');settings=EmbeddingSettings(root/'video_match_v2_settings.db');settings.save(source_settings)
    reference=ReferenceAVService(root,LLMSettings(root/'collections.db'));service=ReferenceRetrieval(reference,root,settings=settings)
    try:
        single=service.client.embed(['店员举起衣架上的服装展示。'])
        batch=service.client.embed(['店员举起衣架上的服装展示。','双手在桌面整理服装包装袋。'])
        if single.shape[1]!=batch.shape[1] or not np.isfinite(batch).all():raise ValueError('真实Embedding单条/批量验证失败')
        docs=service.current_documents()
        if not docs:raise ValueError('试点没有有效阶段2案例，不可用模拟案例替代')
        build=service.build_reference_index();reuse=service.build_reference_index()
        result=service.search_reference_experiences(queries,reference.llm.get())
        summary=dict(status='done',model=settings.get()['model'],dimension=batch.shape[1],document_count=len(docs),query_count=len(queries),
                     embedding_test=dict(single_shape=list(single.shape),batch_shape=list(batch.shape),norms=np.linalg.norm(batch,axis=1).tolist(),
                                         single_batch_cosine=float(single[0]@batch[0])),
                     build=build,reused_build=reuse,matches=result['matches'],experience_count=len(result['experiences']),
                     retrieval_request_id=result['retrieval_trace']['request_id'])
        if args.positive_control:
            control=json.loads(args.positive_control.read_text(encoding='utf8'))
            positive=service.search_reference_experiences(control,reference.llm.get())
            summary['positive_reference_control']=dict(matches=positive['matches'],experience_count=len(positive['experiences']),request_id=positive['retrieval_trace']['request_id'])
            (root/'positive-control-result.json').write_text(json.dumps(positive,ensure_ascii=False,indent=2),encoding='utf8')
        (root/'retrieval-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        (root/'stage03-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps(summary,ensure_ascii=False))
    finally:service.close();reference.close()

if __name__=='__main__':main()
