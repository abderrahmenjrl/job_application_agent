import { useEffect, useState } from 'react';
import Markdown from 'react-markdown';
import { api, useApi } from './api.js';

const PAGE = 50;
// Job data is scraped, so only ever link to web addresses
const webUrl = (url) => (/^https?:\/\//i.test(url ?? '') ? url : null);

export default function Jobs() {
  const [days, setDays] = useState('');
  const [text, setText] = useState('');
  const [q, setQ] = useState('');
  const [offset, setOffset] = useState(0);
  const [checked, setChecked] = useState([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [selected, setSelected] = useState(null);

  useEffect(() => {
    if (text === q) return undefined;
    const timer = setTimeout(() => { setQ(text); setOffset(0); setSelected(null); }, 300);
    return () => clearTimeout(timer);
  }, [text, q]);

  const params = new URLSearchParams({ limit: PAGE, offset });
  if (days) params.set('days', days);
  if (q) params.set('q', q);
  const list = useApi(`/jobs?${params}`, 15000);
  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;

  const marked = items.filter(job => checked.includes(job.dedup_key));

  useEffect(() => {
    setChecked([]);
    setSelected(null);
    setMessage('');
  }, [offset, q, days]);

  useEffect(() => {
    if (list.data && offset && offset >= total) setOffset(Math.max(0, offset - PAGE));
  }, [list.data, offset, total]);

  async function remove(jobs) {
    const names = jobs.slice(0, 5).map(j => [j.title, j.company].filter(Boolean).join(' · '));
    if (jobs.length > 5) names.push(`… and ${jobs.length - 5} more`);
    const prompt = `Permanently delete ${jobs.length} ${jobs.length === 1 ? 'offer' : 'offers'}?\n\n${names.join('\n')}\n\nThis also deletes their evaluations, generated CVs (including local exports) and archived decisions. You cannot undo this. Future searches can collect these offers again.`;
    if (!window.confirm(prompt)) return;
    const keys = jobs.map(j => j.dedup_key);
    setBusy(true);
    setMessage('');
    try {
      await api('/jobs', { method: 'DELETE', body: { keys } });
      setSelected(key => keys.includes(key) ? null : key);
      setChecked(prev => prev.filter(key => !keys.includes(key)));
      setMessage(`Deleted ${keys.length} ${keys.length === 1 ? 'offer' : 'offers'}.`);
    } catch (e) {
      setMessage(e.message);
    } finally {
      await list.reload();
      setBusy(false);
    }
  }

  return (
    <div className="split">
      <section className="list">
        <input type="search" placeholder="Title, company, location or source" aria-label="Search jobs"
          value={text} onChange={(e) => setText(e.target.value)} />
        <label className="collected">Collected
          <select value={days} onChange={e => {
            setDays(e.target.value);
            setOffset(0);
            setSelected(null);
          }}>
            <option value="">All time</option>
            <option value="1">Last day</option>
            <option value="7">Last 7 days</option>
            <option value="30">Last 30 days</option>
          </select>
        </label>
        {message && <p role="status">{message}</p>}
        {items.length > 0 && <div className="row">
          <label className="inline">
            <input type="checkbox" disabled={busy} checked={marked.length === items.length}
              onChange={e => setChecked(e.target.checked ? items.map(j => j.dedup_key) : [])} />
            Select page
          </label>
          {marked.length > 0 && <button className="danger" disabled={busy}
            onClick={() => remove(marked)}>Delete selected ({marked.length})</button>}
        </div>}
        {list.error && <p className="error">{list.error}</p>}
        {list.data && items.length === 0 && <p className="muted">No jobs here.</p>}
        <ul>
          {items.map((job) => (
            <li key={job.dedup_key} className="job-row">
              <input type="checkbox" aria-label={`Select ${job.title} at ${job.company || 'unknown company'}`}
                checked={checked.includes(job.dedup_key)} disabled={busy}
                onChange={e => setChecked(e.target.checked
                  ? [...checked, job.dedup_key] : checked.filter(key => key !== job.dedup_key))} />
              <button className={selected === job.dedup_key ? 'job active' : 'job'}
                onClick={() => setSelected(job.dedup_key)}>
                <strong>{job.title}</strong>
                <span>{[job.company, job.location].filter(Boolean).join(' · ')}</span>
                <small>{job.date_posted ? `Posted ${job.date_posted}` : 'Date unknown'} · {job.source || 'Unknown source'}</small>
                <small>Collected {new Date(job.first_seen).toLocaleDateString()}</small>
              </button>
            </li>
          ))}
        </ul>
        {total > 0 && (
          <div className="pager">
            <button disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>Previous</button>
            <span>{offset + 1}–{offset + items.length} of {total}</span>
            <button disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next</button>
          </div>
        )}
      </section>
      <section className="detail">
        {selected
          ? <JobDetail key={selected} jobKey={selected} onDelete={remove} busy={busy} />
          : <p className="muted">Select a job to read it.</p>}
      </section>
    </div>
  );
}

export function JobDetail({ jobKey, onDelete, busy }) {
  const path = `/job?key=${encodeURIComponent(jobKey)}`;
  const { data: job, error } = useApi(path);
  if (error) return <p className="error">{error}</p>;
  if (!job) return <p className="muted">Loading…</p>;
  const link = webUrl(job.raw?.applyUrl) ?? webUrl(job.raw?.jobUrlDirect) ?? webUrl(job.url);

  return (
    <article>
      <h2>{job.title}</h2>
      <p className="muted">{[job.company, job.location, job.source].filter(Boolean).join(' · ')}</p>
      <div className="row">
        {link && <a href={link} target="_blank" rel="noreferrer">Open posting ↗</a>}
        {onDelete && <button className="danger" disabled={busy}
          onClick={() => onDelete([job])}>Delete permanently</button>}
      </div>
      <div className="description">
        {job.description
          ? <Markdown components={{ img: () => null }}>{job.description}</Markdown>
          : <p className="muted">No description was fetched for this job.</p>}
      </div>
    </article>
  );
}
