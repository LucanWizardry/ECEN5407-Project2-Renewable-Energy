"""Inspect the original TD_model_tool battery dispatch WITHOUT running pandapower.

Place this file beside run_model.py, then run:
    python TD_battery_dispatch_audit.py
    python TD_battery_dispatch_audit.py --greedy

Requires numpy, pandas, scipy (scipy.optimize.linprog with HiGHS). The original
project's tdmodel/inputs.py performs all optimization and balancing calculations.
This script only exports and independently checks their results; it does not
repair the optimizer, add network losses, or establish grid feasibility.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
from tdmodel import inputs as I


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--greedy', action='store_true', help='Run simple sequential battery dispatch instead of LP')
    p.add_argument('--keep-step', action='store_true', help='Keep 5-minute inputs instead of hourly averages')
    args = p.parse_args()

    root = Path(__file__).resolve().parent
    inp_path = root / 'inputs'
    if not (inp_path / 'sources.csv').exists():
        raise FileNotFoundError('Place TD_battery_dispatch_audit.py beside run_model.py so ./inputs exists')

    out = root / 'outputs' / ('battery_check_greedy' if args.greedy else 'battery_check_optimized')
    out.mkdir(parents=True, exist_ok=True)

    print('Reading original workstream inputs...')
    inp = I.load_inputs(str(inp_path), keep_step=args.keep_step, log=print)
    inp['greedy'] = args.greedy
    print('Running original storage dispatch and energy balance...')
    I.balance(inp)

    src = inp['src']
    st = src[src.kind == 'storage']
    ts = inp['ts']          # Dispatch chosen by the optimizer, before balancing adjustments
    x = inp['X']            # Generation/storage output after the balance() pass
    bal = inp['balance']
    soc = inp.get('soc', pd.DataFrame(index=ts.index))
    h = inp['step_h']
    etas = {name: float(eta) for name, _, _, eta, _ in I._auto_units(inp)[1]}

    rows = []
    timeline = pd.DataFrame(index=ts.index)
    for k in ['load_mw', 'served_load_mw', 'unserved_mw', 'curtailed_mw']:
        timeline[k] = bal[k]
    timeline['post_balance_residual_mw'] = x.sum(axis=1) - bal['served_load_mw']
    timeline['all_battery_net_mw'] = 0.0

    for _, r in st.iterrows():
        name = str(r['name'])
        rating = float(r['mw'])
        capacity = float(r['mwh'])
        reserve = float(r['reserve_mwh']) if pd.notna(r['reserve_mwh']) else 0.0
        scheduled = ts[name].to_numpy(dtype=float)
        actual = x[name].to_numpy(dtype=float)
        charge = np.clip(-actual, 0, None)
        discharge = np.clip(actual, 0, None)
        charge_gwh = float(charge.sum() * h / 1000)
        discharge_gwh = float(discharge.sum() * h / 1000)
        state = soc[name].to_numpy(dtype=float) if name in soc else np.full(len(ts), np.nan)
        eta = etas.get(name, np.nan)
        # SOC[t] - SOC[t-1] = eta * charging_MW * h - discharge_MW * h / eta
        soc_residual = (state - np.roll(state, 1) -
                        h * (eta * charge - discharge / eta))
        max_soc_residual = float(np.nanmax(np.abs(soc_residual))) if len(state) else np.nan
        max_adjustment_mw = float(np.max(np.abs(scheduled - actual)))
        rows.append(dict(
            source=name,
            power_limit_mw=rating,
            energy_capacity_mwh=capacity,
            minimum_soc_mwh=reserve,
            net_energy_gwh=discharge_gwh - charge_gwh,
            charging_gwh=charge_gwh,
            discharging_gwh=discharge_gwh,
            cycling_loss_gwh=charge_gwh - discharge_gwh,
            one_way_eta_used=eta,
            soc_min_mwh=float(np.nanmin(state)),
            soc_max_mwh=float(np.nanmax(state)),
            maximum_charge_mw=float(charge.max()),
            maximum_discharge_mw=float(discharge.max()),
            max_soc_equation_residual_mwh=max_soc_residual,
            max_change_after_balancing_mw=max_adjustment_mw,
            power_limit_pass=bool(np.max(np.abs(actual)) <= rating + 1e-5),
            soc_limits_pass=bool(np.nanmin(state) >= reserve - 1e-5 and np.nanmax(state) <= capacity + 1e-5),
            soc_equation_pass=bool(max_soc_residual < 1e-4),
        ))
        timeline[name + ' power_mw'] = actual
        timeline[name + ' soc_mwh'] = state
        timeline['all_battery_net_mw'] += actual

    summary = pd.DataFrame(rows)
    summary.to_csv(out / 'battery_summary.csv', index=False)
    timeline.to_csv(out / 'battery_timeseries.csv', index_label='time')
    checks = pd.DataFrame([
        {'metric': 'dispatch_method', 'value': inp.get('dispatch_method')},
        {'metric': 'annual_customer_load_gwh', 'value': float(bal.load_mw.sum() * h / 1000)},
        {'metric': 'annual_unserved_gwh_before_network_losses', 'value': float(bal.unserved_mw.sum() * h / 1000)},
        {'metric': 'renewable_curtailment_gwh', 'value': float(bal.curtailed_mw.sum() * h / 1000)},
        {'metric': 'max_post_balance_power_mismatch_mw', 'value': float(np.abs(timeline.post_balance_residual_mw).max())},
        {'metric': 'max_battery_soc_equation_residual_mwh', 'value': float(summary.max_soc_equation_residual_mwh.max())},
        {'metric': 'network_losses_included_in_dispatch', 'value': 'NO'},
        {'metric': 'note', 'value': 'Original schedule assumes cyclic SOC; no fixed initial SOC specified'},
    ])
    checks.to_csv(out / 'run_checks.csv', index=False)

    print('\n=== STORAGE SUMMARY ===')
    print(summary[['source','charging_gwh','discharging_gwh','cycling_loss_gwh',
                   'soc_min_mwh','soc_max_mwh','power_limit_pass','soc_limits_pass',
                   'soc_equation_pass']].round(4).to_string(index=False))
    print('\n=== RUN CHECKS ===')
    print(checks.to_string(index=False))
    print('\nExports:', out)
    print('This checks energy and storage math only; it does not run the AC grid model or certify feasibility.')


if __name__ == '__main__':
    main()