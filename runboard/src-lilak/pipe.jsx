/**
 * The pipeline on the runs' table — a column per task, each cell [run][view][info] — the run's
 * editor's account of every task, and the DAQ buttons in the menu.
 *
 *   run: ▶ never ran · ✓/✗ ran (asks before running again) · ■ while it runs or waits its turn ·
 *   greyed: not yet (the title says why). The backend decides again when it is pressed (why_not).
 */
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { tr } from 'lilak-ui/i18n.jsx'
import { PORTAL_BASE, RackField, RackSwitch, SettingCard, authHeaders, isManager, linkProject, openInService } from 'racklist'
import { elsewhere, first, fits } from './src.jsx'
import { Ico } from 'racklist/iconbutton.jsx'

const ask = async (url, body) => {
  const r = await fetch(url, body === undefined ? { headers: authHeaders() }
    : { method: 'POST', headers: { ...authHeaders(), 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(j.detail || j.error || `${r.status}`)
  return j
}
export const call = (path, body) => ask(`${PORTAL_BASE}/api/${path}`, body)

// While any row has a task running, the document is read again every few seconds (one timer
// for the whole table), so … turns into ✓ or ✗ by itself.
const busy = new Set()
let poll = null
// How far the running ones are, { run: { task: percent } }: only those whose log says it.
let far = {}
const seers = new Set()
const look = () => call('pipeline/progress').then((j) => { far = j; seers.forEach((f) => f()) }).catch(() => {})
const useFar = (run, task) => useSyncExternalStore((f) => { seers.add(f); return () => seers.delete(f) }, () => far[run]?.[task])
const watch = (key, on, reload) => {
  if (on) busy.add(key); else busy.delete(key)
  if (busy.size && !poll) { look(); poll = setInterval(() => { if (!document.hidden) { reload?.(); look() } }, 3000) }
  if (!busy.size && poll) { clearInterval(poll); poll = null }
}

const toViewer = (path) => openInService('data_viewer', linkProject('data_viewer') || 'data_viewer', `root:${path}`)

/** The run's raw data in scope: the backend names the files, scope opens them (as its Browse does,
 *  with the index where its settings say), and the portal goes there: scope shows what it has open. */
async function openRaw(r, t) {
  const { paths, project } = await call(`pipeline/raw?run=${encodeURIComponent(r.id)}&task=${encodeURIComponent(t.id)}`)
  if (!project) throw new Error(tr('rb_scope_noset'))
  let indexAt = 'data'
  try { indexAt = JSON.parse(localStorage.getItem('scope-prefs') || '{}').indexAt || indexAt } catch { /* its default */ }
  await ask(`/pp/scope/${project}/api/open`, { paths, rootBranch: null, indexAt })
  openInService('scope', project, `run ${r.run}`)
}

export const inFlow = (t) => (t?.kind || 'lilak') === 'lilak' && /\.mac$/.test(String(t?.target || '').trim())
/** The task's LILAK file in lilak flow, its board open (the key is lilak flow's own, toss.jsx BOARD_NEXT).
 *  `run`: the number the file's path is filled with, from a run's editor. */
export function FlowLink({ t, run = '', say }) {
  const [bad, setBad] = useState('')
  if (!t?.id || !inFlow(t)) return null
  const go = async (e) => {
    e.stopPropagation()
    setBad('')
    try {
      const { id, project } = await call(`pipeline/flow?task=${encodeURIComponent(t.id)}&run=${encodeURIComponent(run)}`)
      if (!project) throw new Error(tr('rb_flow_noset'))
      try { sessionStorage.setItem('lilak_flow.board_next', id) } catch { /* the file opens without its board */ }
      openInService('lilak_flow', project, id)
    } catch (err) { setBad(err.message); say?.(`${t.name}: ${err.message}`) }
  }
  return (
    <button type="button" className="rb-head" disabled={!isManager()} title={bad || tr(isManager() ? 'rb_flow_open' : 'rb_flow_manager')} onClick={go}>
      {bad ? <><Ico name="warning" />{' '}</> : ''}flow</button>
  )
}

/** Why a task cannot run for this run yet, as far as the page can tell ('' = it may). */
function waiting(r, t, tasks) {
  if (!t.after) return ''
  const before = tasks.find((x) => x.name === t.after || x.id === t.after)
  return before && r.pipe?.[before.id]?.state === 'ok' ? '' : tr('rb_pipe_after', t.after)
}

/** The tasks in the order they run: each after the one it waits on (a new one is added at the top). */
export function chain(list) {
  const all = (list || []).filter((t) => t && t.name)
  const out = []
  const put = (t, seen = new Set()) => {
    if (out.includes(t) || seen.has(t)) return
    seen.add(t)
    const before = t.after && all.find((x) => x.name === t.after || x.id === t.after)
    if (before) put(before, seen)
    out.push(t)
  }
  all.slice().reverse().forEach((t) => put(t))
  return out
}

// A task's place in the table: one column each, as many as there are slots (def.jsx).
export const taskAt = (doc, i) => chain(doc?.tasks)[i]

// A press that would overwrite what is there asks first, on the button itself (window.confirm is
// swallowed inside the portal's frame): the first press arms it for a few seconds, the second does it.
function useArm() {
  const [armed, setArmed] = useState(false)
  useEffect(() => { if (!armed) return undefined; const t = setTimeout(() => setArmed(false), 4000); return () => clearTimeout(t) }, [armed])
  return [armed, setArmed]
}

const RAN = new Set(['ok', 'failed'])

/** One task's cell on a run's row: run (▶, or ✓/✗ when it ran — asks before running again;
 *  ■ while it runs or waits its turn), viewer (its .root in data_viewer), info (this task's account and log, PipeTab). */
export function PipeCell({ r, ctx, i, inInfo = false }) {
  const t = taskAt(ctx.doc, i)
  const st = (t && r.pipe?.[t.id]) || {}
  const live = st.state === 'running' || st.state === 'queued'
  // A press on the other server's task is asked of it (backend Pipeline.ask): waiting for its answer, or refused.
  const want = (t && r.pipe?.[`ask:${t.id}`]) || {}
  const asked = want.do && !want.no
  const key = `${inInfo ? 'info:' : ''}${r.id}:${i}`
  useEffect(() => { watch(key, live || !!asked, ctx.reload); return () => watch(key, false) }, [key, live, asked])  // eslint-disable-line react-hooks/exhaustive-deps
  const pct = useFar(r.id, t?.id)
  const [armed, setArmed] = useArm()
  // The press is answered on the button itself: … while it is sent, ⚠ when refused (the title
  // says why, as does the footer) until the next press or the state changes.
  const [sending, setSending] = useState(false)
  const [refused, setRefused] = useState('')
  useEffect(() => setRefused(want.no || ''), [st.state, want.no, want.at])
  if (!t || !fits(r, t)) return null
  const tasks = chain(ctx.doc?.tasks)
  const hush = (e) => e.stopPropagation()
  const there = elsewhere(t)                         // the other server's to run
  if (t.kind === 'scope') {
    const open = async (e) => {
      hush(e)
      setRefused('')
      setSending(true)
      try { await openRaw(r, t) } catch (err) { setRefused(err.message); ctx.say?.(`${r.run} · ${t.name}: ${err.message}`) }
      finally { setSending(false) }
    }
    return (
      <span className="rb-chip">
        {/* always the one word, so its width stays: pulsing while it opens, red when refused (the title and the footer say why) */}
        <button type="button" className={refused ? 'bad' : ''} aria-busy={sending} disabled={sending || !!there} title={there ? tr('rb_pipe_there', there) : refused || tr('rb_pipe_scope')} onClick={open}>scope</button>
      </span>
    )
  }
  const send = (path) => async (e) => {
    hush(e)
    setArmed(false)
    setRefused('')
    setSending(true)
    try { await call(path, { run: r.id, task: t.id }); ctx.reload?.() }
    catch (err) { setRefused(err.message); ctx.say?.(`${r.run} · ${t.name}: ${err.message}`) }
    finally { setSending(false) }
  }
  const why = waiting(r, t, tasks) || (isManager() ? '' : tr('rb_pipe_manager'))
  let run
  if (asked && want.do === 'run') {
    run = (
      <button type="button" className="run" disabled={!isManager()} title={tr('rb_pipe_asked', want.to)} onClick={send('pipeline/stop')}>
        {tr('rb_pipe_btn_asked')} <Ico name="stop" weight="fill" /></button>)
  } else if (live) {
    const far = elsewhere(t, st)
    const at = st.state === 'running' ? pct : undefined
    run = (
      <button type="button" className={at == null ? 'run' : 'run far'} style={at == null ? undefined : { '--far': `${at}%` }} disabled={!isManager() || !!st.stopping || !!asked}
        title={asked ? tr('rb_pipe_asked_stop', want.to) : far ? tr('rb_pipe_stop_there', far) : st.state === 'queued' ? tr('rb_pipe_unqueue') : tr('rb_pipe_stop')} onClick={send('pipeline/stop')}>
        {st.state === 'queued' ? tr('rb_pipe_queued') : at == null ? tr('rb_pipe_running') : `${at}%`} <Ico name="stop" weight="fill" /></button>)
  } else if (RAN.has(st.state)) {
    run = (
      <button type="button" className={armed ? 'arm' : st.state === 'ok' ? 'ok' : 'bad'} disabled={!!why}
        title={why || (armed ? tr('rb_pipe_again_sure') : `${st.state === 'ok' ? '✓' : failWhy(st)} · ${tr('rb_pipe_again')}`)}
        onClick={armed ? send('pipeline/run') : (e) => { hush(e); setArmed(true) }}>
        {armed ? tr('rb_pipe_again_q') : <><Ico name={st.state === 'ok' ? 'check' : 'x'} /> {tr('rb_pipe_btn_run')}</>}</button>)
  } else {
    run = (
      <button type="button" disabled={!!why} title={why || (there ? tr('rb_pipe_run_there', there) : tr('rb_pipe_run'))} onClick={send('pipeline/run')}>
        ▶ {tr('rb_pipe_btn_run')}</button>)
  }
  if (sending) run = <button type="button" disabled>… {tr('rb_pipe_btn_run')}</button>
  else if (refused && !live && !asked) {
    run = (
      <button type="button" className="bad" title={`${refused} · ${there ? tr('rb_pipe_run_there', there) : tr('rb_pipe_run')}`} onClick={send('pipeline/run')}>
        ⚠ {tr('rb_pipe_btn_run')}</button>)
  }
  const made = elsewhere(t, st)                      // its output is on that server's disk
  const root = !made && st.state === 'ok' && /\.root$/.test(st.output || '')
  return (
    <span className="rb-chip">
      {run}
      <button type="button" disabled={!root} title={root ? `${tr('rb_pipe_view')} — ${st.output}` : made ? tr('rb_pipe_made_there', made) : tr('rb_pipe_noview')}
        onClick={(e) => { hush(e); toViewer(st.output) }}>{tr('rb_pipe_btn_viewer')}</button>
      {!inInfo && <button type="button" title={tr('rb_pipe_info')} onClick={(e) => { hush(e); ctx.openEdit?.({ id: `pipe:${r.id}:${t.id}`, kind: 'pipe', who: r.id, task: t.id, label: `${r.run} · ${t.name}` }) }}>{tr('rb_pipe_btn_info')}</button>}
    </span>
  )
}

/** The column's own ▶ beside its name: this task for every picked run, as many at once as the settings say.
 *  Runs that ran it already are counted and the button asks again first. */
export function PipeHead({ i, h }) {
  const [armed, setArmed] = useArm()
  const t = taskAt(h.doc, i)
  if (!t || t.kind === 'scope' || !isManager()) return null
  const picked = h.picked()
  const ran = picked.filter((r) => RAN.has(r.pipe?.[t.id]?.state)).length
  const go = async (e) => {
    e.stopPropagation()
    if (!picked.length) { h.say?.(tr('rb_pipe_pick')); return }
    if (ran && !armed) { setArmed(true); return }
    setArmed(false)
    try {
      const j = await call('pipeline/queue', { runs: picked.map((r) => r.id), task: t.id })
      h.say?.(j.server ? tr('rb_pipe_asked_n', t.name, j.asked, j.server) : tr('rb_pipe_queued_n', t.name, j.queued))
      h.reload?.()
    } catch (err) { h.say?.(`${t.name}: ${err.message}`) }
  }
  return (
    <button type="button" className={`rb-head${armed ? ' arm' : ''}`} onClick={go} disabled={!picked.length}
      title={!picked.length ? tr('rb_pipe_pick') : armed ? tr('rb_pipe_again_n', ran, picked.length) : tr('rb_pipe_run_picked', picked.length)}>
      {armed ? tr('rb_pipe_again_q') : <Ico name="play" weight="fill" />}</button>
  )
}

/** The settings tab's own part: how many tasks run at once, and how many Kubernetes jobs (backend pipeline.py cap). */
export function RunSettings({ api }) {
  return <><MaxCard api={api} k="max_runs" name="rb_set_max" />{first.k8s && <MaxCard api={api} k="max_k8s" name="rb_set_max_k8s" />}<AcceptCard /></>
}
/** Whose presses run here: the other servers of this board, each on or off. Kept on this server only (backend .accept.json). */
function AcceptCard() {
  const [s, setS] = useState(null)
  const [bad, setBad] = useState('')
  useEffect(() => { call('import/sources').then(setS).catch(() => {}) }, [])
  if (!s?.others?.length) return null
  const put = (server) => async (on) => {
    setBad('')
    try { setS({ ...s, ...(await call('pipeline/accept', { server, on })) }) } catch (e) { setBad(e.message) }
  }
  return (
    <SettingCard icon="play" title={tr('rb_set_accept')} said={bad}>
      {s.others.map((o) => (
        <RackField key={o} label={tr('rb_set_accept_from', o)}>
          <RackSwitch value={(s.accepts || []).includes(o)} onChange={put(o)} label={tr('rb_set_accept_from', o)} disabled={!isManager()} />
          <span className="rl-hint">{tr('rb_set_accept_hint', o, s.server)}</span>
        </RackField>))}
    </SettingCard>
  )
}
function MaxCard({ api, k, name }) {
  const set = api.doc.settings || {}
  const now = String(set[k] || 5)
  const [v, setV] = useState(now)
  useEffect(() => setV(now), [now])
  const n = Math.floor(Number(v))
  const ok = n >= 1 && String(n) !== now
  const put = () => api.commit({ settings: { ...set, [k]: n } }, `${tr(name)} ${n}`)
  return (
    <SettingCard icon="play" title={tr('rb_set_run')} dirty={ok} onSave={put}>
      <RackField label={tr(name)}>
        <input type="number" className="rl-in" min="1" step="1" style={{ width: 70 }} value={v} aria-label={tr(name)}
          onChange={(e) => setV(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && ok) put() }} />
        <span className="rl-hint">{tr(`${name}_hint`)}</span>
      </RackField>
    </SettingCard>
  )
}

// {run} and {run:04d} in a task's paths, as the backend fills them (pipeline.py paths).
const fill = (s, run) => String(s || '').replace(/\{run(?::0?(\d+)d)?\}/g, (_, n) => String(Number(run)).padStart(Number(n || 0), '0'))
// The backend's UTC stamps, in this browser's time (sv-SE writes YYYY-MM-DD HH:MM:SS).
const when = (s) => (s && !Number.isNaN(new Date(s).getTime()) ? new Date(s).toLocaleString('sv-SE') : s || '')
const took = (a, b) => {
  if (!a || !b) return ''
  const s = Math.round((new Date(b) - new Date(a)) / 1000)
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`
}

/** What a cell's info opens: that one task's account for that run, and its output below. */
export function PipeTab({ tab, api }) {
  const p = { rec: { id: tab.who }, ctx: { ...api, say: api.setNote }, only: tab.task }
  const known = api.doc?.runs?.some((r) => r.id === tab.who) && api.doc.tasks?.some((t) => t.id === tab.task)
  if (!known) return <div className="rb-pipetab rl-dim">{tr('rb_pipe_gone')}</div>
  return <div className="rb-pipetab"><PipeInfo {...p} /><PipeLogs {...p} /></div>
}

/** The run's editor: every task (`only`: that one) — what it runs, on what, for this run, and how it went. */
export function PipeInfo({ rec: form, ctx, only }) {
  const tasks = chain(ctx?.doc?.tasks)
  // The document's copy, not the form's: `pipe` is the backend's and changes while the editor is open.
  const rec = ctx?.doc?.runs?.find((x) => x.id === form?.id) || form
  if (!rec?.id) return null
  if (!tasks.length) return <span className="rl-dim">{tr('rb_pipe_none')}</span>
  const num = String(rec.run || '').match(/\d+/)?.[0] || ''
  return (
    <div className="rb-info">
      {tasks.map((t, i) => {
        if (only ? t.id !== only : !fits(rec, t)) return null
        const st = rec.pipe?.[t.id] || {}
        const rows = t.kind === 'scope' ? [[tr('rb_t_kind'), t.kind], [tr('rb_t_input'), fill(t.input, num)]] : [
          [tr('rb_i_state'), st.state ? `${tr(`rb_st_${st.state}`)}${st.state === 'failed' && failWhy(st, true) ? ` — ${failWhy(st, true)}` : ''}` : tr('rb_st_none')],
          [tr('rb_t_kind'), t.kind], [tr('rb_t_target'), t.target],
          [tr('rb_t_input'), fill(t.input, num)], [tr('rb_t_output'), fill(t.output, num)],
          [tr('rb_t_after'), t.after], [tr('rb_t_timeout'), t.timeout ? `${t.timeout} min` : ''],
          [tr('rb_t_server'), st.server || t.server], [tr('rb_i_job'), st.job],
          [tr('rb_i_by'), st.by], [tr('rb_i_start'), when(st.at)], [tr('rb_i_end'), when(st.end)],
          [tr('rb_i_took'), took(st.at, st.end)], [tr('rb_i_exit'), st.exit ?? ''],
          [tr('rb_i_file'), st.output || ''], [tr('rb_i_why'), st.why || ''],
          [tr('rb_i_mark'), [st.adopted && tr('rb_i_adopted'), st.found && tr('rb_i_found')].filter(Boolean).join(' · ')],
        ].filter(([, v]) => v !== '' && v != null)
        return (
          <section key={t.id}>
            <h4>{t.name} <PipeCell r={rec} ctx={ctx} i={i} inInfo /> <FlowLink t={t} run={num} say={ctx.say} /></h4>
            <dl>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{String(v)}</dd></div>)}</dl>
          </section>
        )
      })}
    </div>
  )
}

// Why a ✗: stopped by someone, over its time, lost in a restart, or its exit / missing output.
// In info (`here`) the reason and the log have lines of their own.
const failWhy = (st, here = false) => [st.stopped ? tr('rb_pipe_stopped', st.stopped) : st.timeout ? tr('rb_pipe_timeout')
  : st.lost ? tr('rb_pipe_lost') : here ? '' : st.why || '', !here && tr('rb_pipe_log')].filter(Boolean).join(' · ')

/** The run's editor: the output of every task (`only`: that one) that ran for it, read again while one runs. */
export function PipeLogs({ rec: form, ctx, only }) {
  const rec = ctx?.doc?.runs?.find((x) => x.id === form?.id) || form
  const ran = chain(ctx?.doc?.tasks).filter((t) => { const s = rec?.pipe?.[t.id]?.state; return s && s !== 'queued' && (!only || t.id === only) })
  if (!rec?.id) return null
  if (!ran.length) return <span className="rl-dim">{tr('rb_pipe_nologs')}</span>
  return (
    <div className="rb-info">
      {ran.map((t) => (
        <section key={t.id}>
          <h4>{t.name} <span className="rl-dim">{tr(`rb_st_${rec.pipe[t.id].state}`)}</span></h4>
          {elsewhere(t, rec.pipe[t.id]) ? <span className="rl-dim">{tr('rb_pipe_made_there', elsewhere(t, rec.pipe[t.id]))}</span>
            : <LogView tab={{ run: rec.id, task: t.id }} live={rec.pipe[t.id].state === 'running'} />}
        </section>))}
    </div>
  )
}

/** A task's output, as the run wrote it (a view tab; read again every 3 s while `live`). It stands at
 *  the newest line and goes on with it, unless it was scrolled up to read. */
export function LogView({ tab, live = true }) {
  const [text, setText] = useState('')
  const box = useRef(null)
  const end = useRef(true)
  useLayoutEffect(() => { if (end.current && box.current) box.current.scrollTop = box.current.scrollHeight }, [text])
  useEffect(() => {
    let on = true
    const get = () => call(`pipeline/log?run=${encodeURIComponent(tab.run)}&task=${encodeURIComponent(tab.task)}`)
      .then((j) => on && setText(j.text || tr('rb_pipe_nolog'))).catch((e) => on && setText(e.message))
    get()
    const t = live ? setInterval(() => document.hidden || get(), 3000) : null
    return () => { on = false; clearInterval(t) }
  }, [tab.run, tab.task, live])
  const seen = (e) => { const b = e.currentTarget; end.current = b.scrollHeight - b.scrollTop - b.clientHeight < 20 }
  return <pre className="rb-log" ref={box} onScroll={seen}>{text}</pre>
}

/** nptool_runner's own record of its runs (its projects' ledgers), laid over `runs`: a run is its
 *  project, number and kind. What nptool owns is written again; the rest only when the run is new. */
export function mergeNp(runs, got, now = new Date().toISOString()) {
  const pad = (n) => String(n).padStart(2, '0')
  const key = (n) => (n ? `${n.project}#${n.run}#${n.kind || ''}` : '')
  const out = [...runs]
  const at = new Map(out.map((r, i) => [key(r.nptool), i]).filter(([k]) => k))
  let added = 0, updated = 0
  for (const g of [...got].sort((a, b) => a.run - b.run)) {
    const own = { size: g.size || 0, datafiles: g.output_path ? `${g.output_path}  ${g.size || 0}` : '',
      // in the order they are stored (keys sorted), so an unchanged run compares equal
      nptool: { events: g.events || '', kind: g.kind || '', project: g.project, run: g.run, status: g.status || '' } }
    const i = at.get(key(own.nptool))
    if (i == null) {
      const d = new Date(g.time_utc)
      const ok = !Number.isNaN(d.getTime())
      at.set(key(own.nptool), out.length)
      out.push({ id: crypto.randomUUID(), createdAt: now, updatedAt: now, run: String(g.run), source: 'nptool_runner',
        title: [g.label, g.kind, g.project].filter(Boolean).join(' · '),
        date: ok ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` : '',
        time: ok ? `${pad(d.getHours())}:${pad(d.getMinutes())}` : '', ...own })
      added += 1
    } else if (Object.keys(own).some((k) => JSON.stringify(out[i][k]) !== JSON.stringify(own[k]))) {
      out[i] = { ...out[i], ...own, updatedAt: now }
      updated += 1
    }
  }
  return { runs: out, added, updated }
}

/** Draws nothing: while the board follows the DAQ (or is on two servers), the open page reads the document again too, so a run
 *  the backend filled in shows by itself. Asked first, so a backend that is down is not an error on the page. */
export function KeepFresh({ reload }) {
  const now = useRef(reload)
  now.current = reload
  useEffect(() => {
    const look = () => { if (!document.hidden) call('import/sources').then((s) => { if (s.follow || s.shared) now.current?.() }).catch(() => {}) }
    const t = setInterval(look, 15000)
    document.addEventListener('visibilitychange', look)      // back on this tab: at once
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', look) }
  }, [])
  return null
}

/** The menu's: fill runs from the DAQ or the nptool_runner of this project's set, follow the DAQ,
 *  find what was made already. */
export function DaqCommands({ api }) {
  const [src, setSrc] = useState(null)
  const [busy, setBusy] = useState(false)
  const sources = JSON.stringify(api.doc?.sources || [])      // one taken off takes its button along
  useEffect(() => { call('import/sources').then(setSrc).catch(() => setSrc({})) }, [sources])
  const go = (fn) => async () => {
    setBusy(true)
    try { await fn() } catch (e) { api.setNote?.(e.message) } finally { setBusy(false) }
  }
  const pull = go(async () => {
    const j = await call('import/ganil_daq', {})
    api.setNote?.(tr('rb_daq_done', j.added, j.updated))
    api.reload?.()
  })
  const follow = go(async () => setSrc({ ...src, ...(await call('import/follow', { on: !src.follow })) }))
  const np = src?.nptool
  const pullNp = go(async () => {
    const m = mergeNp(api.doc?.runs || [], await ask(`/pp/nptool_runner/${np}/api/np/runs`))
    if (m.added || m.updated) { if (!(await api.commit({ runs: m.runs }))) return }
    api.setNote?.(tr('rb_daq_done', m.added, m.updated))
  })
  const scan = go(async () => {
    const j = await call('pipeline/scan', {})
    api.setNote?.(tr('rb_pipe_found', j.found))
    api.reload?.()
  })
  return (
    <>
      {src?.ganil_daq && <button type="button" className="rl-btn" disabled={busy} onClick={pull} title={tr('rb_daq_pull_hint')}>{tr('rb_daq_pull')}</button>}
      {src?.ganil_daq && isManager() && (
        <button type="button" className="rl-btn" disabled={busy} onClick={follow} title={tr('rb_daq_follow_hint')}>
          {src.follow ? tr('rb_daq_follow_on') : tr('rb_daq_follow_off')}</button>)}
      {np && isManager() && <button type="button" className="rl-btn" disabled={busy} onClick={pullNp} title={tr('rb_np_pull_hint')}>{tr('rb_np_pull')}</button>}
      {!!api.doc?.tasks?.length && <button type="button" className="rl-btn" disabled={busy} onClick={scan} title={tr('rb_pipe_scan_hint')}>{tr('rb_pipe_scan')}</button>}
    </>
  )
}
