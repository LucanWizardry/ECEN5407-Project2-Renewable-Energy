"""Export a shareable hourly dispatch CSV and publication-ready dispatch-stack figures.

Place next to run_model.py, then run:
    python make_results.py
    python make_results.py --start 2012-08-12 --days 7

The script re-runs the model's year-ahead dispatch (same as run_model.py --coverage),
without performing the AC network power flow. All MW columns are hourly-average MW.
Storage discharge is positive; storage charging is exported as a positive magnitude
in *_charge_mw columns. The detailed per-source CSV retains signed storage MW.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
from tdmodel import inputs as I  # noqa: E402


def clean_header(text: str) -> str:
    return re.sub(r'_+', '_', re.sub(r'[^a-z0-9]+', '_', str(text).lower())).strip('_')


def source_names(src: pd.DataFrame, kinds: tuple[str, ...]) -> list[str]:
    return src.loc[src['kind'].isin(kinds), 'name'].tolist()


def sum_positive(frame: pd.DataFrame, names: list[str]) -> pd.Series:
    return frame[names].clip(lower=0).sum(axis=1) if names else pd.Series(0.0, index=frame.index)


def sum_charging(frame: pd.DataFrame, names: list[str]) -> pd.Series:
    return (-frame[names].clip(upper=0)).sum(axis=1) if names else pd.Series(0.0, index=frame.index)


def aggregate(inp: dict) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Export actual balanced dispatch, NOT raw pre-curtailment generation."""
    src, X, bal = inp['src'], inp['X'], inp['balance']
    pump = src.loc[(src['kind'] == 'storage') &
                   (src['type'].astype(str).str.lower().str.contains('pumped')), 'name'].tolist()
    batteries = [n for n in source_names(src, ('storage', 'home_battery')) if n not in pump]
    wind = source_names(src, ('wind',))
    solar_utility = source_names(src, ('solar',))
    solar_residential = source_names(src, ('residential_solar',))
    firm = source_names(src, ('dispatchable', 'hydro'))
    dr = source_names(src, ('demand_response',))

    recognized = set(pump + batteries + wind + solar_utility + solar_residential + firm + dr)
    other = [n for n in src.name if n in X and n not in recognized]
    other_active = [n for n in other if X[n].abs().max() > 1e-7]
    if other_active:
        raise RuntimeError('Unrecognized active source types; update grouping: ' + str(other_active))

    d = pd.DataFrame(index=X.index)
    d.index.name = 'time'
    d['load_mw'] = bal['load_mw']
    d['served_load_mw'] = bal['served_load_mw']
    d['unserved_mw'] = bal['unserved_mw']
    d['wind_mw'] = sum_positive(X, wind)
    d['utility_solar_mw'] = sum_positive(X, solar_utility)
    d['residential_solar_mw'] = sum_positive(X, solar_residential)
    d['renewable_gas_mw'] = sum_positive(X, firm)
    d['pumped_hydro_discharge_mw'] = sum_positive(X, pump)
    d['pumped_hydro_charge_mw'] = sum_charging(X, pump)
    d['bess_discharge_mw'] = sum_positive(X, batteries)
    d['bess_charge_mw'] = sum_charging(X, batteries)
    d['demand_response_mw'] = sum_positive(X, dr)
    d['renewable_curtailment_mw'] = bal['curtailed_mw']
    # Curtailment is reconstructed separately from inp['curt_by_source'] below.
    d['storage_charge_mw'] = d['pumped_hydro_charge_mw'] + d['bess_charge_mw']
    d['solar_total_mw'] = d['utility_solar_mw'] + d['residential_solar_mw']
    d['physical_generation_mw'] = (d['wind_mw'] + d['solar_total_mw'] +
                                    d['renewable_gas_mw'] + d['pumped_hydro_discharge_mw'] +
                                    d['bess_discharge_mw'])
    d['total_required_including_charge_mw'] = d['served_load_mw'] + d['storage_charge_mw']
    # DR is load reduction, not physical electricity generation; it closes the model's balance.
    d['supply_including_demand_response_mw'] = d['physical_generation_mw'] + d['demand_response_mw']
    d['balance_residual_mw'] = (d['supply_including_demand_response_mw'] -
                                d['total_required_including_charge_mw'])

    soc = inp.get('soc', pd.DataFrame(index=X.index))
    d['pumped_hydro_soc_mwh'] = soc[pump].sum(axis=1) if pump else 0.0
    d['bess_soc_mwh'] = soc[batteries].sum(axis=1) if batteries else 0.0

    # Original names are preserved for colleagues who need individual-unit schedules.
    individual = X.copy()
    individual.index.name = 'time'

    # Add total hourly grid load as the first column
    individual.insert(0, 'load_mw', d['load_mw'])

    largest = float(d['balance_residual_mw'].abs().max())
    if largest > 0.02:
        raise RuntimeError(f'Hourly energy balance not closed: maximum residual {largest:.3f} MW. '
                           'Check source grouping and load adjustment before sharing results.')
    info = {'batteries': batteries, 'pump': pump, 'wind': wind,
            'utility_solar': solar_utility, 'residential_solar': solar_residential,
            'firm': firm, 'demand_response': dr}
    return d, individual, info


def curtailment_analysis(inp: dict, d: pd.DataFrame, info: dict, out: Path) -> dict:
    """Track VRE curtailment only (wind, utility PV, residential PV).

    `inp['curt_by_source']` is the curtailment actually applied during
    `I.balance()`, so these columns are consistent with post-curtailment X.
    Do not confuse curtailed generation with storage charging or with
    dispatchable-plant reductions.
    """
    raw = inp['ts']
    curt_all = inp['curt_by_source'].reindex(d.index).fillna(0.0)
    groups = {
        'wind': info['wind'],
        'utility_solar': info['utility_solar'],
        'residential_solar': info['residential_solar'],
    }
    source_list = [name for names in groups.values() for name in names]
    curtail_source = curt_all.reindex(columns=source_list, fill_value=0.0).clip(lower=0)
    curtail_source.index.name = 'time'
    curtail_source.reset_index().to_csv(
        out / 'curtailment_by_source_hourly.csv', index=False, float_format='%.6f')

    h = float(inp['step_h'])
    annual_factor = 8760.0 / (len(d) * h)
    summary_rows = []
    for category, names in groups.items():
        d[f'{category}_curtailment_mw'] = curtail_source[names].sum(axis=1) if names else 0.0
        d[f'{category}_available_mw'] = raw[names].clip(lower=0).sum(axis=1) if names else 0.0
        for name in names:
            available_mwh = float(raw[name].clip(lower=0).sum()) * h
            curtailed_mwh = float(curtail_source[name].sum()) * h
            summary_rows.append({
                'source': name,
                'category': category,
                'available_energy_gwh_2012': available_mwh / 1000.0,
                'curtailed_energy_gwh_2012': curtailed_mwh / 1000.0,
                'curtailed_energy_gwh_8760_equiv': curtailed_mwh / 1000.0 * annual_factor,
                'curtailment_pct_of_available': 100.0 * curtailed_mwh / available_mwh if available_mwh > 0 else 0.0,
                'hours_with_curtailment': int((curtail_source[name] > 0.01).sum()) * h,
                'peak_curtailed_power_mw': float(curtail_source[name].max()),
            })
    source_summary = pd.DataFrame(summary_rows)
    source_summary.to_csv(out / 'curtailment_by_source_summary.csv', index=False, float_format='%.5f')

    categories = ['wind', 'utility_solar', 'residential_solar']
    d['renewable_curtailment_by_source_mw'] = sum(
        (d[f'{cat}_curtailment_mw'] for cat in categories), start=pd.Series(0.0, index=d.index))
    diff = (d['renewable_curtailment_mw'] - d['renewable_curtailment_by_source_mw']).abs().max()
    if diff > 0.02:
        raise RuntimeError(f'Per-source VRE curtailment does not reconcile with model total: {diff:.4f} MW')

    monthly = pd.DataFrame(index=d.resample('MS').size().index)
    daily = pd.DataFrame(index=d.resample('D').size().index)
    for category in categories:
        monthly[f'{category}_curtailment_gwh'] = d[f'{category}_curtailment_mw'].resample('MS').sum() * h / 1000.0
        monthly[f'{category}_available_gwh'] = d[f'{category}_available_mw'].resample('MS').sum() * h / 1000.0
        daily[f'{category}_curtailment_mwh'] = d[f'{category}_curtailment_mw'].resample('D').sum() * h
    monthly['total_curtailment_gwh'] = monthly[[f'{c}_curtailment_gwh' for c in categories]].sum(axis=1)
    monthly['total_available_gwh'] = monthly[[f'{c}_available_gwh' for c in categories]].sum(axis=1)
    monthly['curtailment_pct_of_available'] = np.where(
        monthly['total_available_gwh'] > 0,
        100 * monthly['total_curtailment_gwh'] / monthly['total_available_gwh'], 0.0)
    monthly['hours_with_curtailment'] = (d['renewable_curtailment_mw'] > .01).resample('MS').sum() * h
    daily['total_curtailment_mwh'] = daily[[f'{c}_curtailment_mwh' for c in categories]].sum(axis=1)
    monthly.index.name = 'month'
    daily.index.name = 'date'
    monthly.reset_index().assign(month=lambda a: a.month.dt.strftime('%Y-%m')).to_csv(
        out / 'curtailment_monthly.csv', index=False, float_format='%.5f')
    daily.reset_index().assign(date=lambda a: a.date.dt.strftime('%Y-%m-%d')).to_csv(
        out / 'curtailment_daily.csv', index=False, float_format='%.5f')

    hourly = d['renewable_curtailment_mw']
    peak_hour = hourly.idxmax()
    peak_day = daily['total_curtailment_mwh'].idxmax()
    peak_month = monthly['total_curtailment_gwh'].idxmax()
    win = int(round(7 * 24 / h))
    rolling_mwh = hourly.rolling(win, min_periods=win).sum() * h
    peak_week_end = rolling_mwh.idxmax()
    peak_week_start = peak_week_end - pd.Timedelta(hours=(win - 1) * h)
    vre_energy_mwh = sum(float(d[f'{cat}_available_mw'].sum()) * h for cat in categories)
    curtailed_mwh = float(hourly.sum()) * h
    worst = {
        'annualized_curtailment_gwh': curtailed_mwh * annual_factor / 1000,
        'actual_2012_curtailment_gwh': curtailed_mwh / 1000,
        'curtailed_pct_of_potential': 100 * curtailed_mwh / vre_energy_mwh if vre_energy_mwh else 0.,
        'curtailment_hours': int((hourly > .01).sum()) * h,
        'highest_hour_time': peak_hour,
        'highest_hour_mw': float(hourly.loc[peak_hour]),
        'highest_day_date': peak_day,
        'highest_day_mwh': float(daily.at[peak_day, 'total_curtailment_mwh']),
        'highest_week_start': peak_week_start,
        'highest_week_end': peak_week_end,
        'highest_week_mwh': float(rolling_mwh.loc[peak_week_end]),
        'highest_month': peak_month,
        'highest_month_gwh': float(monthly.at[peak_month, 'total_curtailment_gwh']),
        'wind_annualized_gwh': float(d['wind_curtailment_mw'].sum()) * h * annual_factor / 1000,
        'utility_solar_annualized_gwh': float(d['utility_solar_curtailment_mw'].sum()) * h * annual_factor / 1000,
        'residential_solar_annualized_gwh': float(d['residential_solar_curtailment_mw'].sum()) * h * annual_factor / 1000,
    }
    report_metrics = [
        ('renewable_curtailment_2012', worst['actual_2012_curtailment_gwh'], 'GWh over 8784h'),
        ('renewable_curtailment_annualized', worst['annualized_curtailment_gwh'], 'GWh/8760h'),
        ('wind_curtailment', worst['wind_annualized_gwh'], 'GWh/8760h'),
        ('utility_solar_curtailment', worst['utility_solar_annualized_gwh'], 'GWh/8760h'),
        ('residential_solar_curtailment', worst['residential_solar_annualized_gwh'], 'GWh/8760h'),
        ('renewable_curtailment_share_of_available', worst['curtailed_pct_of_potential'], '%'),
        ('curtailment_hours', worst['curtailment_hours'], '2012 hours'),
        ('worst_curtailment_hour', peak_hour.isoformat(sep=' '), '2012 local model time'),
        ('worst_curtailment_hour_mw', worst['highest_hour_mw'], 'MW'),
        ('worst_curtailment_day', str(peak_day.date()), '2012 model date'),
        ('worst_curtailment_day_mwh', worst['highest_day_mwh'], 'MWh'),
        ('worst_curtailment_week_start', peak_week_start.isoformat(sep=' '), '2012 local model time'),
        ('worst_curtailment_week_end', peak_week_end.isoformat(sep=' '), '2012 local model time'),
        ('worst_curtailment_week_mwh', worst['highest_week_mwh'], 'MWh'),
        ('worst_curtailment_month', peak_month.strftime('%Y-%m'), '2012 model month'),
        ('worst_curtailment_month_gwh', worst['highest_month_gwh'], 'GWh'),
    ]
    pd.DataFrame(report_metrics, columns=['metric', 'value', 'unit']).to_csv(
        out / 'curtailment_key_metrics.csv', index=False)
    plot_curtailment(monthly, daily, out)
    return worst


def plot_curtailment(monthly: pd.DataFrame, daily: pd.DataFrame, out: Path) -> None:
    """Two separate reports: seasonal generation mix and worst daily curtailment."""
    series = [
        ('Wind', 'wind_curtailment_gwh', '#3C79A8'),
        ('Utility PV (incl. Borrego)', 'utility_solar_curtailment_gwh', '#F4D98D'),
        ('Residential PV', 'residential_solar_curtailment_gwh', '#E4B648'),
    ]
    fig, ax = plt.subplots(figsize=(11.4, 5.0), dpi=150)
    x = np.arange(len(monthly))
    bottom = np.zeros(len(monthly))
    for label, col, color in series:
        v = monthly[col].to_numpy()
        ax.bar(x, v, bottom=bottom, color=color, label=label, width=.75)
        bottom += v
    ax.set_xticks(x, [t.strftime('%b') for t in monthly.index])
    ax.set_ylabel('Curtailment (GWh/month)')
    ax.set_title('Renewable curtailment by month and technology | 2012', loc='left', weight='bold', fontsize=14)
    ax.grid(axis='y', alpha=.18)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, ncol=3, loc='upper center', bbox_to_anchor=(.5, -.13))
    ax.spines[['top', 'right']].set_visible(False)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(out / f'curtailment_monthly.{ext}', bbox_inches='tight', dpi=200)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(12.4, 4.5), dpi=150)
    ax.plot(daily.index, daily['total_curtailment_mwh'], color='#496b88', linewidth=1.4, label='Daily curtailment')
    peak_day = daily['total_curtailment_mwh'].idxmax()
    peak_value = daily.at[peak_day, 'total_curtailment_mwh']
    ax.scatter([peak_day], [peak_value], color='#C16C49', zorder=5)
    ax.annotate(f'{peak_day:%b %d}: {peak_value:,.0f} MWh', xy=(peak_day, peak_value),
                xytext=(-95, 18), textcoords='offset points', fontsize=9,
                arrowprops={'arrowstyle': '-', 'color': '#7b7b7b'})
    ax.set_ylabel('Curtailment (MWh/day)')
    ax.set_title('Daily renewable curtailment | 2012', loc='left', weight='bold', fontsize=14)
    ax.grid(axis='y', alpha=.18)
    ax.spines[['top', 'right']].set_visible(False)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(out / f'curtailment_daily.{ext}', bbox_inches='tight', dpi=200)
    plt.close(fig)


def select_week(d: pd.DataFrame, start: str | None, days: int) -> tuple[pd.DataFrame, str]:
    if start:
        t0 = pd.Timestamp(start)
    else:
        # Highlight the hardest consecutive period for wind/solar alone.
        deficit = (d['load_mw'] - d['wind_mw'] - d['solar_total_mw']).clip(lower=0)
        window = max(1, int(days * 24))
        worst_end = deficit.rolling(window, min_periods=window).sum().idxmax()
        t0 = worst_end - pd.Timedelta(hours=window - 1)
    t1 = t0 + pd.Timedelta(days=days)
    w = d[(d.index >= t0) & (d.index < t1)]
    if w.empty:
        raise ValueError(f'No data between {t0} and {t1}; choose a date inside {d.index.min()}–{d.index.max()}')
    label = f'{w.index[0]:%b %d}–{w.index[-1]:%b %d, %Y}'
    return w, label


def plot_stack(w: pd.DataFrame, label: str, out: Path, mode: str) -> None:
    series = [
        ('Wind', 'wind_mw', '#3C79A8'),
        ('Residential PV', 'residential_solar_mw', '#E4B648'),
        ('Utility PV', 'utility_solar_mw', '#F4D98D'),
        ('Renewable-gas engines', 'renewable_gas_mw', '#9D7160'),
        ('BESS discharge', 'bess_discharge_mw', '#53A395'),
        ('Pumped hydro discharge', 'pumped_hydro_discharge_mw', '#775B99'),
        ('Demand response*', 'demand_response_mw', '#B4A4BD'),
    ]
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
                         'axes.spines.right': False, 'axes.spines.top': False})
    fig, ax = plt.subplots(figsize=(13.4, 5.8), dpi=150)
    xs = w.index
    vals = [w[col].to_numpy() for _, col, _ in series]
    ax.stackplot(xs, *vals, labels=[name for name, _, _ in series],
                 colors=[color for _, _, color in series], alpha=.93, linewidth=0)
    ax.plot(xs, w['load_mw'], color='#24282F', linewidth=1.5,
            label='Grid demand (excl. charging)', zorder=6)
    ax.plot(xs, w['total_required_including_charge_mw'], color='#24282F', linewidth=1.8,
            linestyle='--', label='Grid demand + storage charging', zorder=7)
    ax.set_title(f'Dispatch stack | {label}', loc='left', fontsize=15, fontweight='bold', pad=12)
    ax.set_ylabel('Hourly average power (MW)')
    ax.set_xlabel('2012 model time (hourly)')
    ax.grid(axis='y', alpha=.16)
    ax.set_axisbelow(True)
    ax.set_ylim(bottom=0)
    ax.margins(x=0)
    from matplotlib.dates import DateFormatter, DayLocator
    ax.xaxis.set_major_locator(DayLocator(interval=max(1, len(w) // 24 // 8)))
    ax.xaxis.set_major_formatter(DateFormatter('%b %d'))
    ax.legend(loc='upper center', bbox_to_anchor=(.5, -.15), ncol=3, frameon=False,
              handlelength=2, columnspacing=1.7, fontsize=9)
    fig.text(.085, .02,
             'Source: T&D model, balanced post-curtailment dispatch. '
             'Storage charge is excluded from stack and included in dashed requirement. '
             '*Demand response is avoided load, not generation. ' + mode + '.',
             color='#5c6470', fontsize=8.2)
    fig.subplots_adjust(left=.07, right=.985, top=.89, bottom=.28)
    for ext in ('png', 'pdf'):
        fig.savefig(out / f'dispatch_stack_week.{ext}', dpi=220, bbox_inches='tight')
    plt.close(fig)



def plot_year_stack(d: pd.DataFrame, out: Path, mode: str) -> None:
    """Readable year-long stack: each plotted point is a *daily mean MW*.

    The original 8784-hour chronology remains in dispatch_hourly.csv; using daily
    means here avoids a dense, visually misleading 8784-point area plot.
    """
    series = [
        ('Wind', 'wind_mw', '#3C79A8'),
        ('Residential PV', 'residential_solar_mw', '#E4B648'),
        ('Utility PV', 'utility_solar_mw', '#F4D98D'),
        ('Renewable-gas engines', 'renewable_gas_mw', '#9D7160'),
        ('BESS discharge', 'bess_discharge_mw', '#53A395'),
        ('Pumped hydro discharge', 'pumped_hydro_discharge_mw', '#775B99'),
        ('Demand response*', 'demand_response_mw', '#B4A4BD'),
    ]
    columns = [col for _, col, _ in series] + [
        'load_mw', 'total_required_including_charge_mw', 'storage_charge_mw',
        'renewable_curtailment_mw',
    ]
    daily = d[columns].resample('D').mean()
    daily.index.name = 'date'
    daily.reset_index().to_csv(out / 'dispatch_daily_means.csv', index=False, float_format='%.6f')

    # Main annual figure is smoothed so a complete year is readable in slides.
    # Save a daily-resolution companion for the report/appendix.
    smooth = daily.rolling(window=7, center=True, min_periods=1).mean()
    smooth.index.name = 'date'
    smooth.reset_index().to_csv(out / 'dispatch_7day_rolling_means.csv',
                                index=False, float_format='%.6f')
    versions = [
        ('dispatch_stack_year', smooth, '7-day rolling average',
         '7-day rolling averages of daily mean power; smoothing hides short hourly peaks.'),
        ('dispatch_stack_year_daily', daily, 'daily average',
         'Daily averages of 8,784 hourly model points; short hourly peaks are not shown.'),
    ]
    for file_base, plotted, scale, disclaimer in versions:
        fig, ax = plt.subplots(figsize=(16.4, 6.15), dpi=150)
        xs = plotted.index
        ax.stackplot(xs, *[plotted[col].to_numpy() for _, col, _ in series],
                     labels=[name for name, _, _ in series],
                     colors=[color for _, _, color in series], alpha=.94, linewidth=0)
        ax.plot(xs, plotted['load_mw'], color='#252a31', linewidth=1.25,
                label='Grid demand (excl. charging)', zorder=6)
        ax.plot(xs, plotted['total_required_including_charge_mw'], color='#252a31',
                linewidth=1.25, linestyle=(0,(4,3)),
                label='Grid demand + storage charging', zorder=7)
        ax.set_title(f'Annual electricity dispatch | 2012 ({scale})',
                     loc='left', weight='bold', fontsize=16, pad=15)
        ax.set_ylabel(f'{scale.capitalize()} power (MW)')
        ax.set_xlabel('Month (2012 model year)')
        ax.grid(axis='y', color='#a8b0ba', alpha=.22, linewidth=.8)
        ax.set_axisbelow(True)
        ax.set_ylim(bottom=0)
        ax.margins(x=0)
        from matplotlib.dates import MonthLocator, DateFormatter
        ax.xaxis.set_major_locator(MonthLocator())
        ax.xaxis.set_major_formatter(DateFormatter('%b'))
        for edge in ['top', 'right']:
            ax.spines[edge].set_visible(False)
        ax.legend(loc='upper center', bbox_to_anchor=(.5, -.16), ncol=3,
                  frameon=False, fontsize=9.2, columnspacing=1.8, handlelength=2)
        fig.text(.071, .018,
                 disclaimer + ' Storage charging appears in dashed demand, not as generation. '
                 '*Demand response = avoided load. Optimized dispatch; AC losses not included.',
                 fontsize=8.5, color='#596371')
        fig.subplots_adjust(left=.07, right=.985, top=.89, bottom=.27)
        for ext in ('png', 'pdf'):
            fig.savefig(out / f'{file_base}.{ext}', dpi=230, bbox_inches='tight')
        plt.close(fig)


def save_summary(d: pd.DataFrame, out: Path, hours_per_step: float, info: dict, mode: str) -> None:
    hours = len(d) * hours_per_step
    factor = 8760 / hours  # run_model.py --coverage reports annualized 8760-hour energy
    to_gwh = lambda c: float(d[c].sum()) * hours_per_step / 1000
    annual = lambda c: to_gwh(c) * factor
    metrics = [
        ('dispatch_method', mode, ''),
        ('hours_in_dataset', hours, 'h'),
        ('energy_annualization_factor', factor, '8760 / modeled hours'),
        ('load_full_2012', to_gwh('load_mw'), 'GWh over 8784 modeled hours'),
        ('annual_load', annual('load_mw'), 'GWh/8760h'),
        ('served_load', annual('served_load_mw'), 'GWh/8760h'),
        ('unserved_energy', annual('unserved_mw') * 1000, 'MWh/8760h'),
        ('shortfall_hours', (d['unserved_mw'] > 0.01).sum() * hours_per_step, 'modeled hours'),
        ('peak_load', float(d['load_mw'].max()), 'MW'),
        ('wind_delivered', annual('wind_mw'), 'GWh/8760h'),
        ('utility_solar_delivered', annual('utility_solar_mw'), 'GWh/8760h'),
        ('residential_solar_delivered', annual('residential_solar_mw'), 'GWh/8760h'),
        ('renewable_gas_generation', annual('renewable_gas_mw'), 'GWh/8760h'),
        ('pumped_hydro_discharge', annual('pumped_hydro_discharge_mw'), 'GWh/8760h'),
        ('pumped_hydro_charge', annual('pumped_hydro_charge_mw'), 'GWh/8760h'),
        ('bess_discharge', annual('bess_discharge_mw'), 'GWh/8760h'),
        ('bess_charge', annual('bess_charge_mw'), 'GWh/8760h'),
        ('demand_response', annual('demand_response_mw'), 'GWh equivalent/8760h'),
        ('renewable_curtailment', annual('renewable_curtailment_mw'), 'GWh/8760h'),
        ('max_balance_residual', float(d['balance_residual_mw'].abs().max()), 'MW'),
        ('utility_battery_count', len(info['batteries']), 'units'),
    ]
    pd.DataFrame(metrics, columns=['metric', 'value', 'unit']).to_csv(out / 'dispatch_summary.csv', index=False)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--inputs', default='inputs', help='Model inputs folder relative to run_model.py')
    ap.add_argument('--outputs', default='outputs/dispatch_results', help='Output folder')
    ap.add_argument('--start', default=None, help='Plot week start date YYYY-MM-DD; default: hardest 7-day period')
    ap.add_argument('--days', type=int, default=7, help='Number of consecutive days in the plot')
    ap.add_argument('--greedy', action='store_true', help='Use greedy dispatch instead of year-ahead optimized')
    args = ap.parse_args()
    if args.days < 1 or args.days > 31:
        ap.error('--days must be between 1 and 31')

    out = (ROOT / args.outputs).resolve()
    out.mkdir(parents=True, exist_ok=True)
    print('1/4 Loading inputs and calculating balanced dispatch...')
    inp = I.load_inputs(args.inputs, keep_step=False)
    inp['greedy'] = args.greedy
    inp = I.balance(inp)
    mode = inp.get('dispatch_method', 'unknown')
    print('    ' + mode)
    if not args.greedy and 'year-ahead' not in mode:
        raise RuntimeError('Expected optimized dispatch but optimizer failed. Not exporting misleading results. '
                           + '; '.join(inp.get('warnings', [])))
    print('2/4 Building shareable hourly CSVs and checking power balance...')
    d, units, info = aggregate(inp)
    d.reset_index().to_csv(out / 'dispatch_hourly.csv', index=False, float_format='%.6f')
    units.reset_index().to_csv(out / 'dispatch_by_source_hourly.csv', index=False, float_format='%.6f')
    print('3/4 Calculating renewable curtailment by technology and timing...')
    worst = curtailment_analysis(inp, d, info, out)
    # Re-export to include the per-technology curtailment and availability columns.
    d.reset_index().to_csv(out / 'dispatch_hourly.csv', index=False, float_format='%.6f')
    save_summary(d, out, inp['step_h'], info, mode)
    print('4/4 Plotting dispatch stack...')
    w, label = select_week(d, args.start, args.days)
    plot_stack(w, label, out, mode)
    plot_year_stack(d, out, mode)
    print(f'    Weekly figure period: {label}')
    print(f'    Unserved: {d["unserved_mw"].sum()*inp["step_h"]:,.1f} MWh; '
          f'max power-balance residual: {d["balance_residual_mw"].abs().max():.5f} MW')
    print('    Curtailment: {:.2f} GWh/8760h (wind {:.2f}, utility PV {:.2f}, residential PV {:.2f})'.format(
        worst['annualized_curtailment_gwh'], worst['wind_annualized_gwh'],
        worst['utility_solar_annualized_gwh'], worst['residential_solar_annualized_gwh']))
    print('    Share of available renewable energy curtailed: {:.1f}%'.format(worst['curtailed_pct_of_potential']))
    print('    Hours with curtailment: {:,.0f}'.format(worst['curtailment_hours']))
    print('    Worst hour: {} ({:.2f} MW curtailed)'.format(
        worst['highest_hour_time'], worst['highest_hour_mw']))
    print('    Worst day: {} ({:.1f} MWh curtailed)'.format(
        worst['highest_day_date'].date(), worst['highest_day_mwh']))
    print('    Worst 7-day interval: {} to {} ({:.1f} MWh curtailed)'.format(
        worst['highest_week_start'], worst['highest_week_end'], worst['highest_week_mwh']))
    print('    Worst month: {} ({:.2f} GWh curtailed)'.format(
        worst['highest_month'].strftime('%Y-%m'), worst['highest_month_gwh']))
    print('Created in', out)
    for name in ('dispatch_hourly.csv', 'dispatch_by_source_hourly.csv', 'dispatch_summary.csv',
                 'dispatch_stack_week.png', 'dispatch_stack_week.pdf',
                 'dispatch_stack_year.png', 'dispatch_stack_year.pdf',
                 'dispatch_stack_year_daily.png', 'dispatch_stack_year_daily.pdf',
                 'dispatch_daily_means.csv', 'dispatch_7day_rolling_means.csv',
                 'curtailment_by_source_hourly.csv', 'curtailment_by_source_summary.csv',
                 'curtailment_monthly.csv', 'curtailment_daily.csv', 'curtailment_key_metrics.csv',
                 'curtailment_monthly.png', 'curtailment_monthly.pdf',
                 'curtailment_daily.png', 'curtailment_daily.pdf'):
        print('  -', name)


if __name__ == '__main__':
    main()
