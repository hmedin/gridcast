"""Emission factors used for the "cleanest hours to charge an EV" panel.

Units: kg CO2 per MWh generated, *operational* (smokestack) emissions only, so
lifecycle emissions of building plants are not included.

Values are rounded averages for ERCOT's generators, based on the EPA's eGRID
data for the ERCOT subregion (ERCT): coal plants emit roughly 1 tonne of CO2 per MWh
and the gas fleet (a mix of efficient combined-cycle and peaking units) roughly
0.43 t/MWh. Wind, solar, nuclear and hydro emit nothing while running.

Simplifications, stated so the panel isn't over-read:
- ERCOT's fuel mix reports gas as one category, so one blended gas factor is used.
- "other" (a small mix of biomass, oil and other fuels) gets a middling 500.
- Battery discharge counts as zero here; batteries mostly charge from the cleaner,
  cheaper midday hours, but the grid mix at charging time isn't traced.
- Negative values in the fuel mix (batteries charging) are left out of the total.

The result is an *estimate* of how clean each hour's generation is, good for ranking
hours against each other, not an exact carbon number.
"""

KG_CO2_PER_MWH: dict[str, float] = {
    "coal_and_lignite": 1000.0,
    "natural_gas": 430.0,
    "other": 500.0,
    "nuclear": 0.0,
    "hydro": 0.0,
    "wind": 0.0,
    "solar": 0.0,
    "power_storage": 0.0,
}
