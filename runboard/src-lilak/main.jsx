import './strings.js'
import { createRoot } from 'react-dom/client'
import { RackService, filesTab } from 'racklist'
import 'racklist/rack.css'
import './runboard.css'
import { tr } from 'lilak-ui/i18n.jsx'
import def from './def.jsx'
import { DaqCommands, LogView } from './pipe.jsx'

// The runs, every file they carry (racklist/uploads.jsx), the DAQ's buttons in the menu
// and a task's output in a tab of its own (pipe.jsx).
const slots = {
  tabs: [filesTab('files', { label: tr('rb_tab_files') })],
  commands: (api) => <DaqCommands api={api} />,
  views: { log: (tab) => <LogView tab={tab} /> },
}
createRoot(document.getElementById('root')).render(<RackService def={def} slots={slots} />)
