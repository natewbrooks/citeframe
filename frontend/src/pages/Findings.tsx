import { useRef, useState } from 'react';
import { useDispatch } from 'react-redux';
import { useNavigate } from 'react-router';
import {
  errorMessage,
  useGetEvidenceQuery,
  useGetFindingsQuery,
  useGetSamplesQuery,
  type Finding,
  type FindingQuery,
} from '../api/client';
import { EvidenceCard } from '../components/EvidenceCard';
import { Pager } from '../components/Pager';
import { EmptyState, ErrorState, LoadingState } from '../components/StateViews';
import { setSelected } from '../selection';

const SEVERITIES = ['critical', 'high', 'medium', 'low'] as const;
const ENVIRONMENTS = ['production', 'development', 'test', 'staging'] as const;
const SOURCES = [['finding', 'Finding'], ['asset', 'Asset'], ['network', 'Network'], ['policy', 'Policy rule']] as const;

/** Deadline wording. A missing policy is unknown, not on time. */
export function overdueText(f: Pick<Finding, 'status' | 'overdue' | 'days_overdue'>): string {
  if (f.status === 'resolved') return 'Resolved';
  if (f.overdue === null) return 'Unknown';
  if (!f.overdue) return 'Not overdue';
  return `${f.days_overdue} ${f.days_overdue === 1 ? 'day' : 'days'} overdue`;
}

function EvidenceItem({ id, label }: { id: string; label: string }) {
  const { data, error, isLoading } = useGetEvidenceQuery(id);
  if (isLoading) return <LoadingState label={label} />;
  if (!data) return <ErrorState message={errorMessage(error)} />;
  return <EvidenceCard filename={`${label}: ${data.document.filename}`} locator={data.locator} content={data.content} />;
}

function Select({ label, value, options, onChange }: {
  label: string; value: string; options: readonly (readonly [string, string])[]; onChange: (v: string) => void;
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </label>
  );
}

export function Findings() {
  const navigate = useNavigate();
  const dispatch = useDispatch();
  const [filters, setFilters] = useState({ severity: '', environment: '', status: 'open', overdue: '', as_of: '' });
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<Finding | null>(null);
  const pageSize = useRef(0);
  const samples = useGetSamplesQuery();
  const query = {
    ...filters, offset, severity: filters.severity || undefined, environment: filters.environment || undefined,
    overdue: filters.overdue === '' ? undefined : filters.overdue === 'true',
    as_of: filters.as_of || undefined,
  } as FindingQuery;
  const { currentData: data, error, isFetching, refetch } = useGetFindingsQuery(query);
  if (data && offset === 0) pageSize.current = data.items.length;
  const set = (key: keyof typeof filters) => (value: string) => {
    setFilters({ ...filters, [key]: value });
    setOffset(0);
  };

  const kinds = ['findings_json', 'inventory_xlsx'];
  const explain = (samples.data?.items ?? []).filter((d) => d.is_listed && kinds.includes(d.document_kind));
  function explainResults() {
    dispatch(setSelected(explain.map((d) => d.id)));
    navigate('/');
  }

  return (
    <>
      <h1>Findings</h1>
      <form aria-label="Filters" onSubmit={(e) => e.preventDefault()}>
        <Select label="Severity" value={filters.severity} onChange={set('severity')}
          options={[['', 'All'], ...SEVERITIES.map((s) => [s, s] as const)]} />
        <Select label="Environment" value={filters.environment} onChange={set('environment')}
          options={[['', 'All'], ...ENVIRONMENTS.map((s) => [s, s] as const)]} />
        <Select label="Status" value={filters.status} onChange={set('status')}
          options={[['open', 'Open'], ['resolved', 'Resolved'], ['all', 'All']]} />
        <Select label="Overdue" value={filters.overdue} onChange={set('overdue')}
          options={[['', 'Any'], ['true', 'Overdue'], ['false', 'Not overdue']]} />
        <label>
          Deadlines as of
          <input type="date" value={filters.as_of} onChange={(e) => set('as_of')(e.target.value)} />
        </label>
      </form>
      <button type="button" disabled={!explain.length} onClick={explainResults}>Explain these results</button>
      {!data && isFetching && <LoadingState />}
      {!data && !isFetching && error && <ErrorState message={errorMessage(error)} onRetry={refetch} />}
      {data && (
        <div>
          <p>Deadlines evaluated as of {data.as_of}. {data.total} findings.</p>
          {data.items.length === 0 ? <EmptyState title="No findings match these filters" /> : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr><th>Code</th><th>Title</th><th>Asset</th><th>Severity</th><th>Discovered</th><th>Due</th><th>Deadline</th><th /></tr>
                </thead>
                <tbody>
                  {data.items.map((f) => (
                    <tr key={f.id}>
                      <td>{f.finding_code}</td>
                      <td>{f.title}</td>
                      <td>{f.asset.hostname} ({f.asset.environment})</td>
                      <td>{f.severity}</td>
                      <td>{f.discovered_on}</td>
                      <td>{f.due_on ?? 'Unknown'}</td>
                      <td>{overdueText(f)}</td>
                      <td><button type="button" onClick={() => setOpen(f)}>Evidence for {f.finding_code}</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <Pager offset={offset} pageSize={pageSize.current} shown={data.items.length} total={data.total} onOffset={setOffset} />
        </div>
      )}
      {open && (
        <aside aria-label="Evidence">
          <h2>{open.finding_code} sources</h2>
          <button type="button" onClick={() => setOpen(null)}>Close</button>
          {SOURCES.map(([key, label]) => open.sources[key] && (
            <EvidenceItem key={key} id={open.sources[key]} label={label} />
          ))}
        </aside>
      )}
    </>
  );
}
