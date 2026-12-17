import unittest
from app.reference_av.reference_av_alignment import align, transcript_intervals

class AlignmentTests(unittest.TestCase):
    def test_many_to_many_half_open(self):
        shots=[dict(shot_id='S1',start_ms=0,end_ms=2000),dict(shot_id='S2',start_ms=2000,end_ms=4000)]
        segs=[dict(segment_id='T1',start_ms=1000,end_ms=3000),dict(segment_id='T2',start_ms=3000,end_ms=4000),dict(segment_id='T3',start_ms=4000,end_ms=5000)]
        a=align(shots,segs)
        self.assertEqual([(r['shot_id'],r['segment_id'],r['duration_ms']) for r in a],[('S1','T1',1000),('S2','T1',1000),('S2','T2',1000)])
    def test_no_speech_missing_stale(self):
        self.assertEqual(transcript_intervals(None,4000)[1],'missing')
        self.assertEqual(transcript_intervals({'status':'no_speech'},4000)[1],'no_speech')
        self.assertEqual(transcript_intervals({'status':'no_speech'},4000,False)[1],'stale')
    def test_correction_and_invalid_boundaries(self):
        t={'status':'done','corrected_text':'全文修正','segments':[dict(seq=0,start=0,end=2,raw_text='原句'),dict(seq=1,start=2,end=9,raw_text='越界')]}
        rows,status,notes=transcript_intervals(t,4000)
        self.assertEqual(status,'partial'); self.assertEqual(rows[0]['text'],'原句');self.assertEqual(len(rows),1);self.assertEqual(len(notes),2)
        t['segments'][0]['corrected_text']='逐句修正'
        self.assertEqual(transcript_intervals(t,4000)[0][0]['text'],'逐句修正')

if __name__=='__main__': unittest.main()
