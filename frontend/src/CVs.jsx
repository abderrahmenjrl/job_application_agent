import { useState } from 'react';
import { api, BASE, useApi } from './api.js';

function LocalFile({ path }) {
  const [message, setMessage] = useState('');
  async function copy() {
    try {
      await navigator.clipboard.writeText(path);
      setMessage('Copied');
    } catch {
      setMessage('Select the path and copy it manually.');
    }
  }
  return <div className="cv-path">
    <label>Local PDF<input readOnly value={path} onFocus={e => e.target.select()} /></label>
    <button onClick={copy}>Copy path</button>
    <small role="status">{message}</small>
  </div>;
}

function Preview({ cv }) {
  const file = BASE + '/cvs/' + cv.id + '/file';
  return <>
    <div className="row">
      <div>
        <small className="muted">Session #{cv.session_id} · Evaluation #{cv.evaluation_id} · {cv.model}</small>
        <h2>{cv.title}{cv.company && ' · ' + cv.company}</h2>
      </div>
      {cv.rendered && <div className="actions">
        <a href={file} target="_blank" rel="noreferrer">Open PDF ↗</a>
        <a href={file + '?download=true'}>Download PDF</a>
        <a href={file + '?tex=true'}>LaTeX</a>
      </div>}
    </div>
    {cv.error && <p className="notice">{cv.error}</p>}
    {cv.export_error && <p className="notice">{cv.export_error}</p>}
    {cv.pdf_path && <LocalFile key={cv.pdf_path} path={cv.pdf_path} />}
    {cv.rendered ? <>
      <details className="cv-content">
        <summary>1 page · {cv.rendered.projects.length} projects · {cv.rendered.skills.length} skills</summary>
        <p>{cv.rendered.skills.join(' · ')}</p>
        <ul>{cv.rendered.projects.map(p => <li key={p.project_id}>
          <small className="muted">{p.project_id}{p.compact && ' · compact'}</small>
          <p>{p.text.split('**').map((part, i) => i % 2 ? <strong key={i}>{part}</strong> : part)}</p>
        </li>)}</ul>
      </details>
      <iframe className="cv-preview" title="Generated CV" src={file} />
    </> : <p className="muted">{cv.status === 'failed'
      ? 'After fixing the issue, queue this evaluation again. Saved wording is reused when possible.'
      : cv.status === 'processing' ? 'Preparing a one-page CV…' : 'Waiting for the CV worker…'}</p>}
  </>;
}

export default function CVs({ initialSession }) {
  const [session, setSession] = useState(initialSession);
  const [limit, setLimit] = useState(5);
  const [threshold, setThreshold] = useState(50);
  const [selected, setSelected] = useState(null);
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const query = new URLSearchParams({ threshold: Math.max(0, Math.min(99, Math.trunc(threshold))), offset });
  if (session) query.set('session', session);
  const { data, error } = useApi('/cvs?' + query, 4000);
  const sessions = data?.sessions ?? [];
  const items = data?.items ?? [];
  const active = items.find(i => i.id === selected) ?? items[0];
  const current = sessions.find(s => String(s.id) === session);
  const total = current?.total ?? sessions.reduce((n, s) => n + s.total, 0);

  function show(id, start = 0) {
    setSession(id);
    setOffset(start);
    setSelected(null);
  }

  async function launch(event) {
    event.preventDefault();
    setBusy(true);
    setFailure('');
    try {
      const queued = await api('/cvs', { method: 'POST', body: { threshold: Number(threshold), limit: Number(limit) } });
      show(String(queued.id));
    } catch (e) {
      setFailure(e.message);
    } finally {
      setBusy(false);
    }
  }

  return <div className="split">
    <section className="list">
      <div className="row">
        <h2>Tailored CVs</h2>
        {data && <span className={'health ' + (data.worker ? 'ok' : 'wait')}>{data.worker ? 'Worker online' : 'Worker offline'}</span>}
      </div>
      <p className="muted">The worker automatically generates CVs for new evaluations above 50 with no deal breakers. API charges may apply.</p>
      <form className="cv-batch" onSubmit={launch}>
        <strong style={{ gridColumn: "1 / -1" }}>Manual batch</strong>
        <label>Score above<input type="number" min="0" max="99" required value={threshold}
          onChange={e => setThreshold(e.target.value)} /></label>
        <label>CV limit<input type="number" min="1" max="100" required value={limit}
          onChange={e => setLimit(e.target.value)} /></label>
        <small>Latest completed evaluation per job, highest scores first. Excludes deal breakers and existing CVs for the same inputs.</small>
        <button className="primary" disabled={busy || !data?.eligible}>
          {busy ? 'Queuing…' : 'Generate batch'} {data && '· ' + data.eligible + ' eligible'}
        </button>
        <small>Sends postings, assessments, skills and projects to OpenAI ({data?.model}). API charges may apply.</small>
        {data && !data.worker && <small>Queued CVs wait for <code>python -m cv_generation.worker</code>.</small>}
      </form>
      {(error || failure) && <p role="alert" className="error">{error || failure}</p>}
      <label>Generation history
        <select value={session} onChange={e => show(e.target.value)}>
          <option value="">All sessions</option>
          {sessions.map(s => <option key={s.id} value={s.id}>{s.automatic ? 'Auto ' : ''}#{s.id} · {new Date(s.created_at).toLocaleString()} · {s.completed}/{s.total} ready</option>)}
        </select>
      </label>
      {current && <p role="status">{current.completed} ready · {current.total-current.completed-current.failed} in queue · {current.failed} failed</p>}
      <ul>{items.map(cv => <li key={cv.id}>
        <button className={'job ' + (active?.id === cv.id ? 'active' : '')} onClick={() => setSelected(cv.id)}>
          <strong>{cv.title}</strong>
          <span>{cv.company} · {cv.score}/100</span>
          <div className="row"><small>CV #{cv.id}</small>
            <b className={'status ' + (cv.rendered ? 'succeeded' : cv.status)}>{cv.rendered ? 'Ready' : cv.status}</b>
          </div>
        </button>
      </li>)}</ul>
      {(total > 50 || offset > 0) && <div className="pager">
        <button disabled={!offset} onClick={() => show(session, offset-50)}>Previous</button>
        <button disabled={offset+50 >= total} onClick={() => show(session, offset+50)}>Next</button>
      </div>}
    </section>
    <section key={active?.id} className="detail">
      {active ? <Preview cv={active} /> : <p className="muted">{data ? 'Generated CVs will appear here automatically.' : 'Loading CVs…'}</p>}
    </section>
  </div>;
}
