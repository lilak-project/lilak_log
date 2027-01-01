/**
 * Where the board's sources are read from, and reading them: the sources tab's cells, the source's editor,
 * and the menu's one button that reads them all.
 *
 * What can be chosen is what the portal lists for this person (its services and projects they may enter), in
 * this board's group or another. A source keeps `from` (the service), `at` (nptool_runner's project; '' = the
 * group's) and `projects` (the NPTool projects it takes; '' = all). nptool_runner is asked here, through the
 * portal, as the person; the DAQ by the backend, where a manager put it on that server (backend .reads.json).
 */
import './strings.js'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { currentLang, tr } from 'lilak-ui/i18n.jsx'
import { isManager } from 'racklist'
import { srcAt, srcKey } from './src.jsx'
import { ask, call, mergeNp } from './pipe.jsx'

const DAQ = 'ganil_daq_monitoring', NP = 'nptool_runner'

// ── what the board's backend and the portal say, once for every cell ────────────
let st = {}
const seers = new Set()
const put = (o) => { st = { ...st, ...o }; seers.forEach((f) => f()) }
export const look = () => Promise.all([
  call('import/sources').then((board) => put({ board }), () => {}),
  ask('/api/service-groups').then((groups) => put({ groups }), () => {}),
  ask('/api/services').then((services) => put({ services }), () => {}),
  ask(`/api/services/${NP}/projects`).then((np) => put({ np: np.filter((p) => p.can_enter !== false) }), () => put({ np: [] })),
])
const sub = (f) => { seers.add(f); return () => seers.delete(f) }
const useSt = () => useSyncExternalStore(sub, () => st)
// Asked again every few seconds while a source's state is in sight (one timer for them all).
let inSight = 0, timer = null
function useLive() {
  useEffect(() => {
    if (!inSight++) { look(); timer = setInterval(() => document.hidden || look(), 15000) }
    return () => { if (!--inSight) clearInterval(timer) }
  }, [])
  return useSt()
}

/** Draws nothing: while the board follows the DAQ (or is on two servers), the open page reads the document again too, so a run
 *  the backend filled in shows by itself. Asked first, so a backend that is down is not an error on the page. */
export function KeepFresh({ reload }) {
  const now = useRef(reload)
  now.current = reload
  useEffect(() => {
    const ask_ = () => { if (!document.hidden) call('import/sources').then((board) => { put({ board }); if (board.follow || board.shared) now.current?.() }).catch(() => {}) }
    const t = setInterval(ask_, 15000)
    document.addEventListener('visibilitychange', ask_)      // back on this tab: at once
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', ask_) }
  }, [])
  return null
}

const words = (o, k = 'label') => o?.labels?.[currentLang()] || o?.[k] || ''
/** The portal group a service (its project) stands in. A service's whole card is its main project's. */
export function groupOf({ groups = [], services = [] }, svc, proj) {
  const main = services.find((s) => s.name === svc)?.entry_project
  const g = groups.find((x) => x.members?.includes(`${svc}/${proj}`))
    || ((!proj || !main || main === proj) && groups.find((x) => x.members?.includes(svc)))
  return g ? words(g, 'name') : ''
}
/** What a source may be: [{ from, at, name, where, group, here, state }]. `here`: in this board's own group. */
export function choices(s) {
  const set = s.board?.set || {}
  const svc = (n) => s.services?.find((x) => x.name === n && !x.project_card) || s.services?.find((x) => x.name === n)
  const label = (n) => { const x = svc(n); return x ? x.labels?.[currentLang()] || x.service_label || x.label || n : n }
  const out = [{ from: '', at: '', name: tr('rb_src_manual') }]
  if (svc(DAQ)) {
    out.push({ from: 'ganil_daq', at: '', name: tr('rb_src_ganil_daq'), where: label(DAQ), group: groupOf(s, DAQ, ''), here: 'ganil_daq' in set,
      state: s.board?.daq === 'on' ? 'on' : 'off' })
  }
  for (const p of s.np || []) {
    out.push({ from: NP, at: p.name, name: tr('rb_src_nptool_runner'), where: `${label(NP)} · ${p.label || p.name}`, group: groupOf(s, NP, p.name),
      here: set[NP] === p.name, state: p.running ? 'on' : 'rest' })
  }
  return out
}
const npAt = (rec, s) => rec?.at || s.board?.set?.[NP] || ''
const chosen = (rec, s, list = choices(s)) => list.find((c) => c.from === (rec?.from || '') && (c.from !== NP || c.at === npAt(rec, s)))
/** on · rest (asleep: reading wakes it) · off · ask (not allowed on this server) · none (not here, or not this person's) · '' by hand */
export function stateOf(rec, s) {
  if (!rec?.from) return ''
  if (!s.board || (rec.from === NP && !s.np)) return 'wait'
  if (rec.from === 'ganil_daq') return s.board.daq || 'none'
  return chosen(rec, s)?.state || 'none'
}

// ── reading ─────────────────────────────────────────────────────────────────────
/** nptool's runs of the projects the source takes (none named: all). */
export const ofProjects = (got, want) => (Array.isArray(want) && want.length ? got.filter((g) => want.includes(g.project)) : got)

async function read(rec, { doc, commit, reload }) {
  if (rec.from === 'ganil_daq') {
    const j = await call('import/ganil_daq', {})
    await reload?.()
    return j
  }
  const at = npAt(rec, st)
  if (!at) throw new Error(tr('rb_s_state_none'))
  try {
    const m = mergeNp(doc?.runs || [], ofProjects(await ask(`/pp/${NP}/${encodeURIComponent(at)}/api/np/runs`), rec.projects))
    if ((m.added || m.updated) && !(await commit({ runs: m.runs }))) return null
    await call('import/read', { added: m.added, updated: m.updated })
    return m
  } catch (e) {
    await call('import/read', { error: e.message }).catch(() => {})
    throw e
  }
}
/** May this person read that source now? nptool_runner answers managers only. */
const canRead = (rec, state) => !!rec.from && ['on', 'rest'].includes(state) && (rec.from !== NP || isManager())

export function useRead(ctx, say) {
  const [busy, setBusy] = useState(false)
  const go = (fn) => async (e) => {
    e?.stopPropagation?.()
    setBusy(true)
    try { await fn() } catch (err) { say?.(err.message) } finally { setBusy(false); look() }
  }
  return { busy, go, pull: (rec) => go(async () => { const j = await read(rec, ctx); if (j) say?.(`${rec.name}: ${tr('rb_daq_done', j.added, j.updated)}`) }) }
}

// ── the tab's cells ─────────────────────────────────────────────────────────────
const when = (iso) => {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(currentLang() === 'en' ? 'en-GB' : 'ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
}
export function SrcWhere({ rec }) {
  const s = useSt(), c = chosen(rec, s)
  if (!rec.from) return tr('rb_src_manual')
  return c?.where || [tr(`rb_src_${rec.from}`), rec.at].filter(Boolean).join(' · ')
}
export function SrcGroup({ rec }) {
  const s = useSt(), c = chosen(rec, s)
  if (!rec.from || !c) return ''
  return <span title={c.here ? '' : tr('rb_s_other_hint')}>{c.group || tr('rb_s_no_group')}{c.here ? ` ${tr('rb_s_this_group')}` : ''}</span>
}
export function SrcState({ rec }) {
  const state = stateOf(rec, useLive())
  return state ? <span className={`rb-src-st ${state}`} title={tr(`rb_s_state_${state}_hint`)}>{tr(`rb_s_state_${state}`)}</span> : ''
}
export function SrcLast({ rec }) {
  const r = useSt().board?.read?.[rec.from]
  if (!rec.from) return ''
  if (!r) return tr('rb_s_never')
  const ok = r.at ? `${when(r.at)} (${tr('rb_s_added', r.added || 0, r.updated || 0)})` : ''
  return r.error ? <span className="rb-src-st off" title={[r.error, ok].filter(Boolean).join('\n')}>{tr('rb_s_failed', when(r.tried))}</span> : ok
}
export const srcCount = (rec, doc) => (doc?.runs || []).filter((r) => srcAt(r) === srcKey(rec)).length
export function SrcDo({ rec, ctx, say }) {
  const s = useSt(), state = stateOf(rec, s)
  const { busy, go, pull } = useRead(ctx, say)
  if (!rec.from || !rec.id) return ''
  const on = !!s.board?.follow
  return (
    <span className="rb-chip rb-src-do" onClick={(e) => e.stopPropagation()}>
      <button type="button" disabled={busy || !canRead(rec, state)} aria-busy={busy} onClick={pull(rec)}
        title={tr(rec.from === NP && !isManager() ? 'rb_s_pull_manager' : 'rb_s_pull_hint')}>{tr('rb_s_pull')}</button>
      {state === 'ask' && isManager() && (
        <button type="button" disabled={busy} title={tr('rb_s_allow_hint')} onClick={go(() => call('import/allow', {}))}>{tr('rb_s_allow')}</button>)}
      {rec.from === 'ganil_daq' && state !== 'ask' && (
        <button type="button" className={on ? 'ok' : ''} aria-pressed={on} disabled={busy || !isManager() || (!on && state === 'none')} title={tr('rb_daq_follow_hint')}
          onClick={go(() => call('import/follow', { on: !on }))}>{tr(on ? 'rb_daq_follow_on' : 'rb_daq_follow_off')}</button>)}
    </span>
  )
}

// ── the source's editor ─────────────────────────────────────────────────────────
/** Where it is read from: a line for each thing there is to read, pressed to choose. Nothing is typed. */
export function FromEdit({ rec, patch, ctx, draft }) {
  const s = useSt()
  const list = choices(s), now = chosen(rec, s, list)
  const others = (ctx?.doc?.sources || []).filter((x) => x.id !== rec.id).map((x) => x.from).filter(Boolean)
  const runs = draft ? 0 : srcCount(ctx?.doc?.sources?.find((x) => x.id === rec.id) || rec, ctx?.doc)
  // A run knows its source by `from` (by the source itself, by hand): another kind would leave its runs behind.
  const why = (c) => (c.from !== (rec.from || '') && runs ? tr('rb_s_has_runs', runs)
    : c.from && c.from !== rec.from && others.includes(c.from) ? tr('rb_s_taken') : !isManager() ? tr('rb_s_manager') : '')
  const pick = (c) => () => patch({ from: c.from, at: c.from === NP && !c.here ? c.at : '', ...(c.from === NP ? {} : { projects: '' }),
    ...(!String(rec.name || '').trim() && c.from ? { name: c.name } : {}) })
  return (
    <div className="rb-from" role="radiogroup" aria-label={tr('rb_s_from')}>
      {list.map((c) => (
        <button key={`${c.from}/${c.at}`} type="button" role="radio" aria-checked={c === now} className={`rl-btn${c === now ? ' on' : ''}`}
          disabled={c !== now && !!why(c)} title={(c !== now && why(c)) || c.where || c.name} onClick={pick(c)}>
          <b>{c.where || c.name}</b>
          <span>{c.from ? (c.group || tr('rb_s_no_group')) + (c.here ? ` ${tr('rb_s_this_group')}` : '') : tr('rb_s_manual_hint')}</span>
          {c.from && <span className={`rb-src-st ${c.state}`}>{tr(`rb_s_state_${c.state}`)}</span>}
        </button>))}
      {rec.from && !now && s.board && s.np && <span className="rl-hint">{tr('rb_s_gone', [tr(`rb_src_${rec.from}`), rec.at].filter(Boolean).join(' · '))}</span>}
      {now?.from && !now.here && <span className="rl-hint">{tr('rb_s_other_hint')}</span>}
    </div>
  )
}
/** Which NPTool projects it takes: every one, or those ticked. The list is nptool_runner's own records'. */
export function NpProjects({ value, onChange, rec }) {
  const s = useSt(), at = npAt(rec, s)
  const [got, setGot] = useState(null)
  useEffect(() => {
    if (!at || !isManager()) return undefined
    let on = true
    setGot(null)
    ask(`/pp/${NP}/${encodeURIComponent(at)}/api/np/runs`).then((g) => on && setGot(g), (e) => on && setGot(e.message))
    return () => { on = false }
  }, [at])
  const want = Array.isArray(value) ? value : []
  if (!isManager()) return <span className="rb-ro">{want.join(', ') || tr('rb_s_np_all')}</span>
  if (!Array.isArray(got)) return <span className="rl-hint">{got || tr('rb_s_state_wait')}</span>
  const n = new Map()
  for (const g of got) n.set(g.project, (n.get(g.project) || 0) + 1)
  const all = [...new Set([...n.keys(), ...want])].sort()
  const flip = (p) => () => { const l = want.includes(p) ? want.filter((x) => x !== p) : [...want, p]; onChange(l.length ? l.sort() : '') }
  return (
    <div className="rb-srcs">
      <label><input type="checkbox" checked={!want.length} onChange={() => onChange('')} /> {tr('rb_s_np_all')}</label>
      {all.map((p) => <label key={p}><input type="checkbox" checked={want.includes(p)} onChange={flip(p)} /> {p} <span className="rl-hint">{tr('rb_s_np_n', n.get(p) || 0)}</span></label>)}
    </div>
  )
}
/** A source as it stands: reached or not, when it was read, and its buttons. */
export function SrcNow({ rec, ctx }) {
  const own = ctx?.doc?.sources?.find((x) => x.id === rec?.id)
  if (!own?.from) return <span className="rl-hint">{tr('rb_s_saved_first')}</span>
  return <div className="rb-src-now"><SrcState rec={own} /><SrcLast rec={own} /><SrcDo rec={own} ctx={ctx} say={ctx.say} /></div>
}
// Kept as '' (every one) or a list of names.
export const npType = { empty: () => '', text: (v) => (Array.isArray(v) ? v.join(', ') : ''), cell: () => '', tidy: (v) => (Array.isArray(v) && v.length ? v : '') }

// ── the menu ────────────────────────────────────────────────────────────────────
/** Read every source this person may read; find the outputs made already. Each source alone: the sources tab. */
export function SourceCommands({ api }) {
  const s = useSt()
  const { busy, go } = useRead(api)
  const of = JSON.stringify(api.doc?.sources || [])
  useEffect(() => { look() }, [of])              // one put there or taken off: what may be read changed
  // nptool first: its runs are laid over the document this page has, and the DAQ's reading makes a newer one.
  const list = (api.doc?.sources || []).filter((x) => canRead(x, stateOf(x, s))).sort((a, b) => (b.from === NP) - (a.from === NP))
  const all = go(async () => {
    const said = []
    for (const x of list) {
      try {
        const j = await read(x, api)
        if (j) said.push(`${x.name}: ${tr('rb_daq_done', j.added, j.updated)}`)
      } catch (e) { said.push(`${x.name}: ${e.message}`) }
    }
    api.setNote?.(said.join(' · '))
  })
  const scan = go(async () => {
    const j = await call('pipeline/scan', {})
    api.setNote?.(tr('rb_pipe_found', j.found))
    api.reload?.()
  })
  return (
    <>
      {list.length > 0 && <button type="button" className="rl-btn" disabled={busy} onClick={all} title={tr('rb_s_pull_all_hint')}>{tr('rb_s_pull_all')}</button>}
      {!!api.doc?.tasks?.length && <button type="button" className="rl-btn" disabled={busy} onClick={scan} title={tr('rb_pipe_scan_hint')}>{tr('rb_pipe_scan')}</button>}
    </>
  )
}
