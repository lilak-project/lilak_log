/**
 * Columns a person makes (the "열" tab, doc.columns): a name, a type, and for a choice its options.
 * A run keeps its values in `x` = { column id: value }, so renaming or reordering a column keeps them;
 * a column deleted leaves its values in `x` unseen (made again, it is a new column).
 */
import './strings.js'
import { tr } from 'lilak-ui/i18n.jsx'
import { typeOf } from 'racklist'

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
export const userCols = Array.from({ length: SLOTS }, (_, i) => ({
  k: `x${i}`, label: `${tr('rb_col')} ${i + 1}`, edit: false,
  get: (r, ctx) => valueAt(r, colAt(ctx?.doc, i)) ?? '',
  sort: (v, ctx) => { const c = colAt(ctx?.doc, i); return c ? typeOf(fieldOf(c)).sort(v, { ...ctx, field: fieldOf(c) }) : '' },
  cell: (r, ctx) => {
    const c = colAt(ctx?.doc, i)
    if (!c) return ''
    const f = fieldOf(c)
    return typeOf(f).cell(valueAt(r, c) ?? '', { ...ctx, field: f })
  },
  col: { w: 90, min: 50, when: (_t, { doc }) => !!colAt(doc, i), label: ({ doc }) => colAt(doc, i)?.name || '' },
}))

/** The run's editor: one line per column, each with its type's own widget. */
export function ColumnValues({ value, onChange, ctx }) {
  const cols = colList(ctx?.doc)
  if (!cols.length) return <span className="rl-hint">{tr('rb_col_none')}</span>
  const x = value && typeof value === 'object' ? value : {}
  return (
    <div className="rb-info rb-cols">
      <dl>
        {cols.map((c) => {
          const f = fieldOf(c)
          const T = typeOf(f)
          const set = (v) => {
            const { [c.id]: _, ...rest } = x
            onChange(v === '' || v == null || v === false ? rest : { ...rest, [c.id]: T.tidy(v) })
          }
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
