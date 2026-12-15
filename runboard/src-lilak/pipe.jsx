/**
 * The run's pipeline on its row, and the DAQ buttons in the menu.
 *
 *   [▶ reco] may run now  ·  [… reco] running  ·  [✓ reco] done (its log; ▦ its .root in data_viewer)
 *   [✗ reco] went wrong (its log)  ·  [reco] greyed: not yet (the title says why — the task before it,
 *   its input). The backend decides again when it is pressed (pipeline.py why_not).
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

export function PipeCell({ r, ctx }) {
  const tasks = chain(ctx.doc?.tasks)
  if (!tasks.length) return null
  const stop = (e) => e.stopPropagation()
  const run = (t) => async (e) => {
    stop(e)
    try { await call('pipeline/run', { run: r.id, task: t.id }); ctx.reload?.() }
    catch (err) { ctx.say?.(`${t.name}: ${err.message}`) }
  }
  const halt = (t) => async (e) => {
    stop(e)
    try { await call('pipeline/stop', { run: r.id, task: t.id }); ctx.reload?.() }
    catch (err) { ctx.say?.(`${t.name}: ${err.message}`) }
  }
  const log = (t) => (e) => {
    stop(e)
    ctx.openTab?.({ id: `log:${r.id}:${t.id}`, kind: 'view', view: 'log', label: `${r.run} · ${t.name}`, run: r.id, task: t.id })
  }
  return (
    <span className="rb-pipe">
      {tasks.map((t) => {
        const st = r.pipe?.[t.id] || {}
        if (st.state === 'running') return (
          <span key={t.id} className="rb-chip run">
            <button type="button" onClick={log(t)} title={tr('rb_pipe_log')}>… {t.name}</button>
            {isManager() && !st.stopping && <button type="button" title={tr('rb_pipe_stop')} onClick={halt(t)}>■</button>}
          </span>)
        if (st.state === 'ok') return (
          <span key={t.id} className="rb-chip ok">
            <button type="button" onClick={st.found ? stop : log(t)} title={st.output || ''}>✓ {t.name}</button>
            {/\.root$/.test(st.output || '') && <button type="button" title={tr('rb_pipe_view')} onClick={(e) => { stop(e); toViewer(st.output) }}>▦</button>}
          </span>)
        if (st.state === 'failed') return (
          <span key={t.id} className="rb-chip bad">
            <button type="button" onClick={log(t)} title={failWhy(st)}>✗ {t.name}</button>
            {isManager() && <button type="button" title={tr('rb_pipe_again')} onClick={run(t)}>↻</button>}
          </span>)
        const why = waiting(r, t, tasks) || (isManager() ? '' : tr('rb_pipe_manager'))
        return <button key={t.id} type="button" className="rb-chip" disabled={!!why} title={why || tr('rb_pipe_run')} onClick={run(t)}>▶ {t.name}</button>
      })}
    </span>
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
