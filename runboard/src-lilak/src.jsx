/**
 * The board's sources (the "소스" tab, doc.sources): a name, and where its runs come from — a service the
 * backend reads (`from`), or a person. A run's `source` is one srcKey. A task's and a column's `source` is
 * the list of those it is for ([] = nowhere), or '' while it is for all of them, later ones too.
 */
import './strings.js'
import { tr } from 'lilak-ui/i18n.jsx'

export const srcKey = (s) => s.from || s.id
// What import/sources said before the document is in (main.jsx): the tabs stand as they will be.
export let first = {}
export const begin = (s) => { first = s || {} }
/** The other server's name when a task (or a state it left) is that one's; '' when it is ours or nobody's.
 *  As the backend's other(). */
export const elsewhere = (t, st) => { const at = st?.server || t?.server || ''; return first.server && at !== first.server ? at : '' }
export const srcList = (doc) => ((doc || first).sources || []).filter((s) => s?.id && String(s.name || '').trim()).reverse()
const FROM = ['ganil_daq', 'nptool_runner']
export const fromOptions = [['', tr('rb_src_manual')], ...FROM.map((v) => [v, tr(`rb_src_${v}`)])]
export const srcAt = (r) => r?.source || 'manual'
/** What a run's source may be: the board's; and by hand or a service taken off, only while a run is of it
 *  (or the board has no source at all). */
export const srcOptions = (doc) => {
  const list = srcList(doc)
  const used = new Set((doc?.runs || []).map(srcAt))
  const old = [['manual', tr('rb_src_manual')], ...fromOptions.slice(1)].filter(([k]) => !list.length || used.has(k))
  return [...new Map([...old, ...list.map((s) => [srcKey(s), s.name])])]
}

/** A task's or column's sources as a list; null: every one. ('none' and a bare key: as they were once stored.) */
export const srcsOf = (v) => (!v ? null : Array.isArray(v) ? v : v === 'none' ? [] : [v])
/** Is this task or column for the run's source? As the backend's fits(). */
export const fits = (r, t) => { const on = srcsOf(t?.source); return !on || on.includes(srcAt(r)) }
/** … and does it stand on the tab of source `s` (none: a tab of several)? */
export const onTab = (t, s) => { const on = srcsOf(t?.source); return !on || (s ? on.includes(s) : on.length > 0) }

/** A task's server: typed, with this one and those other tasks name offered. */
export function ServerEdit({ value, onChange, ctx }) {
  const names = [...new Set([first.server, ...(ctx?.doc?.tasks || []).map((t) => t.server)].filter(Boolean))]
  return (
    <>
      <input className="rl-in" list="rb-servers" style={{ width: 160 }} value={value || ''} onChange={(e) => onChange(e.target.value.trim())} aria-label={tr('rb_t_server')} />
      <datalist id="rb-servers">{names.map((n) => <option key={n} value={n} />)}</datalist>
      <span className="rl-hint">{tr('rb_t_server_hint', first.server || '?')}</span>
    </>
  )
}

const nameOf = (doc, k) => srcList(doc).find((s) => srcKey(s) === k)?.name
  || (k === 'manual' || FROM.includes(k) ? tr(`rb_src_${k}`) : k)
const shown = (v, doc) => srcsOf(v) || srcList(doc).map(srcKey)

/** All of them is kept as '' (later ones too). */
const whole = (v, doc) => (Array.isArray(v) && doc && srcList(doc).every((s) => v.includes(srcKey(s))) ? '' : v)

/** A line per source it is for, each with its button to take it off; under them, one to add each other. */
function SourcesEdit({ value, onChange, ctx, bulk }) {
  const doc = ctx?.doc
  const all = srcList(doc).map(srcKey)
  const on = shown(value, doc)
  const rest = all.filter((k) => !on.includes(k))
  const put = (list) => onChange(whole(list, doc))
  if (!all.length) return <span className="rl-hint">{tr('rb_src_none')}</span>
  return (
    <div className="rb-srcs">
      {on.map((k) => (
        <div key={k}><span>{nameOf(doc, k)}</span>
          <button type="button" className="rl-btn" onClick={() => onChange(on.filter((x) => x !== k))}>{tr('rb_src_take_off')}</button></div>
      ))}
      {!on.length && !bulk && <span className="rl-hint">{tr('rb_src_nowhere')}</span>}
      {rest.length > 0 && (
        <p>
          {rest.map((k) => <button key={k} type="button" className="rl-btn" onClick={() => put([...on, k])}>+ {nameOf(doc, k)}</button>)}
          <button type="button" className="rl-btn" onClick={() => put(all)}>{tr('rb_src_add_all')}</button>
        </p>
      )}
    </div>
  )
}
// Many-valued, so several tasks or columns edited at once (bulk.jsx) each gain or lose a source and keep their others.
export const sourcesType = {
  empty: () => [],
  items: shown,
  tidy: (v, _f, doc) => whole(v, doc),
  text: (v, ctx) => shown(v, ctx?.doc).map((k) => nameOf(ctx?.doc, k)).join(', '),
  Edit: SourcesEdit,
}
