import CVs from './CVs.jsx';
import Evaluations from './Evaluations.jsx';
import { useState } from 'react';
import { useApi } from './api.js';
import Jobs from './Jobs.jsx';
import Searches from './Searches.jsx';

export default function App() {
  const [tab, setTab] = useState('jobs');
  const [cvSession, setCvSession] = useState('');
  function viewCVs(id) {
    setCvSession(String(id));
    setTab('cvs');
  }
  const health = useApi('/health', 5000);

  let state = ['wait', 'Connecting'];
  if (health.error) state = ['bad', 'API unreachable'];
  else if (health.data) state = health.data.worker ? ['ok', 'Collector running'] : ['wait', 'Collector stopped'];

  return (
    <>
      <header>
        <h1>Job dashboard</h1>
        <nav>
          {['jobs', 'evaluations', 'cvs', 'searches'].map((name) => (
            <button key={name} className={tab === name ? 'tab active' : 'tab'} onClick={() => name === 'cvs' ? viewCVs('') : setTab(name)}>
              {name === 'cvs' ? 'CVs' : name[0].toUpperCase() + name.slice(1)}
            </button>
          ))}
        </nav>
        <span className={`health ${state[0]}`}>{state[1]}</span>
      </header>
      <main>
        {tab === 'evaluations' && <Evaluations onGenerated={viewCVs} />}
        {tab === 'jobs' && <Jobs />}
        {tab === 'cvs' && <CVs initialSession={cvSession} />}
        {tab === 'searches' && <Searches workerStopped={health.data?.worker === false} />}
      </main>
    </>
  );
}
