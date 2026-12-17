import { useState } from 'react';
import { api } from './api.js';

const SOURCES = ['linkedin', 'indeed', 'francetravail', 'glassdoor', 'greenhouse', 'lever', 'ashby'];
const NEEDS_COMPANY = ['greenhouse', 'lever', 'ashby'];

export default function SearchForm({ search, onClose, onSaved }) {
  const p = search?.params ?? {};
  const [form, setForm] = useState({
    name: search?.name ?? '',
    siteType: p.siteType ?? ['linkedin'],
    searchTerm: p.searchTerm ?? '',
    location: p.location ?? '',
    country: p.country ?? '',
    companySlug: p.companySlug ?? '',
    jobType: p.jobType ?? '',
    isRemote: p.isRemote ?? false,
    hoursOld: p.hoursOld ?? '',
    resultsWanted: p.resultsWanted ?? 25,
    linkedinFetchDescription: p.linkedinFetchDescription ?? true,
    excludeTitleTerms: (p.excludeTitleTerms ?? []).join(', '),
    every_hours: search?.every_hours ?? '',
  });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const set = (field, value) => setForm((f) => ({ ...f, [field]: value }));
  const bind = (field) => ({ value: form[field], onChange: (e) => set(field, e.target.value) });
  const check = (field) => ({ type: 'checkbox', checked: form[field], onChange: (e) => set(field, e.target.checked) });
  const needsCompany = form.siteType.some((s) => NEEDS_COMPANY.includes(s));
  const needsCountry = form.siteType.some(
    (s) => ['indeed', 'glassdoor'].includes(s)
  );
  // Keep sources saved from elsewhere that this form does not list
  const sources = [...new Set([...SOURCES, ...form.siteType])];

  async function submit(event) {
    event.preventDefault();
    if (!form.siteType.length) return setError('Choose at least one source.');
    const terms = form.excludeTitleTerms.split(',').map((t) => t.trim()).filter(Boolean);
    const params = {
      siteType: form.siteType,
      searchTerm: form.searchTerm.trim() || null,
      location: form.location.trim() || null,
      country: needsCountry
          ? form.country.trim() || null
          : null,
      companySlug: form.companySlug.trim() || null,
      jobType: form.jobType || null,
      isRemote: form.isRemote || null,
      hoursOld: form.hoursOld === '' ? null : Number(form.hoursOld),
      resultsWanted: Number(form.resultsWanted),
      linkedinFetchDescription: form.siteType.includes('linkedin') ? form.linkedinFetchDescription : null,
      excludeTitleTerms: terms.length ? terms : null,
    };
    const body = { name: form.name.trim(), params, every_hours: form.every_hours === '' ? null : Number(form.every_hours) };
    setBusy(true);
    setError(null);
    try {
      await api(search ? `/searches/${search.id}` : '/searches', { method: search ? 'PUT' : 'POST', body });
      onSaved();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit}>
      <label>Name<input required maxLength={100} {...bind('name')} /></label>
      <label>Keywords<input {...bind('searchTerm')} placeholder="software engineer" /></label>
      <label>Location<input {...bind('location')} placeholder="Lithuania" /></label>
      {needsCountry && (
          <label>
              Country (Indeed, Glassdoor)
              <input {...bind('country')} placeholder="France" />
          </label>
      )}
      <fieldset>
        <legend>Sources</legend>
        {sources.map((source) => (
          <label className="inline" key={source}>
            <input type="checkbox" checked={form.siteType.includes(source)}
              onChange={(e) => set('siteType', e.target.checked
                ? [...form.siteType, source] : form.siteType.filter((s) => s !== source))} />
            {source}
          </label>
        ))}
      </fieldset>
      <label>Company slug{needsCompany && ' (required for this source)'}
        <input required={needsCompany} {...bind('companySlug')} placeholder="stripe" /></label>
      <label>Job type
        <select {...bind('jobType')}>
          <option value="">Any</option>
          <option value="fulltime">Full time</option>
          <option value="parttime">Part time</option>
          <option value="internship">Internship</option>
          <option value="contract">Contract</option>
        </select>
      </label>
      <label>Posted within (hours)<input type="number" min="1" {...bind('hoursOld')} placeholder="168" /></label>
      <label>Results per source<input type="number" min="1" max="1000" required {...bind('resultsWanted')} /></label>
      <label>Exclude titles containing<input {...bind('excludeTitleTerms')} placeholder="senior, lead" /></label>
      <label>Repeat every (hours)<input type="number" min="1" max="720" {...bind('every_hours')} placeholder="Manual only" /></label>
      <div className="checks">
        <label className="inline"><input {...check('isRemote')} />Remote only</label>
        <label className="inline"><input {...check('linkedinFetchDescription')} />LinkedIn descriptions (slower)</label>
      </div>
      {error && <p className="error">{error}</p>}
      <div className="actions">
        <button className="primary" disabled={busy}>{search ? 'Save changes' : 'Create search'}</button>
        <button type="button" onClick={onClose}>Cancel</button>
      </div>
    </form>
  );
}
