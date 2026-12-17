"""Every fixed number that does not come from the training data, with its source.

CTC    Technical Guidelines for the Operation and Management of Biogas Facilities,
       Climate Technology Centre and Network.
ALZATE Alzate Ibanez et al. 2017, arXiv:1706.02187 (equations 4 and 5).
HACH   Hach AT1000 Biogas Titrator, DOC062.52.20233.Apr16, table of FOS/TAC ratios
       ("empirical values according Deula-Nienburg").

ASSUMPTION marks a value that no training dataset here can check.
"""

# ---------------------------------------------------------------- operating limits
TEMPERATURE_RANGE = (35.0, 38.0)  # CTC table 1, mesophilic, deg C
TEMPERATURE_TOLERANCE = 2.0  # CTC operating checklist, mesophilic
PH_NORMAL = (7.0, 8.0)  # CTC operating checklist
PH_LIMIT = (6.5, 8.0)  # CTC table 1, single-stage digester
# ASSUMPTION: below this nothing is fed. Last line of defence when the acid value is wrong. Chosen
# on simulated digesters (docs/industrial_plan.md, 5.4). Two real digesters that never failed were
# below it on about 4 days a year.
PH_STOP = 6.8
VFA_LIMIT = 4000.0  # CTC operating checklist, mg/L
# Acids to alkalinity, from a titration (FOS/TAC). These are general values. The normal level
# differs between plants, so a real plant should set its own.
VFA_ALKALINITY_STABLE = 0.3  # CTC operating checklist. HACH: 0.3 to 0.4 "constant addition"
VFA_ALKALINITY_REDUCE = 0.5  # HACH: above this "add less biomass"
VFA_ALKALINITY_STOP = 0.6  # HACH: above this "stop adding biomass"
# CTC checklist: "Volumetric loading within 15 %, recommended with damping". Read here as
# the largest change against the last 7-day average load, spread over some days. The cut in
# an alarm is as large but comes at once (CTC table 7 says "reduce loading", no amount).
MAX_FEED_STEP = 0.15
# The controller corrects its forecast by this part of its recent error. On the Hainan test a
# full correction made the 7-day forecast worse, half made no difference. On another plant,
# where the model can be wrong in the same direction every day, half of that is removed.
ERROR_DAYS, ERROR_WEIGHT = 7, 0.5
# ASSUMPTION: after a stop of about a week, feeding starts again at this share of the average
# load of the last 60 days, and only once every reading is normal.
RESTART_SHARE, USUAL_DAYS = 0.25, 60
METHANE_TYPICAL = (55.0, 70.0)  # CTC operating checklist, %

# ---------------------------------------------------------------- recommendations (recommend.py)
TEMPERATURE_SETPOINT = sum(TEMPERATURE_RANGE) / 2  # middle of the CTC range
# ASSUMPTION: a change of more than this in 24 hours asks for a look at the heater. No source in
# this project. The Muscatine digesters changed more on about 2 % of their days.
TEMPERATURE_STEP_DAY = 1.0
# ASSUMPTION: a rise of the acid ratio by this much in 7 days asks for more samples, also while the
# ratio is still normal. About 1 % of the Muscatine days.
ACID_RATIO_RISE = 0.1
# ASSUMPTION: the methane share is compared with the plant's own usual share, because a fixed
# limit does not fit every plant (Hainan's 7-day share was below the CTC 55 % on 82 % of its days).
# A drop of this many points below the usual happened on about 2 % of the Hainan days.
METHANE_DROP_POINTS = 5.0

# ---------------------------------------------------------------- can the sensors be believed?
# ASSUMPTION: a sensor is stuck when it repeats the same value this often and this long. The two
# digesters of Muscatine never had more than 4 equal samples in a row in three years.
STUCK_VALUES, STUCK_HOURS = 5, 24
# ASSUMPTION: the gas check (health.py). Limits and levels chosen on simulated digesters.
GAS_CHECK_DAYS = 2
GAS_LOW = (0.7, 0.75)  # share of the usual gas where a call begins and ends
GAS_VERY_LOW = (0.5, 0.7)
GAS_CALM_DAYS = 2  # so many good days in a row end a call
GAS_CHECK_SMALLEST = 0.1  # days count when more than this share of the highest recent gas is expected
GATEWAY_SILENT_MINUTES = 10  # ASSUMPTION: real time without a heartbeat. It comes every minute.

# ---------------------------------------------------------------- mechanistic model
RETENTION_DAYS = 25.0  # ASSUMPTION. CTC asks for at least 20 days. Plant value unknown.
K_FAST = (0.1, 0.2, 0.4, 0.8)  # candidate digestion rates per day, chosen by fit
K_SLOW = (0.02, 0.04, 0.08, 0.15, 0.25, 0.4)
MAX_YIELD = 400.0  # upper bound for fitted gas yield, m3 per tonne
BURN_IN_DAYS = 45  # days ignored in fitting while the simulated tank fills

# Cardinal temperature model (ALZATE eq. 4). The shape is published. ASSUMPTION: the
# three values below. T_OPT sits inside the CTC mesophilic range.
T_MIN, T_OPT, T_MAX = 10.0, 37.0, 45.0
# pH factor (ALZATE eq. 5). ASSUMPTION: pH where activity falls to about half.
PH_LOW_HALF, PH_HIGH_HALF = 6.2, 8.5

# ---------------------------------------------------------------- methane
BIOCNG_PURITY = 0.97  # Hainan workbook, VarInfo sheet: required purity, not a measurement
METHANE_WINDOW = 14  # days averaged. Windows of 7 to 28 days perform about the same.

# ---------------------------------------------------------------- experiments
HORIZONS = (1, 7, 14, 28)  # days ahead
SEQUENCE_DAYS = 21  # history given to the LSTM
SEEDS = (0, 1, 2)
# The two hybrids are tied on error. This one gave no impossible what-if answer.
FINAL_MODEL = "hybrid_ridge"

# ---------------------------------------------------------------- live system
REPLAY_UNTIL = "2016-03-31"  # replay models stop here, the replay starts the day after
MIN_GAS_HOURS = 18  # fewer hourly readings than this: the day's gas counts as unknown
SAFETY_HOURS = 6  # temperature, pH and acids: median of this many hours
ACID_HOURS = 48  # acids are lab values, taken about once a day
MAX_CLOCK_JUMP_DAYS = 31  # a message further ahead than this has a broken clock
