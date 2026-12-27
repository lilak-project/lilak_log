/**
 * Columns a person makes (the "열" tab, doc.columns): a name, a type, and for a choice its options.
 * A run keeps its values in `x` = { column id: value }, so renaming or reordering a column keeps them;
 * a column deleted leaves its values in `x` unseen (made again, it is a new column), and so does one
 * taken off the run's source (its `source`, src.jsx; put back, they are there).
 */
import './strings.js'
import { useState } from 'react'
import { tr } from 'lilak-ui/i18n.jsx'
import Select from 'lilak-ui/components/Select.jsx'
import { typeOf } from 'racklist'
import { fits } from './src.jsx'
import { Ico } from 'racklist/iconbutton.jsx'

export const TYPES = ['text', 'number', 'select', 'check', 'date', 'longtext']
export const colList = (doc) => (doc?.columns || []).filter((c) => c?.id && String(c.name || '').trim())
export const colAt = (doc, i) => colList(doc)[i]
// The column as a racklist field, so its type draws, edits and sorts its values like any other.
export const fieldOf = (c) => ({
  k: c.id, label: c.name, type: TYPES.includes(c.type) ? c.type : 'text',
  options: String(c.options || '').split(',').map((s) => s.trim()).filter(Boolean),
})
const valueAt = (r, c) => (c ? r.x?.[c.id] : undefined)

// ponytail: a fixed number of column slots (racklist's columns are declared, not read from the document);
// raise SLOTS if more are made.
const SLOTS = 16
/** `on(column, tab, doc)`: does the column stand on that tab? */
export const userCols = (on) => Array.from({ length: SLOTS }, (_, i) => ({
  k: `x${i}`, label: `${tr('rb_col')} ${i + 1}`, edit: false,
  get: (r, ctx) => valueAt(r, colAt(ctx?.doc, i)) ?? '',
  sort: (v, ctx) => { const c = colAt(ctx?.doc, i); return c ? typeOf(fieldOf(c)).sort(v, { ...ctx, field: fieldOf(c) }) : '' },
  cell: (r, ctx) => {
    const c = colAt(ctx?.doc, i)
    if (!c || !fits(r, c)) return ''
    const f = fieldOf(c)
    if (ctx?.commit && (f.type === 'select' || f.type === 'check')) return <XCell r={r} c={c} f={f} ctx={ctx} />
    return typeOf(f).cell(valueAt(r, c) ?? '', { ...ctx, field: f })
  },
  col: { w: 90, min: 50, when: (tab, { doc }) => { const c = colAt(doc, i); return !!c && on(c, tab, doc) }, label: ({ doc }) => colAt(doc, i)?.name || '', id: ({ doc }) => colAt(doc, i)?.id,
    head: (h) => <ColHead i={i} h={h} /> },
}))

const withValue = (x, id, v) => {
  const { [id]: _, ...rest } = x && typeof x === 'object' ? x : {}
  return v === '' || v == null || v === false ? rest : { ...rest, [id]: v }
}

/** A choice or a check is set right in the table, one run at a time; the other kinds in info or with ✎.
 *  The kit's Select, drawn in the page (a native menu loses the next click in a portal frame). */
function XCell({ r, c, f, ctx }) {
  const v = valueAt(r, c)
  const put = (nv) => ctx.commit({ runs: (ctx.doc?.runs || []).map((x) => (x.id === r.id ? { ...x, x: withValue(x.x, c.id, nv) } : x)) },
    tr('rb_col_set_n', c.name, 1))
  const hush = (e) => e.stopPropagation()
  if (f.type === 'check') {
    return <input type="checkbox" className="rb-xchk" checked={!!v} onClick={hush} onChange={(e) => put(e.target.checked)} />
  }
  return (
    <span onClick={hush} onMouseDown={hush} style={{ display: 'contents' }}>
      <Select className="rb-xsel" value={v == null ? '' : String(v)} onChange={(e) => put(e.target.value)}>
        <option value="">—</option>
        {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
        {v && !f.options.includes(String(v)) && <option value={String(v)}>{String(v)}</option>}
      </Select>
    </span>
  )
}

/** ✎ in the column's header: one value put on every picked run (empty takes it off). */
function ColHead({ i, h }) {
  const [at, setAt] = useState(null)              // where the box opens (it is fixed: a header cell clips)
  const [v, setV] = useState('')
  const c = colAt(h.doc, i)
  if (!c || !h.commit) return null
  const f = fieldOf(c)
  const T = typeOf(f)
  const picked = h.picked().filter((r) => fits(r, c))
  const open = (e) => {
    e.stopPropagation()
    if (!picked.length) { h.say?.(tr('rb_pipe_pick')); return }
    const b = e.currentTarget.getBoundingClientRect()
    setV(T.empty()); setAt({ left: Math.max(4, Math.min(b.left, window.innerWidth - 284)), top: b.bottom + 4 })
  }
  const apply = async () => {
    const ids = new Set(picked.map((r) => r.id))
    const val = v === '' || v == null || v === false ? '' : T.tidy(v)
    const runs = (h.doc.runs || []).map((r) => (ids.has(r.id) ? { ...r, x: withValue(r.x, c.id, val) } : r))
    if (await h.commit({ runs }, tr('rb_col_set_n', c.name, ids.size))) setAt(null)
  }
  return (
    <>
      <button type="button" className="rb-head" onClick={open} disabled={!picked.length}
        title={picked.length ? tr('rb_col_set_picked', c.name, picked.length) : tr('rb_pipe_pick')}><Ico name="edit" /></button>
      {at && (
        <div className="rb-colset" style={at} onClick={(e) => e.stopPropagation()} onMouseDown={(e) => e.stopPropagation()}
          onKeyDown={(e) => { if (e.key === 'Escape') setAt(null); if (e.key === 'Enter' && f.type !== 'longtext') apply() }}>
          <div className="rl-hint">{tr('rb_col_set_picked', c.name, picked.length)}</div>
          <T.Edit value={v} onChange={setV} field={f} ctx={{ doc: h.doc, field: f }} />
          <div className="rb-colset-do">
            <button type="button" className="rl-btn" onClick={apply}>{tr('rb_col_apply', picked.length)}</button>
            <button type="button" className="rl-btn" onClick={() => setAt(null)}>{tr('rb_col_cancel')}</button>
          </div>
        </div>
      )}
    </>
  )
}

/** The run's editor: one line per column, each with its type's own widget. */
export function ColumnValues({ value, onChange, ctx, rec }) {
  const cols = colList(ctx?.doc).filter((c) => fits(rec, c))
  if (!cols.length) return <span className="rl-hint">{tr('rb_col_none')}</span>
  const x = value && typeof value === 'object' ? value : {}
  return (
    <div className="rb-info rb-cols">
      <dl>
        {cols.map((c) => {
          const f = fieldOf(c)
          const T = typeOf(f)
          const set = (v) => onChange(withValue(x, c.id, v === '' || v == null || v === false ? '' : T.tidy(v)))
          return [<dt key={`${c.id}t`}>{c.name}</dt>,
            <dd key={`${c.id}d`}><T.Edit value={x[c.id] ?? T.empty()} onChange={set} field={f} ctx={{ ...ctx, field: f }} /></dd>]
        })}
      </dl>
    </div>
  )
}

// Stored as an object; its words are searchable like any field's.
export const xType = {
  empty: () => ({}),
  text: (v) => Object.values(v && typeof v === 'object' ? v : {}).flat().map(String).join(' '),
  cell: () => '',
  tidy: (v) => (v && typeof v === 'object' ? v : {}),
}
