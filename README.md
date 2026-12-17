# AgroDigest Control: biogas forecasting and feeding control

A hybrid model for an agricultural biogas plant. A digestion equation turns the feed plan
into expected gas, and a regression model corrects what the equation misses. A control
layer uses the forecast to advise how much to feed.

## Run it

```powershell
pip install -r requirements.txt
python scripts/1_clean_data.py
python scripts/2_run_experiments.py
python scripts/3_test_methane.py
python scripts/4_test_what_if.py
python scripts/5_train_final_model.py
python scripts/6_control_demo.py
python scripts/8_closed_loop_test.py
python scripts/9_check_rules_on_real_data.py
python scripts/10_safety_test.py
python scripts/11_check_recommendations.py
python scripts/7_make_figures.py
python -m unittest discover tests
```

On 8 cores step 8 takes about 17 minutes, step 10 about 25, step 2 about 7 and step 4 about 3. The
tests take about 2 minutes, the others less than one. Step 7 draws the results of step 8 too.

### Live system

This needs Node.js 22 or newer and an installed PostgreSQL. Install the packages once:

```powershell
npm install --prefix broker
```

```powershell
npm install --prefix backend
```

Then one command starts everything, replays the five months and keeps the dashboard open:

```powershell
python scripts/live_demo.py --keep-open --seconds-per-day 2
```

Open http://127.0.0.1:3000/simulated/ as soon as it says so: the demo runs as the **simulated digester**.
The main page http://127.0.0.1:3000 is kept for a real digester and says that none is connected yet.
The two buttons at the top switch between the pages. Ctrl+C stops everything. Add `--faults` to
see sensor problems and alarms, or `--no-plan` to hide the feed plan. Every address of the model
service can be tried at http://127.0.0.1:8000/docs.

That is a replay of real days, so nothing you decide changes the plant. **To let the system control a
simulated digester**, start it with `--control`:

```powershell
python scripts/live_demo.py --control --keep-open --faults
```

Add `--stuck-sensors` to see what happens when the pH and acid sensors are broken while the bacteria are sick, or
`--lost-orders` to cut the digester off from all orders for a week.

**Dates.** The plant data is from 2014 to 2016. The live demo adds the same number of whole days to every
date, so that the run ends today. The models use no calendar date, so this changes no result. With `--control` and
`--keep-open` the simulated digester then follows the clock of the computer, hour by hour. A replay stops there,
because the data has no more days. `--days 40` runs fewer days, so it reaches today sooner. `--data-dates` keeps the
dates of the data.

Set a gas target in the dashboard, then choose **Automatic control**. To decide yourself, stay on **You** and
give yourself more time with `--seconds-per-day 20`.

The database is a small one of its own in `data/live/postgres` on port 5433, made by
`scripts/project_database.py`. Other databases on the computer are not touched. Its password is
random and kept in `backend/.env`. To use another PostgreSQL server, put its `DATABASE_URL` there.

To run the parts in separate windows, use `node broker/broker.js`,
`python scripts/serve_model.py --fresh`, `python scripts/project_database.py start`,
`node backend/server.js` and `python scripts/replay_sensors.py`. For the control mode, add
`--simulated-history` to `serve_model.py`, `--control` to `replay_sensors.py` and the environment
variable `CONTROL=on` to the backend.

The backend has its own tests. They need the project database and only use its test database:

```powershell
python scripts/project_database.py start
```

```powershell
npm test --prefix backend
```

## Data

| Plant | Days used | Feed | Role |
|---|---|---|---|
| Hainan | 884 (Apr 2014 to Aug 2016) | pig manure, cassava, bagasse, liquid and other organic waste, about 82 % agricultural | main training data |
| Hebei | 395 (2022 and 2023) | one total volume | second test, measured methane share |
| Muscatine, USA, two digesters | 1,103 (2020 to 2023) | sewage sludge and food waste | only to check the safety rules, never for training |

Every correction is listed in `data/processed/*_cleaning_log.csv`. The important ones:

- Hainan: 30 days have no usable gas value (18 days not logged, 12 days where the purified
  gas exceeds the raw gas). 21 days are operating stops and are kept. One feed value of
  6,820 t is read as 6.82 t.
- Hebei: temperature, TAC and VFA are not used, because the June to September 2022 values
  are repeated exactly in 2023.

## Method

1. **Digestion equation** (`mechanistic.py`). First-order digestion with one store per
   feedstock. Digestion rates and gas yields are fitted.
2. **Correction** (`forecaster.py`, `learners.py`). Ridge regression or an LSTM predicts
   the remaining error from recent gas and the equation.
3. **Methane** (`methane.py`). Average methane share of the last 14 days times the gas forecast.
4. **Control** (`control.py`). Safety rules first (see below), then the smallest feed that meets the gas target.
   The expected gas is first corrected by half of the model's error in the last days. The
   published forecasts do not contain this correction.
5. **Closed-loop test** (`digester.py`, `closed_loop.py`). The controller feeds a simulated
   digester that reacts to it.

All tests are in time order: models are trained on earlier days and tested on later days,
in blocks of 60 days (Hainan) or 30 days (Hebei). Only the second half of the data is scored.
Horizon 1 is the gas of the next day. Horizons 7, 14 and 28 are the average gas of the
week that ends on that day.

## Results

Average error as a share of average gas. R² is in brackets.

**Hainan, feed plan known**

| Model | 1 day | 7 days | 14 days | 28 days |
|---|---|---|---|---|
| Recent value carried forward | 21.5 % (0.78) | 28.6 % (0.57) | 41.0 % (0.06) | 51.2 % (-0.41) |
| Regression alone | 17.1 % (0.87) | 15.0 % (0.90) | 17.4 % (0.87) | 20.6 % (0.79) |
| Random forest alone | 19.5 % (0.82) | 25.4 % (0.68) | 33.3 % (0.32) | 40.2 % (0.07) |
| LSTM alone | 18.3 % (0.86) | 20.0 % (0.78) | 23.7 % (0.73) | 21.1 % (0.77) |
| Digestion equation | 17.8 % (0.87) | 12.7 % (0.92) | 17.3 % (0.87) | 19.5 % (0.83) |
| Stacking, all models | 17.0 % (0.87) | 13.6 % (0.91) | 16.9 % (0.87) | 18.4 % (0.83) |
| **Hybrid with regression (final)** | 16.8 % (0.88) | 13.3 % (0.92) | 17.9 % (0.85) | 15.4 % (0.88) |
| Hybrid with LSTM | 17.2 % (0.87) | 12.3 % (0.92) | 16.4 % (0.87) | 16.6 % (0.86) |

What this shows:

- **The feed plan matters most.** Without it, every model is close to carrying the recent
  value forward (hybrid 21 %, 27 %, 40 % and 50 %).
- **The hybrid clearly beats regression alone only at 28 days**, by 5.1 points (95 % range
  2.3 to 9.4). The gain is largest in the first two test blocks, where training data is
  shortest. At 1 to 14 days the two are tied.
- **Stacking gives no clear gain** over the best single model.
- **On Hebei nothing beats carrying the recent value forward** (5.3 %, 8.3 %, 11.2 % and
  18.9 %). The feed volume there does not explain the gas, so the equation makes forecasts worse.

**What if the plant feeds 30 % more for 14 days?** (Hainan)

| Model | Typical change in gas | Impossible answers |
|---|---|---|
| Regression alone | +23 % | 2 % |
| Random forest alone | +9 % | 10 % |
| LSTM alone | +21 % | 1 % |
| Digestion equation | +24 % | 7 % |
| **Hybrid with regression (final)** | +24 % | 0 % |
| Hybrid with LSTM | +22 % | 7 % |

An answer is impossible if gas falls, or rises by clearly more than the extra feed. The two
hybrids are tied on error, so the regression version was chosen for this reason.

**Methane.** The weekly methane share is predicted within about 0.4 points on Hebei 7 days
ahead. Hainan has no methane measurement. Its purified gas is used as a stand-in, so its
methane volumes are estimates.

## Safety rules

The rules look at the last readings before the model is asked anything.

| Level | When | What the controller may do |
|---|---|---|
| Normal | all readings are inside their limits | change the feed by up to 15 % |
| Hold | acid ratio above 0.3, pH below 7.0, temperature outside 33 to 40 °C, or no new reading: 6 hours for pH and temperature, 48 hours for the acid ratio | keep the feed or lower it |
| Reduce | acid ratio above 0.5, acids above 4,000 mg/L, or pH above 8.0 | 15 % less, at once |
| Stop | acid ratio above 0.6, or pH below 6.8 | no feed |

These limits only help while the sensors tell the truth. So `health.py` also checks if they can be believed:

| Check | It finds | What the controller may do |
|---|---|---|
| Stuck sensor | at least 5 equal values in a row during at least 24 hours | the value counts as missing: hold |
| Too little gas | the gas of 2 days is below 70 % of the usual gas for this feed | hold, and somebody must take a sample by hand |
| | the same, below 50 % | reduce |
| | the same, and pH or acid ratio is missing or stuck | reduce |
| | the same, and both are missing or stuck | stop, as long as the gas stays low |
| No gas values | for 2 days | hold |
| Silent plant | no heartbeat for 10 real minutes | hold |

"Usual" compares the gas with what the digestion equation expects from the feed, and this share with the weeks before.

The acid ratio is acids divided by alkalinity, known as FOS/TAC. It is measured by titration, normally
once a day. **A plant that measures it only once a week can raise its feed only in the two days after
a measurement.** It is the most important reading: in a side test on 8 simulated digesters with badly
hurt bacteria, made with the earlier rules, the acid measurements alone saved 6, and pH alone or
temperature alone saved none.

- An alarm only ends with a new measurement. A sensor that goes silent does not end it.
- If the feed of the last 7 days is below a quarter of the usual load (average of 60 days), feeding starts
  again at that quarter, and only when every reading is normal and a gas target is set. Without this, a
  long stop could never end, because all changes are a percentage of the last 7 days.

**The rules on real measurements** (`9_check_rules_on_real_data.py`). Two full-scale digesters in
Muscatine were measured for three years. On the 919 days with all readings, the rules say:

| Digester | Normal | Hold | Reduce | Stop |
|---|---|---|---|---|
| 1 | 675 | 227 | 6 | 11 |
| 2 | 619 | 284 | 8 | 8 |

- **The stop below pH 6.8 is strict for this plant.** It makes 19 stop days. Without it there were 4. On most of
  the new ones the acid ratio was low, and the plant kept running, so the stop was probably not needed.
- On the days with a ratio above 0.3, pH was below 7.0 on only 12 of 183 and 5 of 188. pH alone misses
  most of them.
- Hold comes often, on 25 and 32 % of the days, although the plant kept running. The limit of 0.3 is
  strict for this plant. A real plant should set its own limits.
- The pH formula of the simulated digester is 0.03 and 0.00 off the real sensor on average, with a spread
  of about 0.11 and a correlation of about 0.7. The average depends on an assumed CO2 share of 35 %.
- These digesters never failed, so this only shows how often the rules would interfere. It cannot show that
  they save a plant.

## When sensors or the connection fail

`10_safety_test.py`, **simulated**. 30 digesters that were never used for choosing the limits, 120 days each. Digesters that died:

| What happens | Rules from before | Rules now |
|---|---|---|
| Bacteria slowed to 20 %, at once or over 30 days, sensors true | 0 and 0 | 0 and 0 |
| The same, acid sensor stuck | 30 and 30 | **0 and 0** |
| The same, pH and acid sensors stuck | 30 and 30 | **0 and 0** |
| The same, both sensors wrong, but their values still change | 30 and 30 | **17 and 30** |
| Bacteria slowed at once, no connection for 30 days | 30 | **0** |
| Healthy digester, no connection for 30 days | 0 | 0 |

- **The last kind of sensor fault is not solved.** If pH and acids both look alive and healthy but are wrong, only a sample by
  hand helps. The app asks for one when the gas is low, but it has no place to enter it except the sensor messages.
- **Protection costs gas.** With half the feed, a healthy digester made 81 instead of 103 % of its first gas in the test without connection. With both
  sensors stuck a digester lives, but its gas can go down to nothing until a sensor is repaired. When the gas fits the feed again for
  two days, about half of the feed comes back, and the next low gas stops it again.
- **Without connection it was close.** The lowest pH of the 30 digesters was 6.3, and below 6 counts as dead.
- **Only holding the feed saved none** of 8 digesters with both sensors stuck. That is why low gas can also cut the feed.
- **False warnings on healthy simulated digesters** (`docs/audit/healthy_false_alarms.py`): 6 of 30 got one in 120 days, and it only held the feed.
- **False alarms on real gas** (`docs/audit/gas_check_calls.py`): at Hainan, which never failed, the gas was below 70 % about
  10 times a year (14 % of the days) and below 50 % about 3 times a year (5 % of the days).
- **The limits are assumptions** from simulated digesters with made-up faults. They say which protection is better, not how many real
  digesters would live.

**The plant also protects itself.** The backend sends the plant its own time back as a sign of life, but only while broker, model
service and database all work. If that stops for more than a day, or if automatic control sends no order for more than a day, the
digester gets half of its last feed until the next order. An order without an answer is sent again every 10 seconds, and the
dashboard shows the problem after 30 seconds.

## Closed-loop test

The controller decides the feed every day for 120 days, and a simulated digester reacts.

**The digester shares no equation with the controller.** It is a published model with living
bacteria, acids and pH, so it can be overloaded and can crash. It repeats the published example
within 0.5 %. With feed strengths fitted to Hainan until March 2016, it gives the weekly gas of
the five months after that with an error of 13.0 % (R² 0.75).

**The test.** 30 plants with different feed strength, tank size and acid buffer. The controller
sees only noisy measurements. The simple rule has no model: it changes the feed by as much as
the gas is off target, with the same limits and safety rules.

Weekly gas off target, as a share of the target:

| Situation | Project controller | Simple rule | Constant feed |
|---|---|---|---|
| Target up 20 %, later down | 8.6 % | 6.0 % | 10.8 % |
| Feed mix changes as at Hainan | 10.2 % | 9.7 % | 13.8 % |
| Feed suddenly 60 % stronger | 19.5 % | 9.3 % | 43.5 % |
| Gas meter and pH sensor fail | 7.7 % | 4.3 % | 13.0 % |
| Heater failure | 6.1 % | 4.3 % | 3.9 % |
| Bacteria slowed to 35 % for 30 days | 7.0 % | 6.0 % | 5.6 % |
| Bacteria slowed to 20 % for 30 days | 30.6 % | 31.1 % | 62.6 % |
| Operator asks for 2.5 times the gas | 24.3 % | 23.8 % | 59.9 % |

Digesters that crashed when the bacteria were slowed to 20 %: **none of 30 with the safety rules**, with
the controller or with the simple rule, **30 of 30 without them** and 30 of 30 with constant feed. No
digester crashed in any other situation, and no healthy digester got less feed because of an alarm.
The simple rule has the limits for the readings, but not the check for too little gas.

What this shows:

- **The safety rules are the most valuable part.** Less gas makes a controller without them feed
  more, which is the worst answer when the bacteria are sick.
- **The model does not make the control better.** The simple rule is closer to the target in
  most situations and tied when the feed mix changes. The controller stays about 5 % above the
  target, and about 20 % above it when the feed is stronger than the model expects, because
  only half of the model's error is corrected.
- **The model is still needed for what the rule cannot do**: forecasts up to 28 days ahead and
  the answer to "what if we feed more".
- **Cutting the feed is not always enough, it must be able to stop.** Before the rules could react to
  the acid ratio with less feed or none, 5 of the 30 digesters of an earlier test crashed with the controller and 3
  with the simple rule. The stop usually lasts only one or two days.
- **Stricter alarms cost gas.** In that earlier test, with an acid ratio that is as high when healthy as in Muscatine, again
  none of 30 crashed (3 with the earlier rules). The gas after 120 days was then 72 % of the start
  instead of 83 %, because feeding goes up again later.

The test also found three faults in the controller, which are now fixed. They were found on 8 other
plants, where the error in the first situation fell from 12.7 to 7.7 % and the crashes from 8 to 2:
the ramp began again every day, an alarm cut was spread over three days, and a constant error of
the model was never corrected. The feed is now also chosen in steps of 1 % instead of 5 %.

## Live system

```
replay_sensors.py --MQTT--> broker --MQTT--> model service --HTTP--> backend --HTTP--> dashboard
simulated plant            (aedes)          Python, SQLite          Node.js, Express   browser
      ^                           --MQTT------------------------->  PostgreSQL
      |                                                                |
      +------------ feed order over MQTT (only with --control) --------+
```

The **model service** judges every sensor message, makes the forecasts and works out the advice.
The **backend** keeps the long-term readings, the gas target and the operator's decisions, and
sends news to the dashboard at once. It takes the sensor limits from the model service, so the
two cannot disagree.

The **dashboard** shows the feeding advice, four instruments with their normal range, the gas
and methane forecasts, and the total feed. Amber and red appear only when something is wrong, such as an
alarm or a lost connection. The errors of earlier forecasts, the decisions, the events, the turned-down messages
and the what-if question are not on the dashboard, but the addresses below still answer them.

**Process control panel.** Below the feed advice, a drawing of the digester shows its latest values,
and one tile per control loop says what to do:

| Loop | Looks at | Who acts |
|---|---|---|
| Feeding | the feed advice above (`control.py`) | the system, after Accept or with automatic control |
| Heating | temperature and its change in 24 hours | a person, at the heater setpoint |
| Acids and buffer | pH, acid ratio (FOS/TAC) and its change in 7 days | a person: buffer and samples |
| Gas yield and quality | gas against what the feed should give, methane share against its usual level | a person: gas line and meters |
| Sensors and samples | stuck or silent sensors, a silent gateway | a person: cleaning, calibration, lab samples |

A tile turns amber (Check) or red (Act now) only when a person must do something; a calm hint is a Tip.
Each value says where it comes from (recorded, simulated or assumed). Mixing, foam and fill level,
hydrogen sulfide, ammonia and the loading rate have no sensor or no tank volume here, so the panel names them
as not watched instead of guessing. No advice gives a dose: that needs the tank volume and a titration on site.

The advice comes from rules (`src/biogas/recommend.py`), with the limits of `settings.py`. Three of them are
assumptions marked there: a temperature change of more than 1 °C in 24 hours, an acid ratio that rises by
0.1 in 7 days, and a methane share 5 points below the plant's usual share. A fixed 55 % would have warned on 82 %
of the Hainan days. **On plants that kept running**, `11_check_recommendations.py` counts how often a tile
would ask for something (Check or Act now):
- **Muscatine, heating and acids:** 2 to 3 % of the days that have a lab value. About 8 % of the days have none; on
  those days the live tile would ask for a sample.
- **Hainan, methane share:** 2 % of the days.
- **Calm tips** come more often. For acids they appear on 24 to 29 % of the days, because the healthy Muscatine
  digesters often had an acid ratio above 0.3.
- **The whole replay of demo A** was also run through the live code. The gas tile asks for something on 14 % of the
  days (red on 5 %), on the same days as the low-gas safety bar. These are the false alarms of the existing gas check
  (weakness 16 in the briefing), not a new rule.
- **Heating never fires in the replay,** because its temperature is assumed.

The sentences about a buffer such as sodium bicarbonate and about free ammonia at high pH are general chemistry,
not taken from a source in this project.

**A trained model can replace one rule later.** Every advisor is a function of the same plant snapshot that returns
the same fields (level, action, why, values). A model for one loop is written with that signature, put into
`ADVISORS` in place of the rule, and its name appears on the tile. The safety rules stay above it and alone decide
the feed. `--heater-fault` in `live_demo.py` switches the simulated heater off for the last two days of the
catch-up and the day after, so the heating tile can be seen at work.

**Two pages.** The main page `/` shows the real digester and `/simulated/` the simulated one. Each has
its own API (`/api` and `/simulated/api`), its own MQTT name, its own gas target and its own automatic control,
so real and simulated readings never mix. Without a real digester the main page shows no data.

**Connecting a real digester** (not tried yet, because there is none):

1. Its sensors or gateway send to `biogas/<name>/<sensor>`, in the same form as the replay (see
   `src/biogas/live/messages.py`), with one `heartbeat` message at least every few minutes.
2. Start a model service for it on its own port and database:
   `python scripts/serve_model.py --models final --plant farm --no-history --port 8100 --db data/farm.db`.
   `--no-history` starts it empty. It closes the first whole day it receives, and the advice says
   "low confidence" until there are enough days. Its models are still the ones trained on Hainan, so they
   must be retrained on that digester's own logbook before its forecasts can be trusted.
3. Start the backend with `REAL_MODEL_URL=http://127.0.0.1:8100` and `REAL_PLANT=farm`. Orders are not sent to
   a real digester unless `REAL_CONTROL=on` is also set; by default it only advises and a person changes the feed.

**The simulated page has two modes.**

| | Replay | Control (`--control`) |
|---|---|---|
| Feed | what Hainan really fed | what the accepted advice says |
| Gas | real | from the simulated digester |
| Accepting advice | is saved, nothing else | sends a feed order to the digester |
| Shows | how good the forecasts are on real gas | how the system controls a digester |

**How control works.** The system measures, forecasts, decides and feeds, and the next measurement shows
the result.

- Accepted advice goes to `biogas/hainan/orders/feed`. The plant checks it, follows it from the next day
  on and answers on `orders/reply`. The dashboard shows the answer.
- **You** decide: nothing is sent without your click, also not during an alarm.
- **Automatic control** accepts the advice for you: once a day, and once more if an alarm becomes stricter on
  the same day. Every order is saved and marked as automatic. A new run always starts with you.
- Automatic control needs a gas target. Without one the controller keeps the feed of the last 7 days, so after
  an alarm the feed would stay low for good.
- Without a new order the plant goes on with the last one, as long as it has contact (see above). It refuses orders that are older than the last one, that it
  cannot read, or that are larger than any day it has had.
- Advice that is more than a day old, or older than a worse alarm, can no longer be accepted.

**Result of one live run** with `--control --faults` (153 days, gas target 9,000 m³ a day, dates of the data as
with `--data-dates`). The bacteria are
slowed to 20 % from 15 June to 14 July. Both digesters are the same and get the same faults:

| | Automatic control | Nobody accepts advice |
|---|---|---|
| Gas while healthy (15 April to 14 June) | 9,492 m³ a day | 8,699 m³ a day |
| First warning | 16 June, too little gas | the same, but nobody reacts |
| Feed at the worst moment | none on 23 and 24 June | 56 t a day, as always |
| Lowest pH (daily average) | 7.10 | 4.23 |
| Gas in the last week of August | 6,603 m³ a day, still rising | almost none since 27 June, the digester is dead |

This is one digester. How the controller does on 30 different ones is in the
closed-loop test above.

| Address of the model service | Answer |
|---|---|
| `GET /health` | is the service running and connected |
| `GET /status` | latest sensor values, safety level, turned-down messages, events |
| `GET /history` | daily totals |
| `GET /forecast` | newest forecasts for 1, 7, 14 and 28 days, with an 80 % range |
| `GET /advice` | how much to feed, with an optional gas target |
| `POST /what-if` | effect of feeding more or less |
| `GET /performance` | error of the live forecasts so far |
| `GET /forecast/past` | earlier forecasts next to the gas measured later |
| `GET /sensors` | sensors with their units, believable ranges and safety limits |
| `GET /recommendations` | advice for heating, acids and buffer, gas and sensors |

The addresses below are those of the real digester. The simulated digester has the same ones under
`/simulated/api/...`, for example `/simulated/api/overview`. Without a real digester, `/api/overview` answers
`{"configured": false}` and the other `/api/...` addresses answer 503.

| Address of the backend | Answer |
|---|---|
| `GET /api/overview` | connections, plant time, safety level, events, turned-down messages |
| `GET /api/readings` | stored readings of one sensor |
| `GET /api/advice` | advice for the saved gas target, with an id |
| `PUT /api/target` | save or clear the gas target |
| `PUT /api/control` | switch automatic control on or off |
| `GET` and `POST /api/decisions` | list decisions, or accept or reject one advice by its id |
| `GET /api/stream` | live updates for the dashboard |
| `/api/sensors`, `/history`, `/forecast`, `/forecast/past`, `/performance`, `/what-if`, `/recommendations` | passed on from the model service |

**What is real in the replay.** Every message names its source:

| Reading | Source | Mark |
|---|---|---|
| Gas, purified gas, feed | real Hainan values, spread over 24 hours | `replay` |
| pH, acids, acid ratio | the simulated digester, which gets the same real feed since April 2014 | `simulated` |
| Temperature | assumed 36.5 °C with small changes | `assumed` |

With `--control` nothing after 31 March 2016 is real: gas, feed, pH and acids are marked `simulated` and the
temperature `assumed`. The digester starts with the real feed of the two years before, and its gas of those
years is calculated too. The model is the same one, trained on real gas. A real sensor only has to send the same messages, and a real plant only has to
follow the same orders.

With `--faults`, the bacteria in the replay get sick on 15 June (dates of the data), and pH and acids react. The gas stays the real gas of those days.
The check for too little gas also works on the real gas of the replay, so a few warnings come without `--faults` too.

**Result of the replay** (April to August 2016, 153 days, 19,531 messages). The models used here
were trained until March 2016 only, so they had never seen these days.

| Days ahead | Hybrid, feed plan known | Hybrid, no feed plan | Recent value carried forward |
|---|---|---|---|
| 1 | 15.2 % | 16.3 % | 17.5 % |
| 7 | 10.5 % | 20.0 % | 20.3 % |
| 14 | 12.3 % | 21.2 % | 22.9 % |
| 28 | 11.7 % | 26.8 % | 29.0 % |

The measured gas was inside the 80 % range in 82 to 94 % of the forecasts made with a plan.

**When data is bad or missing**

| Problem | What the service does |
|---|---|
| Impossible value, unknown sensor, unreadable message | turns it down, counts it, model never sees it |
| Up to 6 hours of gas missing in a day | scales the day up from the hours received |
| More than 6 hours missing | treats the day's gas as unknown |
| No feed plan | uses the model trained for that case, with its wider range |
| No usable gas for many days | uses the digestion equation alone and gives no range |
| pH, temperature or acid ratio not measured, or stuck | never advises more feed |
| Acid digester, or much less gas than the feed should give | raises an alarm and advises 15 % less feed, or none |
| No heartbeat for 10 minutes | says so and never advises more feed |
| Sensor goes silent during its alarm | the alarm stays until there is a new measurement |
| One sensor has a wrong clock | cannot move plant time, only the heartbeat can |
| A heartbeat is more than a day ahead | counts only when a second heartbeat agrees |
| Service stops and restarts | continues, the broker keeps the messages in between |
| Backend or model service stops | the dashboard says so and hides the advice, because it would be old |
| Database stops | the dashboard says so, new readings wait in memory until it is back |
| Digester gets worse after advice was shown | the old advice can no longer be accepted |
| Broker cannot be reached | no order is sent or saved, automatic control tries again every second |
| Plant does not answer an order | sends it again every 10 seconds, and the dashboard says so |
| Plant hears nothing for more than a day | it feeds half until the next order |

## Limits

- **No farm data with temperature, pH and acids was found.** The safety rules are checked on two
  digesters that treat sewage sludge and food waste, and on simulated ones. They still need a test
  on a digester with farm waste.
- **The effect of temperature and pH on gas is not validated.** The formulas are published, but the
  three temperature values, the two pH values and the retention time used in the model are assumptions,
  marked `ASSUMPTION` in `settings.py`. The temperature effect may be too strong: it halves the gas at
  25 °C, while [a study with pig manure](https://agris.fao.org/search/en/records/65df35947c7033e84bed04d2)
  found about 19 % less in total. Feed is never raised outside 33 to 40 °C.
- **The simulated digester has a lower acid ratio when healthy** (about 0.08) than the real digesters in
  Muscatine (0.23), so its alarms come later than they would there.
- **The known feed plan is what the plant really fed.** A real plan will not be followed
  exactly, so errors in use will lie between the known and unknown cases.
- **The forecasts cannot see sick bacteria.** The model learned from a plant without pH and acids. In the run
  above without control it still expected about 6,400 m³ a day on 1 July, when the gas had already stopped. During
  a strong alarm every forecast is therefore marked as uncertain, and the safety rules decide, not the forecast.
- **Recovery is slow.** After a stop the feed grows by at most 15 % above the last 7 days, so the digester was at
  73 % of its gas target seven weeks after the bacteria were healthy again.
- **The controller changes the amount of feed, not the mix.** Fitted yields of pig manure
  (48 to 243 m³/t) and other organic waste (53 to 218 m³/t) differ too much between periods.
- **The controller has only been tested on simulated digesters**, also in the live system. Their tank size, retention
  time and acid buffer are assumptions, marked `ASSUMPTION` in `digester.py`. The simulated
  accidents are made up. The comparison between controllers is more reliable than the exact
  numbers, and none of it replaces a test on a real plant.
- **The final model was picked with the same test days that are reported here**, so its
  scores may be slightly optimistic.
- **The live system is for use on one computer.** It has no login and no encryption, so it only
  listens on 127.0.0.1. Add both before connecting real sensors over a network.
- If the broker itself stops, the messages it was holding are lost. If the backend is killed, up to
  half a second of readings can be missing from PostgreSQL. The model service keeps its own copy.
- The model is fitted to one plant. Another plant needs its own data.

## Sources

- Temperature and pH equations: Alzate Ibañez et al. 2017, [arXiv:1706.02187](https://arxiv.org/abs/1706.02187).
- Operating limits: Climate Technology Centre and Network,
  [Technical Guidelines for the Operation and Management of Biogas Facilities](https://www.ctc-n.org/system/files/dossier/3b/Annex%20_%20Technical%20Guidelines%20for%20the%20Operation%20and%20Management%20of%20Co-Digestion%20Biogas%20Facilities.pdf).
- Simulated digester: Haugen, Bakke and Lie 2013,
  [Adapting Dynamic Mathematical Models to a Pilot Anaerobic Digestion Reactor](https://doi.org/10.4173/mic.2013.2.1).
  Its pH part uses the constants of [ADM1 in bsm2-python](https://bsm2-python.readthedocs.io/user_guide/bsm2_python_components/wwt_components/anaerobic_digester/).
- Limits for reducing and stopping the feed: Hach,
  [AT1000 Biogas Titrator](https://cdn.hach.com/7FYZVWYB/at/bn8cvr65b5wv8f3pg4ks72n/DOC0625220233.pdf), table of
  FOS/TAC ratios. These are values from experience, not from an experiment.
- Muscatine data: MIT licence, `data/Public datasets/Muscatine`.
- Hainan data: no licence was found. Cite the source and do not republish the raw file.
