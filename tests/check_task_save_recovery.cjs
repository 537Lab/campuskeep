'use strict';
// 纯 Node 标准库启动器：运行真实产品脚本的 VM 场景，不启动浏览器。
const assert = require('node:assert/strict');
const {run: runScenario} = require('./starfleet_r3_draft_harness.cjs');
const scenarios = ['focus', 'settings', 'plan', 'save'];
const migration = [
  {legacy: 'lost-reply-new-input-and-undo', status: 'PARTIAL_BLOCKED_BY_PRODUCT', mapped_to: 'save', note: 'VM 实际提交覆盖前置失败保留；现行产品未实现回执对账与安全 Undo，此项不能计通过。'},
  {legacy: 'lookup-failure-unknown-and-explicit-recheck', status: 'NOT_APPLICABLE_RETIRED_PROTOCOL_ENTRY', mapped_to: 'save', note: '旧入口依赖已退役 Astra/Playwright UI；当前产品无 task_save_status 回执处理器。'},
  {legacy: 'mismatched-key-receipt-rejected', status: 'NOT_APPLICABLE_RETIRED_PROTOCOL_ENTRY', mapped_to: 'save', note: '当前产品无保存回执查询协议；不伪造其旧 UI 行为。'},
  {legacy: 'mismatched-operation_id-receipt-rejected', status: 'NOT_APPLICABLE_RETIRED_PROTOCOL_ENTRY', mapped_to: 'save', note: '当前产品无保存回执查询协议；不伪造其旧 UI 行为。'},
  {legacy: 'explicit-cas-rejection', status: 'PARTIAL_BLOCKED_BY_PRODUCT', mapped_to: 'save', note: '当前产品 POST 经受控 503 失败；409 冲突处理不在当前产品保存处理器内。'},
  {legacy: 'derived-export-warning-is-still-committed', status: 'NOT_APPLICABLE_RETIRED_ENTRY', mapped_to: null, note: '旧 Astra 专用派生导出状态不属于当前 task 表单协议；不计通过。'},
  {legacy: 'explicit-retry-reuses-captured-operation', status: 'PARTIAL_BLOCKED_BY_PRODUCT', mapped_to: 'save', note: '当前已验证失败后编辑并显式重新提交成功、权威读回及新 VM 恢复；不证明复用原 operation_id 的回执对账协议。'},
  {legacy: 'historical-receipt-does-not-confirm-later-plan', status: 'NOT_APPLICABLE_RETIRED_PROTOCOL_ENTRY', mapped_to: 'save', note: '当前产品无保存回执查询协议。'},
  {legacy: 'legacy-quick-save-held-reply-and-recovery', status: 'NOT_APPLICABLE_RETIRED_LEGACY_UI', mapped_to: null, note: '旧 Astra 快速勾选 UI 已退役；当前只执行当前表单行为，不伪造旧界面。'},
];
async function main() {
  const results = [];
  for (const scenario of scenarios) {
    const receipt = await runScenario(scenario, {emit: false});
    assert.equal(receipt.scenario, scenario, '回执必须绑定实际执行场景');
    assert.ok(Array.isArray(receipt.checks) && receipt.checks.length > 0, '拒绝空检查回执');
    assert.ok(receipt.checks.every(check => typeof check.name === 'string' && typeof check.pass === 'boolean'), '拒绝不合格检查回执');
    results.push({scenario, exit: receipt.status === 'PASS' ? 0 : 1, receipt, stderr: ''});
  }
  const report = {
    status: results.every(x => x.exit === 0 && x.receipt.status === 'PASS' && x.receipt.checks.every(check => check.pass === true)) ? 'PASS' : 'FAIL',
    engine: 'node:vm/full-app.js', scenarios: results.map(x => ({scenario: x.scenario, status: x.receipt.status, checks: x.receipt.checks.length})),
    migration, save_fault: results.find(x => x.scenario === 'save')?.receipt,
    product_finding: results.find(x => x.scenario === 'save')?.receipt.status === 'FAIL'
      ? {severity: 'P1', source: 'src/web/app.js: task-edit submit / saveTaskPatch',
        failed_checks: results.find(x => x.scenario === 'save').receipt.checks.filter(check => !check.pass),
        reproduction: '实际执行提交前 503 → 继续中文编辑 → 显式重试 → 成功读回 → 关闭重开及新 VM 恢复；只以 failed_checks 指明实际失败阶段，不沿用旧故障结论。'} : null,
    scope: 'Node 内置模块及真实当前 app.js 产品脚本；传输/后端为合成协议桩，不证明真实后端事务、原生输入法或双端安装包。',
  };
  console.log(JSON.stringify(report));
  if (report.status !== 'PASS') process.exitCode = 1;
}
main().catch(error => { console.error(error.stack || error); process.exitCode = 1; });
