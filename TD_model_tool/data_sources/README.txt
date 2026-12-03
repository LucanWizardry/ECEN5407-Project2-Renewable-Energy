Where the columns in inputs/timeseries.csv come from

Residential solar
- San_Diego_Residential_PV_2028_5min.csv: from the residential solar workstream, used as is (ResidentialPV_MW column).
  5-minute, Pacific Standard Time, 105.5 GWh in its 365-day year, 50.6 MW peak output. The file's year is labeled 2022;
  values are placed on the same calendar dates in 2012, and Feb 29 is a copy of Feb 28.

Wind and community solar (all SAM runs in 2012 weather with Feb 29 dropped; the tool fills Feb 29 with Feb 28)
- kumeyaay results.csv, tule results.csv: SAM wind, 5-minute, "Electricity to grid (kWh)" per 5-minute step.
  MW = kWh x 12 / 1000, so each farm peaks at 82.5 MW (165 MW together, 522 GWh a year).
  CONFIRM WITH THE WIND TEAM: if these values are kW instead of kWh per step, each farm is 6.9 MW.
- Ramona 1 / Valley Center 1 PVWatts ... Battery power gen_kw.csv: PVWatts with a 1 MW / 1.25 MW battery,
  "System power generated (kW)", 30-minute, 25-year lifetime. Year 1 is used. These are the systems modeled.
- The "No Battery" files are the same sites without batteries (kept for reference; not used).
- build_group_inputs.py turns these files (wind, community solar and residential solar) into 5-minute 2012 columns:
      python build_group_inputs.py . timeseries_group.csv

Storage
- San Vicente pumped storage, from the storage workstream (text message, Dec 2): 500 MW for 8 hours = 4,000 MWh,
  location 32.9148, -116.933. No time series: the T&D tool schedules it (sources.csv, dispatch = auto).
  Round-trip efficiency is assumed at 80 %. The real project is planned for about 2030; the group assumes it is
  finished by 2028.

- batteries/: battery workstream (Dec 2). 'Sources Data for Grid Model.xlsx' gives the sizes and sites; the six *BESSin.csv files are
  SAM hourly dispatch over 25 years (kW, + discharge / - charge). Only the batteries were taken from the sheet (wind and solar
  stay on the workstream data files). Gateway uses the sheet's 250 MW / 250 MWh. The dispatch files are not used as schedules
  (they assume an outside grid); year 1 sets the round-trip efficiencies: Peregrine 0.89, Nighthawk 0.90, Fallbrook 0.90,
  Melrose/Kearny 0.90 (one 20 MW / 80 MWh file for both), Escondido 0.90. The Gateway file implies about 11,800 MWh, so 0.89 is assumed.
  Silvergate substation location (Sampson St and Harbor Dr) is approximate.
