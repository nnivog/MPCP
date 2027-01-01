// Renders every screen of index.html in a minimal DOM, from the real API
// payloads that `python tools/render_fixture.py` dumps. The page is a single
// 7,000-line script with no other test, so this is what catches an undefined
// variable or an "undefined%" after a screen is rewritten.
//
//     python tools/render_fixture.py && node tools/render_check.mjs
//
// It asserts only that each screen renders and that no figure comes out as
// undefined, NaN or [object Object]; the values themselves are asserted by
// tests/test_phase2.py against the endpoints. It then prints the percentages
// each screen shows, so one entity's figure can be compared across screens —
// the Phase 2b gate.
import fs from 'node:fs'
import path from 'node:path'
import vm from 'node:vm'

const ROOT = path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'))
const html = fs.readFileSync(path.join(ROOT, '..', 'index.html'), 'utf8')
const fxPath = path.join(ROOT, '.render_fixture.json')
if (!fs.existsSync(fxPath)) {
  console.error('No fixture. Run: python tools/render_fixture.py')
  process.exit(2)
}
const fx = JSON.parse(fs.readFileSync(fxPath, 'utf8'))
const code = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n;\n')

const written = []
function el(id = '') {
  return {
    id, tagName: 'DIV', value: '', placeholder: '', textContent: '', checked: false,
    dataset: {}, style: { cssText: '' }, options: [], files: [], children: [],
    classList: { add() {}, remove() {}, toggle() { return false }, contains() { return false } },
    get innerHTML() { return this._h || '' },
    set innerHTML(v) { this._h = String(v); written.push(String(v)) },
    appendChild() {}, removeChild() {}, remove() {}, setAttribute() {},
    getAttribute() { return null }, addEventListener() {}, scrollIntoView() {},
    focus() {}, click() {}, insertAdjacentHTML() {}, getContext() { return {} },
    querySelector() { return el() }, querySelectorAll() { return [] }, closest() { return el() },
  }
}
const sandbox = {
  console, setTimeout, clearTimeout, URLSearchParams, Date, Math, JSON, Intl, Promise,
  Object, Array, String, Number, Boolean, Set, Map, parseInt, parseFloat, isNaN,
  encodeURIComponent, decodeURIComponent,
  requestAnimationFrame: cb => cb(),
  document: {
    getElementById: id => el(id), querySelector: s => el(s), querySelectorAll: () => [],
    createElement: t => el(t), addEventListener() {},
    body: el('body'), head: el('head'), documentElement: el('html'),
  },
  // the accessibility pass watches the DOM to link labels to controls it did not
  // write; the stub records the observer and never fires it, which is what a page
  // that builds its markup up front needs.
  MutationObserver: class { observe() {} disconnect() {} takeRecords() { return [] } },
  Chart: class { constructor() { this.destroy = () => {} } static register() {} },
  TomSelect: class {},
  localStorage: { getItem: () => null, setItem() {} },
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  navigator: {}, location: { href: '', pathname: '/' }, FormData: class { append() {} },
  addEventListener() {},
}
sandbox.window = sandbox
sandbox.globalThis = sandbox
vm.createContext(sandbox)
vm.runInContext(code, sandbox, { filename: 'index.html' })

// `const S` is lexical, so it is not a property of the sandbox global
const run = expr => vm.runInContext(expr, sandbox)
Object.assign(run('S'), {
  employees: fx.employees, mps: fx.mps, cps: fx.cps, roles: fx.roles, perf: fx.perf,
  cache: fx.cache, locations: fx.locations, cascade: fx.cascade, sectors: fx.sectors,
  dashLayouts: fx.dashLayouts, figures: fx.figures, authUser: fx.authUser,
  currentFY: fx.currentFY, photos: {}, empLevels: [{ value: '1', label: 'HOD' }],
})
sandbox.__tree = fx.tree.tree || fx.tree
sandbox.__eid = fx.employees.find(e => e.emp_code === 'A-002').id

const screens = [
  // renderDashboard is the wrapped one: it picks a layout and adds the
  // provisional-scores banner. The stub DOM cannot prove the banner appears, only
  // that the path runs; the banner's own logic is server-side and tested there.
  ['renderDashboard', 'renderDashboard()'],
  ['renderDefaultDashboard', 'renderDefaultDashboard()'],
  ['renderOverviewReport', 'renderOverviewReport()'],
  ['renderYoYReport', 'renderYoYReport()'],
  ['renderEmpReport', 'renderEmpReport()'],
  ['renderMPCPReport', 'renderMPCPReport()'],
  ['renderMPs', 'renderMPs()'],
  ['renderCPs', 'renderCPs()'],
  ['renderPerfData', 'renderPerfData()'],
  ['renderCacheManager', 'renderCacheManager()'],
  ['renderSectors', 'renderSectors()'],
  ['renderLocations', 'renderLocations()'],
  ['renderTreeNodes', 'renderTreeNodes(__tree, 0)'],
  ['openProfile', 'openProfile(__eid)'],
  // renderReview() fetches, so what is checked here is the part that formats the
  // rows: a failure waiting on a reviewer, with the actions the server allowed.
  ['wfTable', `wfTable([{id:'p1', bs_month:'Shrawan', fy:'2083-84', emp_code:'A-002',
     emp_name:'Staff A', cp_ref:'A-CP-1', cp_title:'Demo checking point', target_val:95,
     unit:'%', actual_val:60, score_pct:63.16, status:'NC', wf_state:'under_review',
     wf_actor:'Head A', wf_at:'2026-12-30T09:15:00', wf_reason:'the memo says 70',
     age_days:9, actions:['approve','reject']}], true, 'nothing')`],
]
const BROKEN = /undefined%|NaN|\[object Object\]|>undefined</
let bad = 0
const shown = []
for (const [name, expr] of screens) {
  written.length = 0
  try {
    const out = run(expr)
    const text = (typeof out === 'string' ? out : '') + written.join('')
    const hit = text.match(BROKEN)
    if (hit) {
      bad++
      console.log(`BAD  ${name}: ...${text.slice(Math.max(0, hit.index - 50), hit.index + 30)}...`)
    } else {
      console.log(`ok   ${name} (${text.length} chars)`)
      shown.push([name, text])
    }
  } catch (e) {
    bad++
    console.log(`FAIL ${name}: ${e.message}`)
  }
}
console.log('\nFigures each screen shows (the same entity must read the same everywhere):')
for (const [name, text] of shown) {
  const pcts = [...new Set([...text.matchAll(/([0-9]+(?:\.[0-9]+)?)%/g)].map(m => m[1]))]
  const subs = [...new Set([...text.matchAll(/([0-9,]+\/[0-9,]+ submitted)/g)].map(m => m[1]))]
  console.log(`  ${name.padEnd(24)} ${pcts.join(' ')}   ${subs.join(' ')}`)
}
process.exit(bad ? 1 : 0)
