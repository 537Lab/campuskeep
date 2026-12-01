'use strict';
// 仅提供逻辑沙箱：没有像素、可见性、截图或浏览器布局能力。
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert');

class Events {
  constructor() { this.listeners = new Map(); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.set(type, (this.listeners.get(type) || []).filter(x => x !== fn));
  }
  async dispatchEvent(event) {
    for (const fn of this.listeners.get(event.type) || []) await fn(event);
  }
}

function createHarness(file, state, timezone) {
  const source = fs.readFileSync(file, 'utf8');
  // 只替换唯一启动调用以导出闭包；分类、排序、卡片和页面渲染函数逐字执行。
  const marker = /  refresh\(\);\s*\}\)\(\);\s*$/;
  assert(marker.test(source), 'product startup seam must remain unique');
  const timers = new Map(), actions = [], errors = [];
  let nextTimer = 0, clock = Math.round(state.now * 1000);
  class Clock extends Date {
    constructor(...args) { super(...(args.length ? args : [clock])); }
    static now() { return clock; }
  }
  const document = new Events();
  document.querySelector = () => null;
  document.querySelectorAll = () => [];
  document.documentElement = {dataset: {}, style: {setProperty() {}}};
  document.visibilityState = 'visible';
  const sandbox = {
    document, Date: Clock, URL, URLSearchParams,
    location: {hash: '#due'}, navigator: {platform: 'logic-test'},
    localStorage: {getItem() { return null; }, setItem() {}},
    setTimeout(fn, delay) { const id = ++nextTimer; timers.set(id, {fn, delay}); return id; },
    setInterval(fn, delay) { const id = ++nextTimer; timers.set(id, {fn, delay}); return id; },
    clearTimeout(id) { timers.delete(id); }, clearInterval(id) { timers.delete(id); },
    fetch(...args) { actions.push(args); throw Error('sandbox transport forbidden'); },
    console: {log() {}, warn() {}, error(...args) { errors.push(args.map(String).join(' ')); }},
  };
  sandbox.window = new Events();
  sandbox.window.matchMedia = () => new Events();
  sandbox.window.document = document;
  const context = vm.createContext(sandbox, {codeGeneration: {strings: false, wasm: false}});
  const exports = `  globalThis.deadlineQA = {
    load(value) { S = value; },
    render() { return renderDuePage(); },
    classify(value) { return classifyTask(value); },
    tasks() { return S.tasks; },
    tab(value) { dueTab = value; },
    format(value) { return fmtDate(value); }
  };\n})();`;
  vm.runInContext(source.replace(marker, () => exports), context, {filename: file, timeout: 3000});
  context.inputState = JSON.parse(JSON.stringify(state));
  vm.runInContext('deadlineQA.load(inputState)', context, {timeout: 1000});
  function evaluate(expression) { return vm.runInContext(expression, context, {timeout: 3000}); }
  function read() {
    const html = evaluate('deadlineQA.render().html');
    // 从实际产品输出读取顺序，不在 harness 复制分组、过滤、排序算法。
    const afterList = html.split('<div id="due-list-region">')[1];
    assert(afterList !== undefined, 'actual product due list region required');
    const [region, additionalRaw = ''] = afterList.split('<div id="due-additional-region">');
    const parseSections = (chunk) => [...chunk.matchAll(/<section\b[^>]*aria-label="([^"]+)"[\s\S]*?<\/section>/g)].map(m => ({
      label: m[1], keys: [...m[0].matchAll(/class="due-card-main" data-task="([^"]+)"/g)].map(x => x[1]),
    }));
    const keys = [...region.matchAll(/class="due-card-main" data-task="([^"]+)"/g)].map(m => m[1]);
    const groups = parseSections(region);
    const additionalGroups = parseSections(additionalRaw);
    const additionalKeys = [...additionalRaw.matchAll(/class="due-card-main" data-task="([^"]+)"/g)].map(m => m[1]);
    return {keys, groups, additionalGroups, additionalKeys, html: region, timezone,
      classifications: JSON.parse(evaluate('JSON.stringify(Object.fromEntries(deadlineQA.tasks().map(t => [t.id, deadlineQA.classify(t)])))'))};
  }
  return {read, evaluate, actions, errors, advance(ms) { clock += ms; },
    dispose() { timers.clear(); }};
}
module.exports = {createHarness};
