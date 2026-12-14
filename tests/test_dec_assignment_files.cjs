'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {Host, fixture} = require('./starfleet_frontend_harness.cjs');

const scope = 'course_1';
const task = {...fixture.tasks[0], key:'course_1/assignments/12', scope, title:'Assignment 2'};
const course = {scope, code:'DB', name:'数据库'};
const guide = {key:'guide', scope, name:'guide.pdf', status:'AVAILABLE'};

test('同课公告与原文附件优先显示一次，外站、跨课和路径片段不串入作业', async () => {
  const notices = [1,2,3,4,5,6].map(id => {
    const scope = id === 6 ? 'course_2' : 'course_1';
    const file = {...guide, key:'guide'+id, scope};
    return {key:scope+'/announcements/'+id, scope, kind:'announcements', title:'说明', local_files:{entries:[file]}};
  });
  notices[0].local_files.entries.push(guide);
  const text = '见公告https://canvas.invalid/courses/1/discussion_topics/1?view=all，另见 (/courses/1/announcements/2) '
    + 'https://other.invalid/courses/1/announcements/4 /courses/1/announcements/5/replies /courses/2/announcements/6';
  const t = {...task, text, related_announcements:[{key:notices[2].key}], local_files:{entries:[guide]}};
  const h = new Host({state:{...fixture, courses:[course], tasks:[t], activities:[...notices].reverse()}});
  h.location.hash = '#course?id=course_1';
  await h.settle();
  assert.deepEqual(h.document.querySelectorAll('.attach-chip').map(n=>n.dataset.file), ['guide','guide1','guide2']);
  await h.click('#content [data-task]');
  assert.deepEqual(h.document.querySelectorAll('#drawer-layer [data-news]').map(n=>n.dataset.news),
    notices.slice(0,3).map(n=>n.key));
  assert.deepEqual(h.document.querySelectorAll('#drawer-layer .file-name-btn').map(n=>n.dataset.file),
    ['guide','guide1','guide2','guide3']);
});

