/**
 * runboard — the declaration. One row per run: its number, where it came from
 * (a DAQ, nptool_runner, or written by hand), when, a short note and its files.
 * The columns a source fills, the user's own classifications (good/bad run …)
 * and the pipeline's task columns come next (note "logbook 개편 계획").
 */
import './strings.js'
import { tr } from 'lilak-ui/i18n.jsx'
import { portalUser } from 'racklist'
import { PipeCell, PipeHead, PipeInfo, taskAt } from './pipe.jsx'
import { ColumnValues, TYPES, userCols, xType } from './cols.jsx'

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
const pipeCols = Array.from({ length: SLOTS }, (_, i) => ({
  k: `pipe${i}`, label: `${tr('rb_task')} ${i + 1}`, edit: false, search: false,
  get: (r, c) => r.pipe?.[taskAt(c?.doc, i)?.id]?.state || '',
  cell: (r, c) => <PipeCell r={r} ctx={c} i={i} />,
  col: { w: 170, min: 120, when: (_t, { doc }) => !!taskAt(doc, i), label: ({ doc }) => taskAt(doc, i)?.name || '',
    head: (h) => <PipeHead i={i} h={h} /> },
}))
export const SOURCES = ['manual', 'ganil_daq', 'nptool_runner']

export default {
  name: 'runboard', title: tr('rb_title'), unit: tr('rb_unit'), key: 'rb',
  item: {
    key: 'runs', noun: tr('rb_noun'), allLabel: tr('rb_tab_runs'), tabId: 'runs',
    label: (r) => (r.run ? `${tr('rb_noun')} ${r.run}` : tr('rb_noun')),
    order: { k: 'run', dir: -1 },
    tie: () => (a, b) => stamp(b).localeCompare(stamp(a)),
    findHint: tr('rb_find_hint'),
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
      { k: 'source', label: tr('rb_f_source'), type: 'select', options: SOURCES.map((v) => [v, tr(`rb_src_${v}`)]),
        default: 'manual', col: { w: 90, min: 60, drop: 900 }, tone: 'dim' },
      { k: 'title', label: tr('rb_f_title'), type: 'text', width: 420, col: { w: 220, min: 100 } },
      // The values of the columns a person made, { column id: value } (cols.jsx); in the editor, under the note.
      { k: 'x', label: tr('rb_f_cols'), type: xType, edit: (p) => <ColumnValues {...p} /> },
      // The columns a person made (the 열 tab, cols.jsx), then a column per pipeline task in the order
      // they run (pipe.jsx); the state is the run's `pipe`, kept by the backend.
      ...userCols,
      ...pipeCols,
      { k: 'date', label: tr('rb_f_date'), type: 'date', col: { w: 96, min: 80 }, tone: 'dim' },
      { k: 'time', label: tr('rb_f_time'), type: 'time', col: { w: 60, min: 50, drop: 900 }, tone: 'dim' },
      // Filled by a source (POST /api/import/ganil_daq): when it stopped, how long, how much data.
      { k: 'stop', label: tr('rb_f_stop'), type: 'time', col: { w: 60, min: 50, drop: 1000 }, tone: 'dim' },
      { k: 'length', label: tr('rb_f_length'), type: 'number', col: { w: 64, min: 50, drop: 1000 }, tone: 'dim',
        cell: (r) => dur(r.length), hint: tr('rb_f_length_hint') },
      { k: 'size', label: tr('rb_f_size'), type: 'number', col: { w: 64, min: 50, drop: 1000 }, tone: 'dim',
        cell: (r) => bytes(r.size), hint: tr('rb_f_size_hint') },
      { k: 'datafiles', label: tr('rb_f_datafiles'), type: 'longtext', rows: 6, edit: false, mono: true },
      { k: 'tags', label: tr('rb_f_tags'), type: 'tags', col: { w: 150, min: 60, drop: 1100 }, tone: 'dim' },
      { k: 'author', label: tr('rb_f_author'), type: 'text', edit: false,
        col: { w: 100, min: 60, drop: 1200 }, tone: 'dim', cell: (r) => String(r.author || '').split('@')[0] },
      { k: 'files', label: tr('rb_f_files'), type: 'uploads', col: { w: 44, min: 36 } },
      { k: 'body', label: tr('rb_f_body'), type: 'longtext', rows: 8 },
      // Every task: what it runs on this run and how it went (the cells' info). Not stored: `pipe` is the backend's.
      { k: 'pipeinfo', label: tr('rb_f_pipeline'), store: false, clone: false, search: false,
        edit: ({ rec, ctx }) => <PipeInfo rec={rec} ctx={ctx} /> },
    ],
  },
  classes: [
    // What is done to each run, in this order; edited here, run from the runs' rows (backend/pipeline.py).
    { k: 'tasks', label: tr('rb_tab_pipeline'), noun: tr('rb_task'), count: false, rowLabel: (t) => t.name || tr('rb_task'),
      fields: [
        { k: 'name', label: tr('rb_t_name'), type: 'text', required: true, width: 160, col: { w: 110, min: 60 }, tone: 'ink' },
        { k: 'kind', label: tr('rb_t_kind'), type: 'select', default: 'lilak', col: { w: 70, min: 50 }, tone: 'dim',
          options: [['lilak', 'LILAK'], ['root', 'ROOT'], ['python', 'python'], ['bash', 'bash']] },
        { k: 'target', label: tr('rb_t_target'), type: 'text', mono: true, width: 560, col: { w: 320, min: 120 },
          hint: tr('rb_t_target_hint') },
        { k: 'input', label: tr('rb_t_input'), type: 'text', mono: true, width: 560, hint: tr('rb_t_input_hint') },
        { k: 'output', label: tr('rb_t_output'), type: 'text', mono: true, width: 560, col: { w: 220, min: 80, drop: 1000 },
          tone: 'dim', hint: tr('rb_t_output_hint') },
        { k: 'after', label: tr('rb_t_after'), type: 'text', width: 160, col: { w: 90, min: 50 }, tone: 'dim', hint: tr('rb_t_after_hint') },
        { k: 'auto', label: tr('rb_t_auto'), type: 'check', col: 52, hint: tr('rb_t_auto_hint') },
        { k: 'timeout', label: tr('rb_t_timeout'), type: 'number', hint: tr('rb_t_timeout_hint') },
      ] },
    // Columns a person makes for the runs: made, renamed, deleted here; filled in each run's editor.
    { k: 'columns', label: tr('rb_tab_cols'), noun: tr('rb_col'), count: false, rowLabel: (c) => c.name || tr('rb_col'),
      fields: [
        { k: 'name', label: tr('rb_c_name'), type: 'text', required: true, width: 200, col: { w: 140, min: 60 }, tone: 'ink' },
        { k: 'type', label: tr('rb_c_type'), type: 'select', default: 'text', required: true, col: { w: 90, min: 60 }, tone: 'dim',
          options: TYPES.map((t) => [t, tr(`rb_ct_${t}`)]) },
        { k: 'options', label: tr('rb_c_options'), type: 'text', width: 420, col: { w: 260, min: 80 }, tone: 'dim',
          hint: tr('rb_c_options_hint') },
      ] },
  ],
  listing: { presets: [['기본', '{run} {date} {time} {title}', '⏎']] },
}
