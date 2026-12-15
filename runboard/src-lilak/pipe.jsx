/**
 * The pipeline on the runs' table — a column per task, each cell [run][viewer][info] — the run's
 * editor's account of every task, and the DAQ buttons in the menu.
 *
 *   run: ▶ never ran · ✓/✗ ran (asks before running again) · ■ while it runs or waits its turn ·
 *   greyed: not yet (the title says why). The backend decides again when it is pressed (why_not).
 */
import { useEffect, useState } from 'react'
import { tr } from 'lilak-ui/i18n.jsx'
import { PORTAL_BASE, authHeaders, isManager, linkProject, openInService } from 'racklist'

const call = async (path, body) => {
  const r = await fetch(`${PORTAL_BASE}/api/${path}`, body === undefined ? { headers: authHeaders() }
    : { method: 'POST', headers: { ...authHeaders(), 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(j.detail || `${r.status}`)
  return j
}

// While any row has a task running, the document is read again every few seconds (one timer
// for the whole table), so … turns into ✓ or ✗ by itself.
const busy = new Set()
let poll = null
const watch = (key, on, reload) => {
  if (on) busy.add(key); else busy.delete(key)
  if (busy.size && !poll) poll = setInterval(() => reload?.(), 3000)
  if (!busy.size && poll) { clearInterval(poll); poll = null }
}

const toViewer = (path) => openInService('data_viewer', linkProject('data_viewer') || 'data_viewer', `root:${path}`)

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
 *  ■ while it runs or waits its turn), viewer (its .root in data_viewer), info (the run's editor). */
export function PipeCell({ r, ctx, i }) {
  const t = taskAt(ctx.doc, i)
  const st = (t && r.pipe?.[t.id]) || {}
  const live = st.state === 'running' || st.state === 'queued'
  useEffect(() => { watch(`${r.id}:${i}`, live, ctx.reload); return () => watch(`${r.id}:${i}`, false) }, [r.id, i, live])  // eslint-disable-line react-hooks/exhaustive-deps
  const [armed, setArmed] = useArm()
  if (!t) return null
  const tasks = chain(ctx.doc?.tasks)
  const hush = (e) => e.stopPropagation()
  const send = (path) => async (e) => {
    hush(e)
    setArmed(false)
    try { await call(path, { run: r.id, task: t.id }); ctx.reload?.() }
    catch (err) { ctx.say?.(`${r.run} · ${t.name}: ${err.message}`) }
  }
  const why = waiting(r, t, tasks) || (isManager() ? '' : tr('rb_pipe_manager'))
  let run
  if (live) {
    run = (
      <button type="button" className="run" disabled={!isManager() || st.stopping}
        title={st.state === 'queued' ? tr('rb_pipe_unqueue') : tr('rb_pipe_stop')} onClick={send('pipeline/stop')}>
        {st.state === 'queued' ? tr('rb_pipe_queued') : tr('rb_pipe_running')} ■</button>)
  } else if (RAN.has(st.state)) {
    run = (
      <button type="button" className={armed ? 'arm' : st.state === 'ok' ? 'ok' : 'bad'} disabled={!!why}
        title={why || (armed ? tr('rb_pipe_again_sure') : `${st.state === 'ok' ? '✓' : failWhy(st)} · ${tr('rb_pipe_again')}`)}
        onClick={armed ? send('pipeline/run') : (e) => { hush(e); setArmed(true) }}>
        {armed ? tr('rb_pipe_again_q') : `${st.state === 'ok' ? '✓' : '✗'} ${tr('rb_pipe_btn_run')}`}</button>)
  } else {
    run = (
      <button type="button" disabled={!!why} title={why || tr('rb_pipe_run')} onClick={send('pipeline/run')}>
        ▶ {tr('rb_pipe_btn_run')}</button>)
  }
  const root = st.state === 'ok' && /\.root$/.test(st.output || '')
  return (
    <span className="rb-chip">
      {run}
      <button type="button" disabled={!root} title={root ? `${tr('rb_pipe_view')} — ${st.output}` : tr('rb_pipe_noview')}
        onClick={(e) => { hush(e); toViewer(st.output) }}>{tr('rb_pipe_btn_viewer')}</button>
      <button type="button" title={tr('rb_pipe_info')} onClick={(e) => { hush(e); ctx.openItem?.(r.id) }}>{tr('rb_pipe_btn_info')}</button>
    </span>
  )
}

/** The column's own ▶ beside its name: this task for every picked run, one after another.
 *  Runs that ran it already are counted and the button asks again first. */
export function PipeHead({ i, h }) {
  const [armed, setArmed] = useArm()
  const t = taskAt(h.doc, i)
  if (!t || !isManager()) return null
  const picked = h.picked()
  const ran = picked.filter((r) => RAN.has(r.pipe?.[t.id]?.state)).length
  const go = async (e) => {
    e.stopPropagation()
    if (!picked.length) { h.say?.(tr('rb_pipe_pick')); return }
    if (ran && !armed) { setArmed(true); return }
    setArmed(false)
    try {
      const j = await call('pipeline/queue', { runs: picked.map((r) => r.id), task: t.id })
      h.say?.(tr('rb_pipe_queued_n', t.name, j.queued))
      h.reload?.()
    } catch (err) { h.say?.(`${t.name}: ${err.message}`) }
  }
  return (
    <button type="button" className={`rb-head${armed ? ' arm' : ''}`} onClick={go}
      title={armed ? tr('rb_pipe_again_n', ran, picked.length) : tr('rb_pipe_run_picked', picked.length)}>
      {armed ? tr('rb_pipe_again_q') : '▶'}</button>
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

/** The run's editor: every task — what it runs, on what, for this run, and how it went. */
export function PipeInfo({ rec, ctx }) {
  const tasks = chain(ctx?.doc?.tasks)
  const [log, setLog] = useState('')
  if (!rec?.id) return null
  if (!tasks.length) return <span className="rl-dim">{tr('rb_pipe_none')}</span>
  const num = String(rec.run || '').match(/\d+/)?.[0] || ''
  return (
    <div className="rb-info">
      {tasks.map((t) => {
        const st = rec.pipe?.[t.id] || {}
        const rows = [
          [tr('rb_i_state'), st.state ? `${tr(`rb_st_${st.state}`)}${st.state === 'failed' ? ` — ${failWhy(st)}` : ''}` : tr('rb_st_none')],
          [tr('rb_t_kind'), t.kind], [tr('rb_t_target'), t.target],
          [tr('rb_t_input'), fill(t.input, num)], [tr('rb_t_output'), fill(t.output, num)],
          [tr('rb_t_after'), t.after], [tr('rb_t_timeout'), t.timeout ? `${t.timeout} min` : ''],
          [tr('rb_i_by'), st.by], [tr('rb_i_start'), when(st.at)], [tr('rb_i_end'), when(st.end)],
          [tr('rb_i_took'), took(st.at, st.end)], [tr('rb_i_exit'), st.exit ?? ''],
          [tr('rb_i_file'), st.output || ''], [tr('rb_i_why'), st.why || ''],
          [tr('rb_i_mark'), [st.adopted && tr('rb_i_adopted'), st.found && tr('rb_i_found')].filter(Boolean).join(' · ')],
        ].filter(([, v]) => v !== '' && v != null)
        return (
          <section key={t.id}>
            <h4>{t.name}
              {st.state && st.state !== 'queued' && (
                <button type="button" className="rl-btn" onClick={() => setLog(log === t.id ? '' : t.id)}>
                  {log === t.id ? tr('rb_pipe_log_hide') : tr('rb_pipe_log')}</button>)}
            </h4>
            <dl>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{String(v)}</dd></div>)}</dl>
            {log === t.id && <LogView tab={{ run: rec.id, task: t.id }} />}
          </section>
        )
      })}
    </div>
  )
}

// Why a ✗: stopped by someone, over its time, lost in a restart, or its exit / missing output.
const failWhy = (st) => [st.stopped ? tr('rb_pipe_stopped', st.stopped) : st.timeout ? tr('rb_pipe_timeout')
  : st.lost ? tr('rb_pipe_lost') : '', tr('rb_pipe_log')].filter(Boolean).join(' · ')

/** A task's output, as the run wrote it (a view tab). */
export function LogView({ tab }) {
  const [text, setText] = useState('')
  useEffect(() => {
    let on = true
    const get = () => call(`pipeline/log?run=${encodeURIComponent(tab.run)}&task=${encodeURIComponent(tab.task)}`)
      .then((j) => on && setText(j.text || tr('rb_pipe_nolog'))).catch((e) => on && setText(e.message))
    get()
    const t = setInterval(get, 3000)
    return () => { on = false; clearInterval(t) }
  }, [tab.run, tab.task])
  return <pre className="rb-log">{text}</pre>
}

/** The menu's: fill runs from the DAQ of this project's set, follow it, find what was made already. */
export function DaqCommands({ api }) {
  const [src, setSrc] = useState(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => { call('import/sources').then(setSrc).catch(() => setSrc({})) }, [])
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
  const scan = go(async () => {
    const j = await call('pipeline/scan', {})
    api.setNote?.(tr('rb_pipe_found', j.found))
    api.reload?.()
  })
  return (
    <>
      {src?.ganil_daq && <button type="button" className="rl-btn" disabled={busy} onClick={pull}>{tr('rb_daq_pull')}</button>}
      {src?.ganil_daq && isManager() && (
        <button type="button" className="rl-btn" disabled={busy} onClick={follow} title={tr('rb_daq_follow_hint')}>
          {src.follow ? tr('rb_daq_follow_on') : tr('rb_daq_follow_off')}</button>)}
      {!!api.doc?.tasks?.length && <button type="button" className="rl-btn" disabled={busy} onClick={scan}>{tr('rb_pipe_scan')}</button>}
    </>
  )
}
