'use strict';
// 零外依入口；任何检查失败均非零退出，没有放宽通过的环境开关。
const {scenario} = require('./starfleet_r4_theme_harness.cjs');
const args = process.argv.slice(2);
if (args.some(arg => arg !== '--mutate-no-stale-protection') || args.length > 1) {
  console.error('未知参数'); process.exitCode = 1;
} else {
  scenario(args.includes('--mutate-no-stale-protection')).then(receipt => {
    console.log(JSON.stringify(receipt));
    if (receipt.status !== 'PASS') process.exitCode = 1;
  }).catch(error => { console.error(error.stack || error); process.exitCode = 1; });
}

