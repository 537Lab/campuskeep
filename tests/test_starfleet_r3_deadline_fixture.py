"""截止夹具输入、真实投影与真实 app.js 的独立自检，无网络与真实数据。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import settings
from deadline_group_fixture import DeadlineGroupFixture, DEADLINE_ALIASES

ROOT = Path(__file__).resolve().parents[1]


class DeadlineFixtureTests(unittest.TestCase):
    def test_undated_inputs_projection_and_real_product_have_no_fallback(self):
        for mode in ('empty', 'boundary'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='ck-deadline-fixture-') as directory:
                config = {'canvas_url': 'https://canvas.invalid', 'timezone': 'Asia/Hong_Kong',
                          'data_root': directory, 'recordings_root': directory}
                with settings.override_config(config), patch('storage_location.default_channel_root', return_value=Path(directory)), patch.object(sys, 'argv', ['fixture', directory, mode]):
                    fixture = DeadlineGroupFixture(directory)
                    before = fixture.store.task_states()
                    state = fixture.state()
                    negatives = [t for t in fixture.base['tasks'] if t['id'] in
                                 ('no-date', 'null-date', 'missing-date', 'invalid-date')]
                    self.assertEqual(len(negatives), 1 if mode == 'empty' else 3)
                    for task in negatives:
                        for alias in DEADLINE_ALIASES:
                            expected = 'not-an-instant' if task['id'] == 'invalid-date' and alias == 'source_due_at' else None
                            self.assertEqual(task.get(alias), expected, (task['id'], alias))
                        projected = next(t for t in state['tasks'] if t['id'] == task['id'])
                        self.assertIsNone(projected['source_due'])
                        self.assertIn(projected['action_timing'], ('no_deadline', 'date_unknown'))
                    self.assertEqual(fixture.store.task_states(), before)
                    self.assertEqual(fixture.calls, [])
                    script = """const fs=require('node:fs'),assert=require('node:assert');
const {createHarness}=require('./tests/deadline_groups_dom_harness.cjs');
const state=JSON.parse(fs.readFileSync(0,'utf8'));
const h=createHarness('./src/web/app.js',state,'Asia/Hong_Kong');
const result=h.read();
// 无日期任务可以出现在 R4 专属分区，但绝不能混进确定日期分区。
const datedKeys=result.groups.filter(g=>['即将截止','已过截止未提交','截止未过','截止已过'].includes(g.label)).flatMap(g=>g.keys);
const allGroups=[...result.groups,...(result.additionalGroups||[])];
const allKeys=[...result.keys,...(result.additionalKeys||[])];
for(const t of state.tasks.filter(t=>['no-date','null-date','missing-date','invalid-date'].includes(t.id))){
 assert.strictEqual(result.classifications[t.id].dueMs,null,t.id);
 assert(!datedKeys.includes(t.key),t.id);
 const expectedSection=['no-date','null-date'].includes(t.id)?'未设日期':'待核对';
 const group=allGroups.find(g=>g.label===expectedSection);
 assert(group && group.keys.includes(t.key),t.id+' must remain discoverable in '+expectedSection);
 assert.strictEqual(allKeys.filter(key=>key===t.key).length,1,t.id+' must appear exactly once');
 assert.strictEqual(result.classifications[t.id].bucket,expectedSection==='未设日期'?'upcoming':'verify',t.id);
}
assert.strictEqual(h.errors.length,0);assert.strictEqual(h.actions.length,0);h.dispose();
"""
                    run = subprocess.run(['node', '-e', script], input=json.dumps(state), cwd=ROOT,
                                         capture_output=True, text=True, timeout=15)
                    self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == '__main__':
    unittest.main()
