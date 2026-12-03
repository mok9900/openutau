import json, pathlib, tempfile, unittest, wave
from pronunciation_audit import align, audit, risks, windows

def note(i,start,end,lyric='가',track=0,extension=False):
    return dict(id=str(i),track=track,start_ms=start,end_ms=end,tone=60,lyric=lyric,
                extension=extension,phones=[dict(mapped='a',duration_ms=30,error=False)])

class ReviewTests(unittest.TestCase):
    def test_align(self):
        self.assertEqual(align('가나다','가나다'),(0,['match']*3,0))
        self.assertEqual(align('가나다','가다')[1],['match','missing','match'])
        self.assertEqual(align('가나다','가마나마')[0],2)
    def test_risks(self):
        self.assertIn('short_coda',risks(note(1,0,83,'각')))
        self.assertNotIn('short_coda',risks(note(1,0,83,'가')))
        self.assertIn('short_under_100ms',risks(note(1,0,83,'가')))
    def test_all_notes_including_extension(self):
        notes=[note(1,0,83),note(2,83,166,'+',extension=True),note(3,1000,1100,'다')]
        groups=windows(notes)
        self.assertEqual([x['id'] for g in groups for x in g['notes']],['1','2','3'])
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);(p/'notes.json').write_text(json.dumps(notes),encoding='utf-8')
            with wave.open(str(p/'test.wav'),'wb') as w:
                w.setparams((1,2,16000,0,'NONE','not compressed'));w.writeframes(b'\0'*64000)
            result=audit(p/'notes.json',p/'test.wav',p/'report',skip_asr=True)
            self.assertEqual(result['covered_notes'],3)
            self.assertEqual(result['human_verified'],0)
            self.assertFalse(result['final_approved'])
            self.assertFalse(result['reference_match'])
if __name__=='__main__':unittest.main()
