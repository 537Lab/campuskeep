'use strict';
// 当前产品的焦点/草稿回归由纯 Node VM 宿主执行；不是原生键盘验收。
const {run} = require('./starfleet_r3_draft_harness.cjs');
if (require.main === module) run('focus').catch(error => { console.error(error.stack || error); process.exitCode = 1; });