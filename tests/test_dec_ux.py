"""Offline synthetic DOM regressions; CSS checks do not claim browser layout coverage."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DecemberUxTests(unittest.TestCase):
    def palette(self, scenario):
        script = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {Host, fixture} = require('./tests/starfleet_frontend_harness.cjs');
(async () => {
  const state = structuredClone(fixture);
  state.local_files = {entries: Array.from({length: 14}, (_, i) => ({
    key: 'missing-' + i, name: 'Lecture ' + i + '.pdf', status: 'MISSING'
  })).concat([{key: 'ready', name: 'Lecture ready.pdf', status: 'AVAILABLE'}])};
  state.activities = [{key: 'long-news', title: 'Announcement', text: 'x'.repeat(301) + 'needle'}];
  const h = new Host({state});
  try {
    await h.settle();
    // Supply browser APIs absent from the existing app.js-only DOM host.
    h.document.getElementById = id => h.document.querySelector('#' + id);
    Object.getPrototypeOf(h.document).scrollIntoView = function () { this.scrolledIntoView = true; };
    vm.runInContext(fs.readFileSync('src/web/command-palette.js', 'utf8'), h.context);
    const calls = [];
    h.window.CK.openNewTask = () => calls.push('new-task');
    h.window.CK.openFile = key => calls.push(key);
    const trigger = h.$('#cmdk-trigger');
    trigger.focus();
    h.window.CKCommandPalette.open();
    const dialog = h.$('#cmdk-dialog');
    const input = h.$('#cmdk-input');
    const Event = h.context.Event;
    const key = (target, value, extra = {}) => {
      const event = new Event('keydown', {bubbles: true, key: value, ...extra});
      target.dispatchEvent(event);
      return event;
    };
    const query = text => { input.value = text; input.dispatchEvent(new Event('input', {bubbles: true})); };
    const finish = async () => { h.clock.advance(10); await h.settle(); };
    SCENARIO
    assert.equal(h.errors.length, 0);
    assert.equal(h.forbidden.length, 0);
    console.log(JSON.stringify({externalRequests: h.forbidden.length, calls}));
  } finally { h.clock.timers.clear(); h.tasks.length = 0; }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
'''.replace('SCENARIO', scenario)
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node.js is required')
        with tempfile.TemporaryDirectory(prefix='dec-ux-home-') as home:
            env = {k: v for k, v in os.environ.items()
                   if k.upper() not in {'NODE_OPTIONS', 'NODE_PATH'}}
            env.update(HOME=home, XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home)
            result = subprocess.run([node, '-e', script], cwd=ROOT, env=env,
                                    capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)['externalRequests'], 0)

    def test_composition_keys_do_not_execute_or_dismiss(self):
        self.palette(r'''
    query('新建个人待办');
    for (const value of ['Enter', 'Escape', 'ArrowDown']) {
      const event = key(input, value, {isComposing: true});
      await finish();
      assert.equal(dialog.open, true, 'IME must keep the palette open');
      assert.equal(event.defaultPrevented, false, 'IME must own composition keys');
      assert.deepEqual(calls, []);
    }
    key(input, 'Enter', {keyCode: 229});
    await finish();
    assert.equal(dialog.open, true, 'legacy IME keyCode must not execute');
    assert.deepEqual(calls, []);
    key(input, 'Enter'); await finish();
    assert.deepEqual(calls, ['new-task']);
''')

    def test_focused_result_keeps_native_enter_and_arrow_behavior(self):
        self.palette(r'''
    const second = h.document.querySelectorAll('[data-cmdk-idx]').find(n => n.textContent.includes('新建个人待办'));
    second.focus();
    const arrow = key(second, 'ArrowDown');
    assert.equal(arrow.defaultPrevented, false);
    assert.equal(h.document.activeElement, second);
    const enter = key(second, 'Enter');
    assert.equal(enter.defaultPrevented, false, 'focused button owns Enter');
    // The DOM host does not synthesize native keyboard button clicks.
    if (!enter.defaultPrevented) second.click();
    await finish();
    assert.deepEqual(calls, ['new-task']);
    assert.equal(dialog.open, false);
    assert.equal(h.document.activeElement, trigger);
''')

    def test_ready_file_after_fourteen_missing_matches_is_searchable(self):
        self.palette(r'''
    query('lecture');
    const options = h.document.querySelectorAll('[data-cmdk-idx]');
    assert.equal(options.length, 14, 'retain the result limit');
    assert.ok(options[0].textContent.includes('Lecture ready.pdf'));
    key(input, 'Enter'); await finish();
    assert.deepEqual(calls, ['ready']);
''')

    def test_news_body_after_three_hundred_characters_is_searchable(self):
        self.palette(r'''
    query('needle');
    assert.ok(h.$('#cmdk-list').textContent.includes('Announcement'));
''')

    def test_combobox_announces_active_option_and_empty_results(self):
        self.palette(r'''
    assert.equal(input.getAttribute('role'), 'combobox');
    assert.equal(input.getAttribute('aria-controls'), 'cmdk-list');
    assert.ok(input.getAttribute('aria-label'));
    let selected = h.$('.cmdk-item.active');
    assert.equal(input.getAttribute('aria-activedescendant'), selected.id);
    key(input, 'ArrowDown');
    selected = h.$('.cmdk-item.active');
    assert.equal(input.getAttribute('aria-activedescendant'), selected.id);
    assert.equal(selected.getAttribute('aria-selected'), 'true');
    query('no-synthetic-match');
    assert.equal(input.getAttribute('aria-activedescendant'), null);
    assert.equal(h.document.querySelectorAll('[data-cmdk-idx]').length, 0);
    key(input, 'Enter'); await finish();
    assert.equal(dialog.open, true);
    query('<svg/onload=alert(1)>');
    assert.equal(h.document.querySelectorAll('#cmdk-list svg').length, 0);
''')

    def test_visible_close_button_restores_trigger_focus(self):
        self.palette(r'''
    const close = h.$('#cmdk-dialog [data-cmdk-close]');
    assert.equal(close.tagName, 'BUTTON');
    assert.ok(close.getAttribute('aria-label'));
    close.click(); await finish();
    assert.equal(dialog.open, false);
    assert.equal(h.document.activeElement, trigger);
''')

    def test_narrow_files_navigation_remains_displayed(self):
        css = (ROOT / 'src/web/app.css').read_text()
        narrow = css.split('@media (max-width: 900px) {', 1)[1].split('/* ====================', 1)[0]
        pane = re.search(r'\.folder-pane\s*\{([^}]+)\}', narrow).group(1)
        self.assertNotIn('display: none', pane, 'four category buttons otherwise disappear at <=900px')
        self.assertIn('max-height:', pane, 'keep the narrow directory tree bounded and scrollable')

    def test_search_focus_and_local_filter_are_keyboard_visible(self):
        css = (ROOT / 'src/web/app.css').read_text()
        for selector in ['.search-box input', '.cmdk-search-row input']:
            with self.subTest(selector=selector):
                block = re.search(re.escape(selector) + r'\s*\{([^}]+)\}', css).group(1)
                self.assertNotRegex(block, r'outline:\s*(none|0)', selector)
                self.assertIn('min-width: 0', block, 'input must shrink in a narrow flex row')

    def test_local_filter_has_a_keyboard_focus_stop(self):
        css = (ROOT / 'src/web/app.css').read_text()
        local_filter = re.search(r'#file-only-avail\[hidden\]\s*\{([^}]+)\}', css)
        self.assertIsNotNone(local_filter, 'hidden checkbox has no keyboard focus stop')
        self.assertRegex(local_filter.group(1), r'display:\s*inline-block\s*!important')

    def test_short_palette_has_a_bounded_scrollable_list(self):
        css = (ROOT / 'src/web/app.css').read_text()
        box = re.search(r'\.cmdk-box\s*\{([^}]+)\}', css)
        self.assertIsNotNone(box, '380px list plus header/footer is clipped by a 280px dialog at 320px height')
        self.assertIn('display: flex', box.group(1))
        self.assertIn('flex-direction: column', box.group(1))
        self.assertRegex(box.group(1), r'max-height:\s*calc\(100vh - 42px\)')
        listing = re.search(r'\.cmdk-list\s*\{([^}]+)\}', css).group(1)
        self.assertIn('min-height: 0', listing)
        self.assertIn('overflow-y: auto', listing)

    def test_dark_native_controls_and_timetable_use_defined_tokens(self):
        css = (ROOT / 'src/web/app.css').read_text()
        dark = re.search(r'html\[data-theme="dark"\]\s*\{([^}]+)\}', css).group(1)
        self.assertIn('color-scheme: dark', dark)

    def test_timetable_uses_defined_theme_tokens(self):
        css = (ROOT / 'src/web/app.css').read_text()
        definitions = set(re.findall(r'(--[\w-]+)\s*:', css))
        # These actual timetable/AI controls currently reference undeclared theme tokens.
        for token in re.findall(r'var\((--ck-(?:border|text|surface))\)', css):
            self.assertIn(token, definitions, 'invalid computed border/background/color')
        self.assertIn('var(--ck-card-bg)', re.search(r'\.tt-block\s*\{([^}]+)\}', css).group(1))


if __name__ == '__main__':
    unittest.main()
