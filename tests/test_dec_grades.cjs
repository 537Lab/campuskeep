'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {Host, fixture, scope} = require('./starfleet_frontend_harness.cjs');

const course = {...fixture.courses[0], scope, weighted_groups:true,
  assignment_groups:[{id:1, name:'Lab', weight:80},{id:2, name:'Quiz', weight:20}]};
const graded = (id, score, status={}, assessment={}) => ({...fixture.tasks[0], scope, kind:'canvas', key:'q'+id,
  canvas_status:{state:'graded', current:true, grade_visibility:'visible', raw:{score}, ...status},
  assessment:{assignment_group_id:id, points_possible:100, ...assessment}});

async function grades(tasks, overrides={}) {
  const h = new Host({state:{...fixture, courses:[{...course, ...overrides}], tasks}});
  h.location.hash = '#course?id='+encodeURIComponent(scope)+'&tab=grades';
  await h.settle();
  return h;
}

test('课程开关决定加权，真实零分计入，免交、待审核及不计总评不压低得分', async () => {
  const rows = [graded(1,100), graded(2,0)];
  const w = await grades(rows);
  assert.equal(w.$('.stat-tile strong').textContent,'80.0%');
  assert.match(w.$('[data-task=q2]').textContent, /0 \/ 100/);
  const p = await grades(rows,{weighted_groups:false});
  assert.equal(p.$('.stat-tile strong').textContent,'50.0%');
  assert.doesNotMatch(p.$('#content').textContent, /权重|占比/);
  for (const st of ['excused','submitted']) {
    const h = await grades([rows[0],graded(2,0,{state:st, grade_visibility:null})]);
    assert.equal(h.$('.stat-tile strong').textContent,'100.0%');
    assert.doesNotMatch(h.$('[data-task=q2]').textContent, /0 \/ 100/);
  }
  const omitted = await grades([rows[0],graded(2,0,{}, {omit_from_final_grade:true})]);
  assert.equal(omitted.$('.stat-tile strong').textContent,'100.0%');
  assert.match(omitted.$('[data-task=q2]').textContent,/不计总评/);
});

test('权重缺失、同步失败、索引落后和剔分规则均保留明细，暂停估算', async () => {
  for (const [opts,flags] of [
    [{weighted_groups:null}], [{assignment_groups:course.assignment_groups.slice(0,1)}],
    [{assignment_groups:course.assignment_groups.map(g=>({...g,weight:0}))}],
    [{sync_result:{grading_warning:'无法读取评分分组'}}], [{},{index_current:false}],
    [{assignment_groups:[{...course.assignment_groups[0],rules:{drop_lowest:1}},course.assignment_groups[1]]}],
  ]) {
    const h = await grades([graded(1,100),{...graded(2,0),...flags}],opts);
    assert.equal(h.$('.stat-tile strong').textContent,'—');
    assert.match(h.$('.grade-note').textContent,/分组|权重|计分|索引/);
    assert.match(h.$('[data-task=q2]').textContent,/0 \/ 100/);
  }
});
test('离线窗口中的旧分到期后仅作记录，同步恢复后重新纳入估算', async () => {
  const h = await grades([graded(1,100),graded(2,0,{current_until:1})]);
  assert.equal(h.$('.stat-tile strong').textContent,'100.0%');
  assert.match(h.$('[data-task=q2]').textContent,/上次.*0 \/ 100/);
  h.state.tasks[1] = graded(2,0);
  await h.window.CK.refresh();
  await h.settle();
  assert.equal(h.$('.stat-tile strong').textContent,'80.0%');
  assert.doesNotMatch(h.$('[data-task=q2]').textContent,/上次/);
});
