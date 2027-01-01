/**
 * runboard — the declaration. One row per run: its number, where it came from
 * (a DAQ, nptool_runner, or written by hand), when, a short note and its files.
 * The columns a source fills, the user's own classifications (good/bad run …)
 * and the pipeline's task columns come next (note "logbook 개편 계획").
 */
import './strings.js'
import { tr } from 'lilak-ui/i18n.jsx'
import { portalUser } from 'racklist'
import { FlowLink, inFlow, PipeCell, PipeHead, PipeInfo, PipeLogs, taskAt } from './pipe.jsx'
import { ColumnValues, TYPES, userCols, xType } from './cols.jsx'
import { ServerEdit, first, fromOptions, onTab, sourcesType, srcAt, srcKey, srcList, srcOptions } from './src.jsx'
import { FromEdit, NpProjects, SrcDo, SrcGroup, SrcLast, SrcNow, SrcState, SrcWhere, npType, srcCount } from './sources.jsx'

const pad = (n) => String(n).padStart(2, '0')
const today = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
const stamp = (r) => `${r.date || ''} ${r.time || ''}`
const runNo = (v) => {
  const m = String(v || '').match(/\d+/)
  return m ? Number(m[0]) : null
}
const dur = (s) => (s === '' || s == null ? '' : s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s`
  : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`)
const bytes = (n) => (!n ? '' : n < 1e6 ? `${Math.round(n / 1e3)} kB` : n < 1e9 ? `${Math.round(n / 1e6)} MB`
  : `${(n / 1e9).toFixed(1)} GB`)
// ponytail: a fixed number of task columns (racklist's columns are declared, not read from the document);
// raise SLOTS if a pipeline grows past it.
const SLOTS = 8
// As wide as its buttons (run view info; scope has one), or its name where that is longer: drawn in pipe.jsx, .rb-chip.
const pipeW = (t) => { const n = 7.7 * (t?.name || '').length; return Math.ceil(t?.kind === 'scope' ? Math.max(68, n + 26) : Math.max(176, n + 60)) }
const pipeCols = Array.from({ length: SLOTS }, (_, i) => ({
  k: `pipe${i}`, label: `${tr('rb_task')} ${i + 1}`, edit: false, search: false,
  get: (r, c) => r.pipe?.[taskAt(c?.doc, i)?.id]?.state || '',
  cell: (r, c) => <PipeCell r={r} ctx={c} i={i} />,
  // On a source's tab, the tasks for that source (and those for every one).
  col: { w: ({ doc }) => pipeW(taskAt(doc, i)), min: 60, cls: 'rb-pipe', when: (tab, { doc }) => { const t = taskAt(doc, i); return !!t && onTab(t, srcOf(tab, doc)) }, label: ({ doc }) => taskAt(doc, i)?.name || '', id: ({ doc }) => taskAt(doc, i)?.id,
    head: (h) => <PipeHead i={i} h={h} /> },
}))
/** The runs in a tab per source, and the ones of none of them in a last tab, there only while there are
 *  such runs (none is ever out of sight). No source: undefined, one tab with every run. */
export function sourceTabs(doc) {
  const list = srcList(doc)
  if (!list.length) return undefined
  const keys = new Set(list.map(srcKey))
  const rest = doc ? (doc.runs || []).some((r) => !keys.has(srcAt(r))) : first.rest
  return [
    ...list.map((s) => ({ src: srcKey(s), label: s.name, seed: { source: srcKey(s) }, keep: (r) => srcAt(r) === srcKey(s) })),
    ...(rest ? [{ src: '', label: tr('rb_src_rest'), seed: { source: 'manual' }, keep: (r) => !keys.has(srcAt(r)) }] : []),
  ].map((t, i) => ({ ...t, id: i ? `runs:${t.src || 'rest'}` : 'runs' }))
}
const srcOf = (tab, doc) => sourceTabs(doc)?.find((t) => t.id === tab?.id)?.src
const COLOURED = { color: '#2563eb', fields: null }   // fields: filled in below, from the declared columns

const def = {
  name: 'runboard', title: tr('rb_title'), unit: tr('rb_unit'), key: 'rb',
  item: {
    key: 'runs', noun: tr('rb_noun'), allLabel: tr('rb_tab_runs'), tabId: 'runs', tabs: sourceTabs,
    label: (r) => (r.run ? `${tr('rb_noun')} ${r.run}` : tr('rb_noun')),
    order: { k: 'run', dir: -1 },
    tie: () => (a, b) => stamp(b).localeCompare(stamp(a)),
    findHint: tr('rb_find_hint'),
    // In the editor, the fields that are columns of the table wear a colour: the person's own
    // columns (x) and the task columns (their account, with their buttons) as well.
    applies: () => COLOURED,
    check: (r) => (String(r.run || '').trim() ? '' : tr('rb_need_run')),
    // A run written by hand is stamped when first saved, unless filled in.
    fill: (r) => {
      const now = new Date()
      return {
        ...r,
        run: String(r.run || '').trim(),
        source: r.source || 'manual',
        date: r.date || today(now),
        time: r.time || `${pad(now.getHours())}:${pad(now.getMinutes())}`,
        author: r.author || portalUser()?.email || '',
      }
    },
    fields: [
      { k: 'run', label: tr('rb_f_run'), type: 'text', required: true, mono: true, width: 120,
        col: { w: 64, min: 44 }, sort: runNo, tone: 'ink' },
      { k: 'source', label: tr('rb_f_source'), type: 'select', options: srcOptions,
        default: 'manual', col: { w: 90, min: 60, drop: 900, when: (tab, { doc }) => !srcOf(tab, doc) }, tone: 'dim' },
      { k: 'title', label: tr('rb_f_title'), type: 'text', width: 420, col: { w: 220, min: 100 } },
      // The values of the columns a person made, { column id: value } (cols.jsx); in the editor, under the note.
      { k: 'x', label: tr('rb_f_cols'), type: xType, edit: (p) => <ColumnValues {...p} /> },
      // The columns a person made (the 열 tab, cols.jsx), then a column per pipeline task in the order
      // they run (pipe.jsx); the state is the run's `pipe`, kept by the backend.
      ...userCols((c, tab, doc) => onTab(c, srcOf(tab, doc))),
      ...pipeCols,
      { k: 'date', label: tr('rb_f_date'), type: 'date', col: { w: 96, min: 80 }, tone: 'dim' },
      { k: 'time', label: tr('rb_f_time'), type: 'time', col: { w: 60, min: 50, drop: 900 }, tone: 'dim' },
      // Filled by a source (POST /api/import/ganil_daq): when it stopped, how long, how much data.
      { k: 'stop', label: tr('rb_f_stop'), type: 'time', col: { w: 60, min: 50, drop: 1000 }, tone: 'dim' },
      { k: 'length', label: tr('rb_f_length'), type: 'number', col: { w: 64, min: 50, drop: 1000 }, tone: 'dim',
        cell: (r) => dur(r.length), hint: tr('rb_f_length_hint') },
      { k: 'size', label: tr('rb_f_size'), type: 'number', col: { w: 64, min: 50, drop: 1000 }, tone: 'dim',
        cell: (r) => bytes(r.size), hint: tr('rb_f_size_hint') },
      // The DAQ's to write: shown in the editor, not typed into.
      { k: 'datafiles', label: tr('rb_f_datafiles'), type: 'longtext', rows: 6, mono: true,
        edit: ({ value }) => <pre className="rb-ro">{value || '—'}</pre> },
      { k: 'tags', label: tr('rb_f_tags'), type: 'tags', col: { w: 150, min: 60, drop: 1100 }, tone: 'dim' },
      { k: 'author', label: tr('rb_f_author'), type: 'text', edit: ({ value }) => <span className="rb-ro">{value || '—'}</span>,
        col: { w: 100, min: 60, drop: 1200 }, tone: 'dim', cell: (r) => String(r.author || '').split('@')[0] },
      { k: 'files', label: tr('rb_f_files'), type: 'uploads', col: { w: 44, min: 36 } },
      { k: 'body', label: tr('rb_f_body'), type: 'longtext', rows: 8 },
      // Every task: what it runs on this run and how it went (the cells' info). Not stored: `pipe` is the backend's.
      { k: 'pipeinfo', label: tr('rb_f_pipeline'), store: false, clone: false, search: false,
        edit: ({ rec, ctx }) => <PipeInfo rec={rec} ctx={ctx} /> },
      // Each task's output for this run (pipeline/log), below its account. Not stored either.
      { k: 'pipelog', label: tr('rb_f_logs'), store: false, clone: false, search: false,
        edit: ({ rec, ctx }) => <PipeLogs rec={rec} ctx={ctx} /> },
    ],
  },
  classes: [
    // What is done to each run, in this order; edited here, run from the runs' rows (backend/pipeline.py).
    { k: 'tasks', label: tr('rb_tab_pipeline'), noun: tr('rb_task'), unit: tr('rb_unit_tasks'), count: false, pick: true, rowLabel: (t) => t.name || tr('rb_task'),
      // A copy does not run by itself until it is looked at.
      clone: (t) => ({ ...t, name: `${t.name}_copy`, auto: false }),
      fields: [
        { k: 'name', label: tr('rb_t_name'), type: 'text', required: true, width: 160, col: { w: 110, min: 60 }, tone: 'ink' },
        { k: 'source', label: tr('rb_f_source'), type: sourcesType, default: '', bulk: true, col: { w: 130, min: 50 }, tone: 'dim', hint: tr('rb_t_source_hint') },
        { k: 'kind', label: tr('rb_t_kind'), type: 'select', default: 'lilak', col: { w: 70, min: 50 }, tone: 'dim',
          options: [['lilak', 'LILAK'], ['root', 'ROOT'], ['python', 'python'], ['bash', 'bash'], ['scope', tr('rb_t_scope')]], hint: tr('rb_t_kind_hint') },
        { k: 'target', label: tr('rb_t_target'), type: 'text', mono: true, width: 560, col: { w: 320, min: 120 },
          hint: tr('rb_t_target_hint') },
        // The file in lilak flow: a button in the row, and under the file in the editor (as the document has the task).
        { k: 'flow', label: 'lilak flow', store: false, clone: false, search: false, bulk: false, col: { w: 76, min: 50 },
          cell: (t, c) => <FlowLink t={t} say={c.say} />,
          when: (t, { draft }) => !draft && inFlow(t),
          edit: ({ rec, ctx }) => <FlowLink t={ctx.doc?.tasks?.find((t) => t.id === rec?.id)} say={ctx.say} /> },
        { k: 'input', label: tr('rb_t_input'), type: 'text', mono: true, width: 560, hint: tr('rb_t_input_hint') },
        { k: 'output', label: tr('rb_t_output'), type: 'text', mono: true, width: 560, col: { w: 220, min: 80, drop: 1000 },
          tone: 'dim', hint: tr('rb_t_output_hint') },
        { k: 'after', label: tr('rb_t_after'), type: 'text', bulk: true, width: 160, col: { w: 90, min: 50 }, tone: 'dim', hint: tr('rb_t_after_hint') },
        { k: 'auto', label: tr('rb_t_auto'), type: 'check', col: 52, hint: tr('rb_t_auto_hint') },
        { k: 'timeout', label: tr('rb_t_timeout'), type: 'number', hint: tr('rb_t_timeout_hint') },
        // The board may be on two servers: which one runs it.
        { k: 'server', label: tr('rb_t_server'), type: 'text', bulk: true, col: { w: 80, min: 50, drop: 1000 }, tone: 'dim', edit: (p) => <ServerEdit {...p} /> },
        { k: 'on_end', label: tr('rb_t_on_end'), type: 'check', hint: tr('rb_t_on_end_hint') },
        // Only where the server has Kubernetes (LILAK_K8S_NAMESPACE).
        { k: 'on', label: tr('rb_t_on'), type: 'select', default: '', options: [['', tr('rb_t_on_here')], ['k8s', 'Kubernetes']],
          when: (t) => !!first.k8s && (t.kind || 'lilak') === 'lilak', hint: tr('rb_t_on_hint') },
        ...[['cpu', '1'], ['memory', '4Gi']].map(([k, v]) => ({ k, label: tr(`rb_t_${k}`), type: 'text', width: 90, placeholder: v,
          when: (t) => !!first.k8s && (t.kind || 'lilak') === 'lilak' && t.on === 'k8s', hint: tr(`rb_t_${k}_hint`) })),
      ] },
    // Where the runs come from: a tab of runs each, made, renamed, read from and taken off here (a manager's).
    // Taking one off leaves its runs, in the last tab.
    { k: 'sources', label: tr('rb_tab_sources'), noun: tr('rb_f_source'), count: false, rowLabel: (s) => s.name || tr('rb_f_source'),
      fields: [
        { k: 'name', label: tr('rb_c_name'), type: 'text', required: true, width: 200, col: { w: 120, min: 60 }, tone: 'ink' },
        // The service (`from`), its project (`at`) and the group they stand in: chosen from what the portal lists (sources.jsx).
        { k: 'from', label: tr('rb_s_from'), type: 'select', default: '', options: fromOptions, col: { w: 170, min: 80 }, tone: 'dim',
          cell: (r) => <SrcWhere rec={r} />, edit: (p) => <FromEdit {...p} />, hint: tr('rb_s_from_hint') },
        { k: 'at', type: 'text', edit: false },
        { k: 'projects', label: tr('rb_s_np'), type: npType, when: (r) => r.from === 'nptool_runner', edit: (p) => <NpProjects {...p} />, hint: tr('rb_s_np_hint') },
        { k: 'state', label: tr('rb_s_state'), store: false, edit: false, col: { w: 90, min: 50 }, cell: (r) => <SrcState rec={r} /> },
        { k: 'do', label: tr('rb_s_do'), store: false, col: { w: 190, min: 80 }, cell: (r, c) => <SrcDo rec={r} ctx={c} say={c.say} />,
          when: (r) => !!r.from, edit: (p) => <SrcNow {...p} /> },
        { k: 'last', label: tr('rb_s_last'), store: false, edit: false, col: { w: 210, min: 60, drop: 1000 }, tone: 'dim', cell: (r) => <SrcLast rec={r} /> },
        { k: 'nruns', label: tr('rb_s_count'), store: false, edit: false, col: { w: 60, min: 40 }, tone: 'dim', cell: (r, c) => srcCount(r, c.doc) },
        { k: 'group', label: tr('rb_s_group'), store: false, edit: false, col: { w: 130, min: 60 }, tone: 'dim', cell: (r) => <SrcGroup rec={r} /> },
      ] },
    // Columns a person makes for the runs: made, renamed, deleted here; filled in each run's editor.
    { k: 'columns', label: tr('rb_tab_cols'), noun: tr('rb_col'), unit: tr('rb_unit_cols'), count: false, pick: true, rowLabel: (c) => c.name || tr('rb_col'),
      fields: [
        { k: 'name', label: tr('rb_c_name'), type: 'text', required: true, width: 200, col: { w: 140, min: 60 }, tone: 'ink' },
        { k: 'source', label: tr('rb_f_source'), type: sourcesType, default: '', bulk: true, col: { w: 130, min: 50 }, tone: 'dim', hint: tr('rb_c_source_hint') },
        { k: 'type', label: tr('rb_c_type'), type: 'select', default: 'text', required: true, bulk: true, col: { w: 90, min: 60 }, tone: 'dim',
          options: TYPES.map((t) => [t, tr(`rb_ct_${t}`)]) },
        { k: 'options', label: tr('rb_c_options'), type: 'text', bulk: true, width: 420, col: { w: 260, min: 80 }, tone: 'dim',
          hint: tr('rb_c_options_hint') },
      ] },
  ],
  listing: { presets: [['기본', '{run} {date} {time} {title}', '⏎']] },
}

// The fields that have a column (declared with `col`), and the two that stand for the columns made at run time.
COLOURED.fields = [...def.item.fields.filter((f) => f.col).map((f) => f.k), 'x', 'pipeinfo']
export default def
