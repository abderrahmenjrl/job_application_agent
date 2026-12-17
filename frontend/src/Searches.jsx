import { useState } from 'react';
import { api, useApi } from './api.js';
import SearchForm from './SearchForm.jsx';

const when = (value) => (value ? new Date(value).toLocaleString() : '—');
const active = (run) => run && (run.status === 'queued' || run.status === 'running');

export default function Searches({ workerStopped }) {
  const searches = useApi('/searches', 3000);
  const runs = useApi('/runs?limit=15', 3000);
  const [editing, setEditing] = useState(null); // null, 'new' or a search
  const [error, setError] = useState(null);

  async function act(path, method) {
    setError(null);
    try {
      await api(path, { method });
    } catch (e) {
      setError(e.message);
    }
    searches.reload();
    runs.reload();
  }

  function remove(search) {
    if (window.confirm(`Delete "${search.name}" and its run history? Saved jobs are kept.`)) {
      if (editing?.id === search.id) setEditing(null);
      act(`/searches/${search.id}`, 'DELETE');
    }
  }

  return (
    <div className="page">
      {workerStopped && (
        <p className="notice">The worker is stopped, so runs will stay queued. Start it with <code>python fetch_jobs.py worker</code>.</p>
      )}
      {(error || searches.error) && <p className="error">{error || searches.error}</p>}

      <div className="row">
        <h2>Searches</h2>
        <button className="primary" onClick={() => setEditing('new')}>New search</button>
      </div>
      {editing && (
        <SearchForm key={editing === 'new' ? 'new' : editing.id}
          search={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); searches.reload(); }} />
      )}
      {searches.data?.length === 0 && <p className="muted">No searches yet.</p>}
      {searches.data?.map((s) => (
        <div className="card" key={s.id}>
          <div>
            <strong>{s.name}</strong>
            <p className="muted">
              {[s.params.searchTerm, s.params.location, s.params.siteType?.join(', ')].filter(Boolean).join(' · ')}
              {' · '}{s.every_hours ? `every ${s.every_hours} h` : 'manual'}
            </p>
            {s.last_run
              ? <p><Status value={s.last_run.status} /> {when(s.last_run.finished_at ?? s.last_run.queued_at)}
                  {s.last_run.new_count != null && ` · ${s.last_run.new_count} new`}</p>
              : <p className="muted">Never run</p>}
          </div>
          <div className="actions">
            <button className="primary" disabled={active(s.last_run)}
              onClick={() => act(`/searches/${s.id}/runs`, 'POST')}>Run now</button>
            <button onClick={() => setEditing(s)}>Edit</button>
            <button onClick={() => remove(s)}>Delete</button>
          </div>
        </div>
      ))}

      <h2>Recent runs</h2>
      {runs.error && <p className="error">{runs.error}</p>}
      <div className="scroll">
        <table>
          <thead><tr><th>Search</th><th>Status</th><th>Queued</th><th>Finished</th><th>New</th><th>Known</th><th>Errors</th></tr></thead>
          <tbody>
            {runs.data?.map((r) => (
              <tr key={r.id}>
                <td>{r.search_name}</td>
                <td><Status value={r.status} /></td>
                <td>{when(r.queued_at)}</td>
                <td>{when(r.finished_at)}</td>
                <td>{r.new_count ?? '—'}</td>
                <td>{r.known_count ?? '—'}</td>
                <td className="errors">{r.error}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Status({ value }) {
  return <span className={`status ${value}`}>{value}</span>;
}
