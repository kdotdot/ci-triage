import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import label_verifier as lv


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.raw = self.root / 'raw_gh_logs'
        self.splits = self.raw / 'audit' / 'splits'
        self.splits.mkdir(parents=True)
        self.output = self.raw / 'annotations'
        self.output.mkdir()
        self.rows = {}
        self.records = {}
        self.original = dict(cause='lint', action='local-fix', rootCause='Formatting violation.', evidenceLines=[3])
        for i in range(1, 5):
            repo = 'example/app'
            sid = f'{repo}:{i}:1:{i}'
            path = self.raw / repo / f'{i}.txt'
            path.parent.mkdir(parents=True, exist_ok=True)
            raw = b'first\r\nprogress 1\rprogress 2\nerror: formatting\n'
            path.write_bytes(raw)
            self.rows[sid] = dict(id=sid, repo=repo, runId=i, runAttempt=1, jobId=i,
                                  headSha='a'*40, jobName='CI', conclusion='failure',
                                  validationStatus='valid', rawPath=str(path.relative_to(self.root)),
                                  sha256=lv.digest(raw), lines=3)
            if i != 4:
                rec = dict(schemaVersion='1.0', sampleId=sid, annotation=copy.deepcopy(self.original),
                           createdAt='2026-12-01T10:00:00Z', modelName='openai/gpt-6-luna',
                           promptVersion='v4', reviewStatus='unreviewed')
                if i == 2:
                    rec.update(modelName=None, promptVersion=None, reviewStatus='verified')
                if i == 3:
                    rec['reviewStatus'] = 'corrected'  # historical review, no baseline
                self.records[sid] = rec
                lv.atomic_save(lv.record_path(self.output, sid), rec)
        self.sid = 'example/app:1:1:1'
        for name, rows in [('train_manifest.jsonl', self.rows.values()), ('train_teacher_metadata.jsonl',
                (dict(sampleId=sid, metadata={k:r[k] for k in ('repo','headSha','jobName','runAttempt','conclusion')}) for sid,r in self.rows.items()))]:
            (self.splits/name).write_text(''.join(json.dumps(r)+'\n' for r in rows))
        self.dataset = self.load()

    def load(self):
        return lv.Dataset(self.root, self.splits, 'train', self.output)

    def save(self, annotation=None, reject=False):
        sample = self.dataset.sample(self.sid)
        return self.dataset.save(self.sid, annotation if annotation is not None else self.original, sample['revision'], reject)

    def test_listing_excludes_manual_and_unannotated(self):
        records = {r['id']: r for r in self.dataset.listing()}
        self.assertEqual(set(records), {self.sid, 'example/app:3:1:3'})
        self.assertTrue(records['example/app:3:1:3']['locked'])
        self.assertEqual(records[self.sid]['state'], 'unreviewed')

    def test_verify_preserves_provenance(self):
        rec = self.save()['record']
        self.assertEqual(rec, dict(self.records[self.sid], reviewStatus='verified'))
        self.assertEqual(self.dataset.sample(self.sid)['original'], self.records[self.sid])
        self.assertEqual(self.load().sample(self.sid)['record'], rec)

    def test_correction_and_restore(self):
        changed = dict(self.original, rootCause='Corrected diagnosis.', evidenceLines=[2,3])
        self.assertEqual(self.save(changed)['record']['reviewStatus'], 'corrected')
        self.dataset = self.load()
        self.assertEqual(self.save(changed)['record']['reviewStatus'], 'corrected')
        self.assertEqual(self.save()['record']['reviewStatus'], 'verified')
        self.assertEqual(self.dataset.sample(self.sid)['original'], self.records[self.sid])

    def test_reject_does_not_save_form_edits(self):
        rec = self.save({'invalid':True}, reject=True)['record']
        self.assertEqual(rec, dict(self.records[self.sid], reviewStatus='rejected'))
        self.assertEqual(self.save()['record']['reviewStatus'], 'verified')

    def test_invalid_action_and_evidence_rejected(self):
        for annotation in (dict(self.original, action='retry'), dict(self.original, evidenceLines=[4]), dict(self.original, evidenceLines=[3,3])):
            with self.assertRaises(ValueError):
                self.save(annotation)
        self.assertEqual(self.dataset.sample(self.sid)['record'], self.records[self.sid])
        self.assertFalse(self.dataset.backup_dir.exists())

    def test_policy_matrix(self):
        for cause in lv.CAUSES:
            for action in lv.ACTIONS:
                allowed = action in ('escalate','needs-human') or action=='retry' and cause in ('flaky','infra') or action=='local-fix' and cause=='lint'
                ann = dict(self.original, cause=cause, action=action)
                if allowed:
                    lv.validate_annotation(ann, 3, {})
                else:
                    with self.assertRaises(ValueError):
                        lv.validate_annotation(ann, 3, {})

    def test_stale_revision(self):
        revision = self.dataset.sample(self.sid)['revision']
        self.save()
        with self.assertRaises(ValueError):
            self.dataset.save(self.sid, self.original, revision)

    def test_manual_and_old_review_protected(self):
        for i in (2,3,4):
            sid = f'example/app:{i}:1:{i}'
            with self.assertRaises(ValueError):
                self.dataset.save(sid, self.original, None)
            if i != 4:
                self.assertEqual(json.loads(lv.record_path(self.output,sid).read_text()), self.records[sid])

    def test_log_sha_rechecked_before_save(self):
        sample = self.dataset.sample(self.sid)
        (self.root / self.rows[self.sid]['rawPath']).write_bytes(b'changed\n')
        with self.assertRaises(ValueError):
            self.dataset.save(self.sid, self.original, sample['revision'])

    def test_physical_line_numbers_and_search(self):
        self.assertEqual(self.dataset.page(self.sid, 1)['lines'], [[1,'first'],[2,'progress 1\rprogress 2'],[3,'error: formatting']])
        self.assertEqual(self.dataset.search(self.sid,'formatting',1,'next'), {'hit':3})

    def test_open_log_uses_validated_path(self):
        with patch.object(lv.sys, 'platform', 'linux'), patch.object(lv.subprocess, 'Popen') as popen:
            self.dataset.open_original_log(self.sid)
            self.assertEqual(popen.call_args.args[0], ['xdg-open', str(self.root / self.rows[self.sid]['rawPath'])])

    def test_original_survives_multiple_corrections(self):
        self.save(dict(self.original, rootCause='First correction'))
        path = lv.record_path(self.dataset.backup_dir, self.sid)
        before = path.read_bytes()
        self.save(dict(self.original, rootCause='Second correction'))
        self.assertEqual(path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
