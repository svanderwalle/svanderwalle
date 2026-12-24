import { useGet } from '../api'
import { Reliability } from '../charts/Reliability'
import { Notice } from '../components/ui'
import { midDay, num, pct, stamp } from '../format'
import type { Bucket, ModelStatus } from '../types'

const NAMES: Record<string, string> = { model: 'This model', model_uncalibrated: 'This model before calibration', last_40_games: 'Hit rate, last 40 games', last_10_and_20: 'Hit rate, last 10 and 20', minutes_x_rate: 'Recent minutes x recent rate' }

function Buckets({ rows }: { rows: Bucket[] }) {
  return (
    <div className="scroll" tabIndex={0} role="region" aria-label="Reliability by range"><table><thead><tr><th scope="col">Forecast range</th><th scope="col">Player-games</th><th scope="col">Average forecast</th><th scope="col">Actually hit</th><th scope="col">95% range</th><th scope="col">Can qualify</th></tr></thead>
      <tbody>{rows.map((b) => <tr key={b.bucket}><th scope="row">{b.bucket.replace('-', ' to ')}</th><td>{b.player_games}</td><td>{pct(b.mean_p)}</td><td>{pct(b.observed)}</td><td>{b.ci_low == null ? 'n/a' : `${pct(b.ci_low)} to ${pct(b.ci_high)}`}</td><td>{b.supported ? 'Yes' : 'No, too little or poor evidence'}</td></tr>)}</tbody></table></div>
  )
}

export function Evidence() {
  const { data, error } = useGet<ModelStatus>('/models/status')
  if (error) return <Notice tone="bad">{error.message}</Notice>
  if (!data) return <p>Loading...</p>
  const c = data.champion
  if (!c) return <><h1>Model evidence</h1><Notice tone="warn" title="No model yet">Backfill past seasons, then train. The README has both commands.</Notice></>
  const r = c.report, p = r.point
  return (
    <>
      <h1>Model evidence</h1>
      <p className="lede">{c.dataset === 'synthetic' ? 'Measured on an invented league. It shows the method works, and says nothing about real NBA accuracy.' : 'Measured on NBA games the model had not seen when it made each forecast.'}</p>
      {c.gate_passed ? <Notice title="Validation passed">It beat every simple baseline and its percentages matched what happened, within the set limits.</Notice>
        : <Notice tone="warn" title="Validation failed, so nothing can qualify"><ul>{r.gate.failures.map((f) => <li key={f}>{f}</li>)}</ul></Notice>}
      <div className="split">
        <section><h2>Do the percentages mean what they say?</h2><Reliability points={r.buckets.map((b) => ({ ...b, n: b.player_games }))} /></section>
        <section><h2>Reliability by range</h2><Buckets rows={r.buckets} /><p className="soft small">Several lines for one player in one game count once. Ranges come from resampling whole days.</p></section>
      </div>
      <section><h2>Against simpler methods</h2><p className="soft">Lower is better in every column. The final block was not used to choose the model.</p>
        <div className="scroll" tabIndex={0} role="region" aria-label="Scores"><table><thead><tr><th scope="col">Method</th><th scope="col">Brier</th><th scope="col">Log loss</th><th scope="col">Calibration error</th><th scope="col">Brier, final block</th><th scope="col">Log loss, final block</th></tr></thead>
          <tbody>{Object.entries(r.scores).map(([k, s]) => <tr key={k} className={k === 'model' ? 'lead' : ''}><th scope="row">{NAMES[k] ?? k}</th><td>{s.brier.toFixed(4)}</td><td>{s.log_loss.toFixed(4)}</td><td>{s.ece.toFixed(4)}</td><td>{r.final_block_scores[k]!.brier.toFixed(4)}</td><td>{r.final_block_scores[k]!.log_loss.toFixed(4)}</td></tr>)}</tbody></table></div></section>
      <section><h2>Typical misses</h2>
        <dl className="facts"><div><dt>PRA, average miss</dt><dd>{num(p.pra_mae, 2)} <small>(simple method {num(p.pra_mae_baseline, 2)})</small></dd></div><div><dt>Minutes, average miss</dt><dd>{num(p.minutes_mae, 2)} <small>(simple method {num(p.minutes_mae_baseline, 2)})</small></dd></div><div><dt>80% PRA ranges that held</dt><dd>{pct(p.pra_80_coverage)}</dd></div><div><dt>80% minutes ranges that held</dt><dd>{pct(p.minutes_80_coverage)}</dd></div><div><dt>CRPS</dt><dd>{num(p.crps, 2)}</dd></div></dl></section>
      <section><h2>By situation</h2>{Object.entries(r.segments).map(([k, b]) => <details key={k}><summary>{k}</summary><Buckets rows={b} /></details>)}</section>
      <section><h2>How it was tested</h2><p>Each block was forecast by a model trained only on earlier games. {r.test_player_games.toLocaleString()} player-games were scored, covering each team's top four.</p>
        <ul className="plain">{r.blocks.map((b) => <li key={b.from}>{midDay(b.from)} to {midDay(b.to)}: {b.role}</li>)}</ul></section>
      <section><h2>Versions</h2><div className="scroll" tabIndex={0} role="region" aria-label="Model versions"><table><thead><tr><th scope="col">Version</th><th scope="col">Trained</th><th scope="col">Type</th><th scope="col">State</th><th scope="col">Validation</th></tr></thead><tbody>{data.versions.map((v) => <tr key={v.version}><th scope="row">{v.version}</th><td>{stamp(v.created_at)}</td><td className="cap">{v.variant}</td><td className="cap">{v.state}</td><td>{v.gate_passed ? 'Passed' : 'Failed'}</td></tr>)}</tbody></table></div></section>
    </>
  )
}
