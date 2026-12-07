import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from manual_labeler import Dataset, read_log, validate_annotation, record_path


class ManualLabelerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.splits = self.root/'raw_gh_logs/audit/splits'
        self.splits.mkdir(parents=True)
        self.output = self.root/'raw_gh_logs/annotations'
        self.output.mkdir()
        self.rows = []
        self.metadata = []
        self.raw = b'first\r\n\n' + b'line\n'*220 + b'error: wrong type\r\nlast\r'
        for run in (1,2):
            sid = f'owner/repo:{run}:1:{run+10}'
            path = self.root/f'raw_gh_logs/owner/repo/runs/{run}/attempts/1/failed_jobs/{run+10}/log.txt'
            path.parent.mkdir(parents=True)
            path.write_bytes(self.raw)
            row = dict(id=sid,repo='owner/repo',runId=run,runAttempt=1,jobId=run+10,jobName='build',headSha='a'*40,conclusion='failure',validationStatus='valid',rawPath=str(path.relative_to(self.root)),sha256=hashlib.sha256(self.raw).hexdigest(),lines=224)
            self.rows.append(row)
            self.metadata.append(dict(sampleId=sid, metadata={**{k:row[k] for k in ('repo','headSha','jobName','runAttempt','conclusion')}, 'logIntegrity':{'possibleTruncation':False}}))
        self.write_manifests()
        self.annotation = dict(cause='type',action='escalate',rootCause='Static type mismatch.',evidenceLines=[223])

    def write_manifests(self):
        for name,rows in [('manifest',self.rows),('teacher_metadata',self.metadata)]:
            (self.splits/f'train_{name}.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))

    def dataset(self, **kw):
        return Dataset(self.root,self.splits,'train',self.output,**kw)

    def test_physical_lines(self):
        lines=read_log(self.root,self.rows[0]); self.assertEqual(len(lines),224)
        self.assertEqual(lines[:2],['first','']);self.assertEqual(lines[-1],'last\r')

    def test_paging_search(self):
        d=self.dataset();sid=d.ids[0]
        self.assertEqual(d.page(sid,201)['lines'][-2],[223,'error: wrong type'])
        self.assertEqual(d.search(sid,'ERROR',1,'next')['hit'],223)
        self.assertEqual(d.search(sid,'error',224,'prev')['hit'],223)

    def test_save_resume_and_edit(self):
        d=self.dataset(); sid=d.ids[0]; r=d.save(sid,self.annotation,None)
        self.assertEqual(set(r['record']),{'schemaVersion','sampleId','annotation','createdAt','modelName','promptVersion','reviewStatus'})
        self.assertEqual(r['record']['reviewStatus'],'verified'); self.assertIsNone(r['record']['modelName']);self.assertIsNone(r['record']['promptVersion'])
        d=self.dataset(); self.assertEqual(d.existing(sid)[0],r['record'])
        with self.assertRaises(ValueError):d.save(sid,self.annotation,None)
        d.save(sid,{**self.annotation,'rootCause':None},r['revision'])
        self.assertIsNone(d.existing(sid)[0]['annotation']['rootCause'])

    def test_teacher_record_protected(self):
        d=self.dataset();sid=d.ids[0];p=record_path(self.output,sid)
        p.write_text(json.dumps(dict(sampleId=sid,modelName='teacher',promptVersion='v3',reviewStatus='unreviewed',annotation=self.annotation)))
        before=p.read_bytes();self.assertTrue(d.sample(sid)['locked']);self.assertIsNone(d.sample(sid)['record'])
        with self.assertRaises(ValueError):d.save(sid,self.annotation,d.existing(sid)[1])
        self.assertEqual(p.read_bytes(),before)

    def test_validation(self):
        d=self.dataset();sid=d.ids[0]
        for ev in ([1,1],[224,1],[0],[225],list(range(1,22)),[True]):
            with self.assertRaises(ValueError):d.save(sid,{**self.annotation,'evidenceLines':ev},None)
        with self.assertRaises(ValueError):d.save(sid,{**self.annotation,'cause':'infra','action':'retry'},None)
        with self.assertRaises(ValueError):d.save(sid,{**self.annotation,'cause':'lint','action':'local-fix'},None)
        d=self.dataset(first_triage=True);validate_annotation({**self.annotation,'cause':'infra','action':'retry'},224,d.metadata(sid))

    def test_hash_change_detected(self):
        d=self.dataset();sid=d.ids[0];d.lines(sid)
        (self.root/d.rows[sid]['rawPath']).write_bytes(b'changed\n')
        with self.assertRaises(ValueError):d.save(sid,self.annotation,None)

    def test_duplicate_run(self):
        self.rows[1]['runId']=self.rows[0]['runId'];self.write_manifests()
        with self.assertRaises(ValueError):self.dataset()

    def test_metadata_mismatch(self):
        self.metadata[0]['metadata']['jobName']='wrong';self.write_manifests()
        with self.assertRaises(ValueError):self.dataset()

if __name__=='__main__':unittest.main()
