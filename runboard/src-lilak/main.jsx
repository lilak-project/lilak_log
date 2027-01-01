import './strings.js'
import { createRoot } from 'react-dom/client'
import { RackService, filesTab } from 'racklist'
import 'racklist/rack.css'
import './runboard.css'
import { tr } from 'lilak-ui/i18n.jsx'
import def from './def.jsx'
import { begin } from './src.jsx'
import { LogView, PipeTab, RunSettings, call } from './pipe.jsx'
import { KeepFresh, SourceCommands } from './sources.jsx'

// The runs, every file they carry (racklist/uploads.jsx), reading the sources in the menu
// and a task's output in a tab of its own (pipe.jsx).
const slots = {
  tabs: [filesTab('files', { label: tr('rb_tab_files') })],
  commands: (api) => <SourceCommands api={api} />,
  barTools: (api) => <KeepFresh reload={api.reload} />,
  settings: (api) => <RunSettings api={api} />,
  editors: { pipe: (tab, api) => <PipeTab key={tab.id} tab={tab} api={api} /> },
  views: { log: (tab) => <LogView tab={tab} /> },
}
// The board's sources decide the runs' tabs, so they are asked first (and written from the project's
// share set the first time); unanswered, the tabs come with the document.
call('import/sources').catch(() => ({})).then((s) => {
  begin(s)
  createRoot(document.getElementById('root')).render(<RackService def={def} slots={slots} />)
})
