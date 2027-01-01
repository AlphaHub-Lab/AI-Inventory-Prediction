import { Calculator, Sliders } from 'lucide-react'
import { StatusBadge } from '../StatusBadge'
import { formatINR } from '../../lib/format'
import type { ProductOption, WhatIfResult } from './helpers'

interface WhatIfPanelProps {
  productsList: ProductOption[]
  whatIfProduct: string
  setWhatIfProduct: (id: string) => void
  whatIfDemand: number
  setWhatIfDemand: (pct: number) => void
  whatIfPrice: number
  setWhatIfPrice: (pct: number) => void
  whatIfPromo: boolean
  setWhatIfPromo: (val: boolean) => void
  whatIfLead: number | ''
  setWhatIfLead: (val: number | '') => void
  whatIfResult: WhatIfResult | null
  simulating: boolean
  onRunSimulation: () => void
}

export default function WhatIfPanel({
  productsList,
  whatIfProduct,
  setWhatIfProduct,
  whatIfDemand,
  setWhatIfDemand,
  whatIfPrice,
  setWhatIfPrice,
  whatIfPromo,
  setWhatIfPromo,
  whatIfLead,
  setWhatIfLead,
  whatIfResult,
  simulating,
  onRunSimulation
}: WhatIfPanelProps) {
  return (
    <section className="panel" style={{ marginBottom: '1.5rem', borderLeft: '4px solid #0f766e' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: '0.75rem' }}>
        <Calculator size={20} color="#0f766e" />
        <h2 style={{ margin: 0 }}>Interactive What-If Scenario Simulator</h2>
      </div>
      <p style={{ fontSize: 13, color: '#52645c', marginBottom: '1rem' }}>
        Simulate the operational impact of demand shifts, promotional events, price adjustments, and supplier lead-time changes on inventory stockout risk, waste risk, and recommended purchase order size.
      </p>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '1rem', alignItems: 'flex-end', background: '#f4f8f6', padding: '1rem', borderRadius: 8 }}>
        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, color: '#52645c', marginBottom: 4 }}>Select Product:</label>
          <select
            aria-label="Select product for simulation"
            value={whatIfProduct}
            onChange={(e) => setWhatIfProduct(e.target.value)}
            style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #d9e3de', background: '#fff', fontSize: 13 }}
          >
            {!productsList.length && <option value="">No products available</option>}
            {productsList.map((p) => (
              <option key={p.id} value={String(p.id)}>
                {p.name} ({formatINR(p.price)})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, color: '#52645c', marginBottom: 4 }}>
            Demand Change: <strong>{whatIfDemand > 0 ? `+${whatIfDemand}%` : `${whatIfDemand}%`}</strong>
          </label>
          <div style={{ display: 'flex', gap: 4 }}>
            {[-20, -10, 10, 20, 30].map((pct) => (
              <button
                key={pct}
                type="button"
                onClick={() => setWhatIfDemand(pct)}
                style={{
                  padding: '4px 8px',
                  fontSize: 11,
                  fontWeight: 600,
                  borderRadius: 4,
                  border: 'none',
                  background: whatIfDemand === pct ? '#0f766e' : '#edf5f0',
                  color: whatIfDemand === pct ? '#fff' : '#18352d',
                  cursor: 'pointer'
                }}
              >
                {pct > 0 ? `+${pct}%` : `${pct}%`}
              </button>
            ))}
          </div>
        </div>

        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, color: '#52645c', marginBottom: 4 }}>Price Change (%):</label>
          <input
            type="number"
            aria-label="Price change percent"
            min={-50} max={100} step="0.1"
            value={whatIfPrice}
            onChange={(e) => setWhatIfPrice(Math.min(100, Math.max(-50, Number(e.target.value) || 0)))}
            placeholder="0"
            style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #d9e3de', background: '#fff', fontSize: 13 }}
          />
        </div>

        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, color: '#52645c', marginBottom: 4 }}>Lead Time Override (days):</label>
          <input
            type="number"
            aria-label="Lead time override in days"
            min="0" max="365" step="1"
            value={whatIfLead}
            onChange={(e) => setWhatIfLead(e.target.value === '' ? '' : Math.min(365, Math.max(0, Math.floor(Number(e.target.value) || 0))))}
            placeholder="Default"
            style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #d9e3de', background: '#fff', fontSize: 13 }}
          />
        </div>

        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, color: '#52645c', marginBottom: 4 }}>Promotion:</label>
          <button
            type="button"
            onClick={() => setWhatIfPromo(!whatIfPromo)}
            style={{
              width: '100%',
              padding: '6px 10px',
              borderRadius: 6,
              border: '1px solid #d9e3de',
              background: whatIfPromo ? '#0f766e' : '#fff',
              color: whatIfPromo ? '#fff' : '#18352d',
              fontSize: 13,
              fontWeight: 600,
              cursor: 'pointer'
            }}
          >
            {whatIfPromo ? 'Promotion ACTIVE (+15%)' : 'No Promotion'}
          </button>
        </div>

        <div>
          <button
            type="button"
            onClick={onRunSimulation}
            disabled={simulating || !whatIfProduct}
            className="primary-button"
            style={{ width: '100%', justifyContent: 'center' }}
          >
            <Sliders size={15} /> {simulating ? 'Simulating…' : 'Run Simulation'}
          </button>
        </div>
      </div>

      {whatIfResult && (
        <div style={{ marginTop: '1rem', padding: '1rem', background: '#eaf7f0', border: '1px solid #d9eee3', borderRadius: 8, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: '1rem' }}>
          <div>
            <span style={{ fontSize: 12, color: '#52645c', display: 'block' }}>Product Simulated</span>
            <strong style={{ fontSize: 15, color: '#17382e' }}>{whatIfResult.product}</strong>
          </div>
          <div>
            <span style={{ fontSize: 12, color: '#52645c', display: 'block' }}>Lead-Time Demand</span>
            <strong style={{ fontSize: 15, color: '#17382e' }}>{whatIfResult.forecast_demand_during_lead_time} units</strong>
          </div>
          <div>
            <span style={{ fontSize: 12, color: '#52645c', display: 'block' }}>Stockout Risk</span>
            <StatusBadge value={whatIfResult.stockout_risk} />
          </div>
          <div>
            <span style={{ fontSize: 12, color: '#52645c', display: 'block' }}>Waste Risk</span>
            <StatusBadge value={whatIfResult.waste_risk} />
          </div>
          <div>
            <span style={{ fontSize: 12, color: '#52645c', display: 'block' }}>Recommended Order</span>
            <strong style={{ fontSize: 16, color: '#0f766e' }}>{whatIfResult.recommended_order} units</strong>
          </div>
          <div>
            <span style={{ fontSize: 12, color: '#52645c', display: 'block' }}>Projected Price</span>
            <strong style={{ fontSize: 15, color: '#17382e' }}>{formatINR(whatIfResult.projected_price)}</strong>
          </div>
        </div>
      )}
    </section>
  )
}
