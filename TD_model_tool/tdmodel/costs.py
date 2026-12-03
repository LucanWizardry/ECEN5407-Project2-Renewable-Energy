"""Planning-level capital and O&M cost of the modeled 138 kV network (new lines, substations, 138/12 kV banks)."""
import pandas as pd

LINE_DC_MI = 2.9      # $M per mile, 138 kV double circuit (MISO MTEP24 unit costs, via Grid Strategies 2024)
LINE_SC_MI = 2.0      # $M per mile, 138 kV single circuit
SUB_NEW = 8.0         # $M per new 138 kV substation incl. 4 positions (MISO MTEP21 cost guide)
POSITION = 1.5        # $M per extra 138 kV position (line terminal or transformer bay)
BANK = {28.0: 4.411}  # $M per 138/12 kV bank by MVA (SDG&E Rule 21 unit cost guide); others scaled by MVA^0.6
CA_FACTOR = 2.0       # high case: California premium over MISO (assumption)
WACC, LIFE = 0.06, 40
LINE_OM_CMI = 14481e-6   # $M per circuit-mile per year, overhead line O&M (CT Siting Council 2017 life-cycle report)
SUB_OM = 0.03            # substations + banks O&M, fraction of capital per year (World Bank ESMAP 2026)
CRF = WACC * (1 + WACC) ** LIFE / ((1 + WACC) ** LIFE - 1)


def _yes(v):
    return str(v).strip().lower() in ('yes', 'y', 'true', '1', 'existing')


def estimate(inp, net, annual_load_mwh):
    subs, cor, src = inp['subs'], inp['cor'], inp['src']
    rows = []
    lines = 0.0
    for _, c in cor.iterrows():
        cost = 0.0 if _yes(c.existing) else float(c.miles) * (LINE_DC_MI if int(c.circuits) >= 2 else LINE_SC_MI)
        lines += cost
        rows.append(dict(item=f"Line {c['from']}-{c['to']} ({c.miles} mi, {int(c.circuits)} circuits)", musd=cost))
    subs_cost, banks_cost = 0.0, 0.0
    for _, s in subs.iterrows():
        n = s['name']
        term = sum(int(c.circuits) for _, c in cor.iterrows() if n in (c['from'], c['to']))
        bays = int((src.bus_sub == n).sum()) + int(s.banks) + (1 if s.get('reactor_mvar', 0) > 0 else 0)
        pos = term + bays
        cost = 0.0 if _yes(s.existing) else SUB_NEW + POSITION * max(0, pos - 4)
        subs_cost += cost
        extra = f", incl. {s.reactor_mvar:g} Mvar reactor bay (reactor itself not priced)" if s.get('reactor_mvar', 0) > 0 else ''
        rows.append(dict(item=f'Substation {n} ({pos} positions{extra})', musd=cost))
        if int(s.banks) > 0 and not _yes(s.existing):
            unit = BANK.get(float(s.bank_mva), 4.411 * (float(s.bank_mva) / 28.0) ** 0.6)
            banks_cost += unit * int(s.banks)
            rows.append(dict(item=f'{n}: {int(s.banks)} x {s.bank_mva:g} MVA 138/12 kV banks', musd=unit * int(s.banks)))
    total = lines + subs_cost + banks_cost
    cmi = sum(float(c.miles) * int(c.circuits) for _, c in cor.iterrows() if not _yes(c.existing))
    line_om = cmi * LINE_OM_CMI
    rows.append(dict(item=f'O&M per year: lines ({cmi:g} circuit-miles x $14,481)', musd=line_om))
    rows.append(dict(item=f'O&M per year: substations + banks ({SUB_OM:.0%} of capital)', musd=SUB_OM * (subs_cost + banks_cost)))
    detail = pd.DataFrame(rows)
    summ = []
    for case, f in [('Base (MISO unit costs)', 1.0), ('High (California, 2x)', CA_FACTOR)]:
        t = (lines + subs_cost) * f + banks_cost
        om = line_om * f + SUB_OM * (subs_cost * f + banks_cost)
        mwh = annual_load_mwh if annual_load_mwh > 0 else float('nan')
        summ.append(dict(case=case, lines_musd=lines * f, substations_musd=subs_cost * f, banks_musd=banks_cost,
                         total_musd=t, annualized_musd=t * CRF, usd_per_mwh=t * CRF * 1e6 / mwh,
                         om_musd_per_yr=om, total_annual_musd=t * CRF + om,
                         total_usd_per_mwh=(t * CRF + om) * 1e6 / mwh))
    return pd.DataFrame(summ), detail
