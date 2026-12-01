// 当前计划草稿回归：实际 app.js 在 Node VM 中执行，合成 GET/POST 闸门。
const {run} = require('./starfleet_r3_draft_harness.cjs');
if (require.main === module) run('plan').catch(error => { console.error(error.stack || error); process.exitCode = 1; });
