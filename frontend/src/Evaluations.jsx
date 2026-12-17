import { useState } from 'react';
import { api, useApi } from './api.js';
import { JobDetail } from './Jobs.jsx';

function Report({ result }) {
  const { evaluation: e, error, status, session_id, evaluated_at } = result;
  if (!e) return <p className={error ? 'notice' : 'muted'}>{status} {error}</p>;
  const fields = [
    ['Deal breakers', e.deal_breakers], ['Matching skills', e.matching_skills],
    ['Missing requirements', e.missing_required_skills], ['Optional gaps', e.missing_optional_skills],
    ['Uncertainties', e.uncertainties], ['Relevant projects', e.relevant_project_ids],
  ];
  return <article className="report">
    <small>Session #{session_id} · {new Date(evaluated_at).toLocaleString()}</small>
    <h2>{e.match_score}/100 · {e.recommendation.replaceAll('_', ' ')}</h2>
    <p>{e.summary}</p>
    <div className="actions">
      {[['Consulting firm', e.consulting_firm], ['Agency posting', e.recruiting_agency_posting]].map(
        ([name, value]) => <span key={name} className={value === 'yes' ? 'status partial' : 'muted'}>{name}: {value}</span>)}
    </div>
    {fields.map(([name, values]) => values.length > 0 &&
      <p key={name}><strong>{name}</strong> · {values.join(', ')}</p>)}
  </article>;
}

function GenerateCV({ result, onGenerated }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function generate() {
    if (!window.confirm('Generate a CV for this evaluation regardless of score or deal breakers? This sends the posting, assessment, projects and skills to OpenAI. API charges may apply.')) return;
    setBusy(true);
    try {
      const session = await api('/cvs', { method: 'POST', body: { evaluation_id: result.id } });
      onGenerated(session.id);
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  }
  return <div className="cv-action">
    <button className="primary" disabled={busy} onClick={generate}>{busy ? 'Queuing…' : 'Generate CV'}</button>
    {error && <span className="error">{error}</span>}
  </div>;
}

export default function Evaluations({ onGenerated }) {
  const { data, error, reload } = useApi('/evaluations', 5000);
  const [limit, setLimit] = useState(10);
  const [session, setSession] = useState('');
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const current = data?.sessions.find(s => String(s.id) === session);
  const list = useApi('/evaluations/results?offset=' + offset + (session ? '&session=' + session : ''), 5000);
  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const active = items.find(i => i.id === selected) ?? items[0];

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
      const queued = await api('/evaluations', { method: 'POST', body: { limit: Number(limit) } });
      show(String(queued.id));
      await reload();
    } catch (e) {
      setFailure(e.message);
    } finally {
      setBusy(false);
    }
  }

  return <div className="split">
    <section className="list">
      <h2>AI evaluations</h2>
      {data && <>
        <div className="row">
          <strong>{data.eligible} eligible</strong>
          <span className={'health ' + (data.worker ? 'ok' : 'wait')}>{data.worker ? 'Evaluator online' : 'Evaluator offline'}</span>
        </div>
        <p className="muted">New jobs with descriptions are evaluated automatically while the worker runs. API charges apply. {data.missing} without descriptions.</p>
        <form className="launch" onSubmit={launch}>
          <label>Job limit<input type="number" min="1" max="500" required value={limit} onChange={e => setLimit(e.target.value)} /></label>
          <button className="primary" disabled={busy || !data.eligible}>{busy ? 'Queuing…' : 'Start manual session'}</button>
          <small>Queues up to {Math.min(data.eligible, Math.max(0, Number(limit)))} jobs. Sends your CV, projects, preferences and job details to OpenAI ({data.model}). API charges apply.</small>
          {!data.worker && <small>Queued sessions wait for <code>python evaluate_jobs.py</code>.</small>}
        </form>
        <label>Results
          <select value={session} onChange={e => show(e.target.value)}>
            <option value="">All completed evaluations</option>
            {data.sessions.map(s => <option key={s.id} value={s.id}>{s.automatic ? 'Auto ' : ''}#{s.id} · {new Date(s.created_at).toLocaleString()} · {s.total} jobs</option>)}
          </select>
        </label>
        {current && <div aria-live="polite">
          <progress max={current.total} value={current.completed + current.failed} />
          <small>{current.completed} completed · {current.processing} running · {current.total-current.completed-current.failed-current.processing} pending · {current.failed} failed</small>
        </div>}
      </>}
      {(failure || error || list.error) && <p className="error">{failure || error || list.error}</p>}
      <p className="muted">{total} results · Highest score first</p>
      <ul>{items.map(i => <li key={i.id}>
        <button className={'job ' + (active?.id === i.id ? 'active' : '')} onClick={() => setSelected(i.id)}>
          <strong>{i.job.title}</strong>
          <span>{[i.job.company, i.job.location].filter(Boolean).join(' · ')}</span>
          <b>{i.evaluation ? i.evaluation.match_score + '/100 · ' + i.evaluation.recommendation.replaceAll('_', ' ') : i.status}</b>
          {i.evaluation?.consulting_firm === 'yes' && <small className="status partial">Consulting firm</small>}
          {i.evaluation?.recruiting_agency_posting === 'yes' && <small className="status partial">Agency posting</small>}
        </button>
      </li>)}</ul>
      {total > 50 && <div className="pager">
        <button disabled={!offset} onClick={() => show(session, offset-50)}>Previous</button>
        <span>{offset+1}–{offset+items.length} of {total}</span>
        <button disabled={offset+50 >= total} onClick={() => show(session, offset+50)}>Next</button>
      </div>}
    </section>
    <section className="detail" key={active?.id}>
      {active ? <>
        <Report result={active} />
        {active.evaluation && <GenerateCV result={active} onGenerated={onGenerated} />}
        <p className="muted">Current posting · May have changed since this session</p>
        <JobDetail jobKey={active.job_key} />
      </> : <p className="muted">{list.data ? 'New evaluations will appear here automatically.' : 'Loading evaluations…'}</p>}
    </section>
  </div>;
}
