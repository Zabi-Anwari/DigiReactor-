# From prototype to industrial bioreactor control system

Plan of 14 December 2026. It says what must change, where in the code, how, in which order, and how we will know
that it works.

> **Progress, 14 December 2026.** Built after this plan was written: problems 1, 2, 3, 4 and 6, and the order check for a lost connection.
> Results and open points are in the [README](../README.md), "When sensors or the connection fail". The programs in `audit/` and their printed
> results describe the project **before** this work, so some of them do not run or give other numbers now. Two things differ from section 5.4: low gas
> also cuts the feed, because there is no form yet for a sample by hand, and a stuck sensor is tested now. Still open in phase 1: the form for hand samples,
> problem 19 (a better test digester) and the separate plant controller. The simulated plant plays that part today.

## 1. The short answer

**Today the project is a good prototype, but it must not control a real digester yet.** The reason is not the model.
The reason is that the system believes everything it is told. A stuck sensor, a lost connection, a stop order that
does not arrive or one message from a stranger can cost the digester, and nothing notices it.

- **No rewrite.** The structure is clean and can stay. Most of the work is new parts around it.
- **The order:** make it fail safe, make it fit any plant, protect it, look after the model, test it like a real
  installation, then a pilot plant.
- **Phases 0 to 5 need no sensor and no digester,** only normal computers. They take one developer about four months.
- **Programming alone cannot finish it.** After phase 5 the software is ready for a pilot plant. Only a pilot of about
  a year can make it ready for sale, because the rules have never met a real sick digester.

## 2. How this was checked

I read all the code, then attacked it with test programs. They are in [audit/](audit/), with their printed results in
[audit/results.txt](audit/results.txt), so every test of this plan can be repeated. Numbers about the project before this plan come from its
[README](../README.md). No code of the project was changed, and all its 63 Python and 19 backend tests pass. Two kinds of numbers appear below, and
they must not be mixed:

- **[real]** comes from the data of the Hainan or Muscatine plants.
- **[simulated]** comes from the simulated digester. It shows which protection is better than another. It does not show
  how many real digesters would survive.

Phase 1 starts by turning these programs into automatic tests.

## 3. What is already good and should stay

| Part | Why it stays |
|---|---|
| Safety rules before the model | [simulated] 0 of 30 digesters crash with them, 30 of 30 without |
| Hybrid model: digestion equation and ridge regression | small, trained in seconds, can be explained, no impossible what-if answers in the test |
| Tests in time order | models never see the days they are tested on |
| Message checks | impossible values, unknown sensors and broken messages never reach the model |
| Separate programs for sensors, model, backend and dashboard | each can be repaired or replaced alone |
| Every reading names its source | simulated values are never shown as real |

The error is also normal for this industry. In Germany a full-scale plant was fed for 36 days by a simple regression
model, fully automatically. Its daily gas was
[16.1 % off the forecast](https://pmc.ncbi.nlm.nih.gov/articles/PMC9024721/). Ours is 15.2 % off, one day ahead [real].
They are different plants, so this is not a ranking. It shows that regression can do this job.

## 4. What is missing

### 4.1 What can kill a digester

The plant side is played by `Tank` in `replay_sensors.py` today. What is missing there must not be missing in a real plant controller.

| # | Problem | What the test showed | Where |
|---|---|---|---|
| 1 | **A stuck sensor is not noticed.** Only impossible values are refused. An acid value that never changes looks perfect. | [simulated] Acid sensor stuck while the bacteria are sick: 16 of 16 digesters die, although pH is measured correctly | [control.py:58](../src/biogas/control.py#L58), [plant.py:220](../src/biogas/live/plant.py#L220) |
| 2 | **Very low pH never stops the feed.** It only asks for 15 % less. Only the acid ratio can stop it. | [simulated] Same test with a stop below pH 6.8: at least 15 of 16 survive | [control.py:101](../src/biogas/control.py#L101) |
| 3 | **When the connection is lost, the plant repeats the last order for ever.** | [simulated] 30 days without connection while the bacteria are sick: 16 of 16 die. With half the feed: none | [replay_sensors.py:99](../scripts/replay_sensors.py#L99) |
| 4 | **A lost stop order is never sent again.** The decision is saved first and then counts as done. | One order in one hour without an answer. No second try, no alarm | [control.js:73](../backend/src/control.js#L73), [control.js:92](../backend/src/control.js#L92) |
| 5 | **Any program that reaches the broker can feed the digester or hide an alarm.** There is no login, and the plant does not ask who sent an order. Today only programs on this computer reach it. With real sensors it must be open to a network. | An unknown sender ordered 186 t a day instead of 56 t, and it was accepted. Three false acid values turned "stop" into "normal" | [broker.js:7](../broker/broker.js#L7), [replay_sensors.py:72](../scripts/replay_sensors.py#L72) |
| 6 | **One wrong clock blocks the control, and a silent gateway is not noticed.** Nothing compares plant time with the real time. | One heartbeat 31 days ahead: no day closes for a month, even with good data. Gateway silent: the level stays "normal" for ever | [plant.py:77](../src/biogas/live/plant.py#L77), [api.py:69](../src/biogas/live/api.py#L69) |

### 4.2 What gives wrong numbers or wrong rules at another plant

| # | Problem | What the test showed | Where |
|---|---|---|---|
| 7 | **Only hourly amounts are understood.** | A sensor that sends every minute: 8,640 m³ a day becomes 144 m³, without a warning | [plant.py:128](../src/biogas/live/plant.py#L128) |
| 8 | **Time zones are cut off or refused.** | `05:00+08:00` is read as 05:00 by the model service and refused by the backend, so the two databases differ | [messages.py:74](../src/biogas/live/messages.py#L74), [live.js:12](../backend/src/live.js#L12) |
| 9 | **One set of limits for every plant.** Farm plants can be [stable at an acid ratio of 0.4 to 0.6](https://www.mdpi.com/1996-1073/12/6/1179/htm). Our rules feed less above 0.5 and stop at 0.6. | [simulated] A healthy digester with a normal ratio of 0.45 never gets more feed. At 0.55 the rules starve it: 3 % of the gas is left after four months | [settings.py:13](../src/biogas/settings.py#L13) |
| 10 | **"hainan" is written into 22 files**, with its five feeds and its largest amounts. Neither database knows which plant a value belongs to. | A second plant needs changes in the code | [messages.py:24](../src/biogas/live/messages.py#L24), [store.py:18](../src/biogas/live/store.py#L18), [schema.sql:2](../backend/src/schema.sql#L2) |
| 11 | **Gas has no reference condition.** Only "m³" is written. | The same gas fills 7 % more space at 40 °C than at 20 °C. A meter without correction can be wrong by that much between a cold and a hot day | [messages.py:32](../src/biogas/live/messages.py#L32) |

### 4.3 What an industrial product has, and this one does not yet

| # | Missing | Today | Where |
|---|---|---|---|
| 12 | Login, roles, and who did what | decisions are saved without a person | [app.js:28](../backend/src/app.js#L28), [schema.sql:12](../backend/src/schema.sql#L12) |
| 13 | Alarms that reach a person | an alarm is only seen by somebody who looks at the dashboard, and nobody must confirm it | [plant.py:238](../src/biogas/live/plant.py#L238) |
| 14 | Programs that start by themselves | one console starts everything, and ends everything when one part stops | [live_demo.py:131](../scripts/live_demo.py#L131) |
| 15 | Versions of the model | files are overwritten. No score, no way back, and the file format can run foreign code when it is opened | [bundles.py:55](../src/biogas/bundles.py#L55) |
| 16 | Training during use | [real] a model that is never trained again has about twice the error after a year, 7 to 28 days ahead | [bundles.py:33](../src/biogas/bundles.py#L33) |
| 17 | Backup, restore, and limits for old data | none. With a year of minute values, asking for the newest values takes more than a second, and this is asked every second | [store.py:121](../src/biogas/live/store.py#L121) |
| 18 | Version control and automatic tests | no git, no test run after a change. Indirect packages are neither fixed nor watched, and some installed ones have known holes, for example starlette, anyio and pillow | [requirements.txt](../requirements.txt) |
| 19 | A test digester that breaks like a real one | [simulated] ours survives five times the usual feed from one day to the next. Real ones fail much earlier, see section 6 | [digester.py](../src/biogas/digester.py) |
| 20 | The right to sell it with this data | no licence was found for the Hainan data, so a product should not contain the data or a model trained on it unless the owner agrees | [README.md](../README.md) |

## 5. The target design

### 5.1 Six rules for every later decision

1. **The plant has the last word.** The plant controller checks every order and can live without our software.
2. **No single sensor decides alone that all is well.** Every safety reading is checked against another one.
3. **Silence is never "normal".** No data, no answer or a wrong clock ends in a safe state and an alarm.
4. **The simple rule controls, the model advises.** The model forecasts, plans and watches. It is never part of a safety stop.
5. **Nothing about a plant is in the code.** It is in one file per plant.
6. **Everything leaves a trace:** who, when, which model version, and what the plant really did.

### 5.2 Picture

```
PLANT SITE (works without internet)

  certified safety devices, own wiring, never our software:
  gas pressure, level, explosion protection, emergency stop

  sensors --> PLANT CONTROLLER --> feeder         simulated now, a PLC later
                |         ^
   measurements |         | orders: who, how much, valid until when
                v         |
              GATEWAY <--> BROKER                 login and encryption
                            |  ^
                            v  |
  1 SENSOR CHECK --> 2 SAFETY RULES --> 3 SIMPLE RULE --> 4 OPERATOR or AUTOMATIC --> order
         ^                                    ^
         | expected gas                       | forecast, what-if
         +----------- MODEL SERVICE ----------+

  all values --> one PostgreSQL --> DASHBOARD with login and roles --> alarms to the phone

CENTRAL, optional: training, model versions, backups. Data goes out. No order comes in from here.
```

The order check follows the idea of
[NAMUR NE 178, "Verification of Request"](https://www.valveworldexpo.com/en/Media_News/News/Business_News_Archive/Newly_published_NE178_NAMUR_Open_Architecture_Verification_of_Request)
from the process industry: the plant checks who asks and whether the value is allowed, then accepts it and reports back.

### 5.3 The plant controller

| Check | What it does |
|---|---|
| Switch at the cabinet | in "local" no order counts |
| Own stop | very low pH or a very high acid ratio: no feed, whatever the order says |
| Order check | known sender, right plant, newer than the last one, still valid, not above the limits of this plant, not too big a step |
| Portions | splits the daily amount over the day |
| Answer | accepted or refused with the reason, and later what was really fed |
| Connection lost | keeps the last order for one day, then feeds half until the connection is back |

[simulated] What should the plant feed when no order arrives for 30 days and the bacteria are sick?

| Feed without connection | Dead of 16 | Gas in the last two weeks, share of the start |
|---|---|---|
| as before (today) | 16 | dead |
| 75 % | 6 | 90 % in the ten that live |
| **50 %** | **0** | **92 %** |
| 25 % | 0 | 51 % |
| nothing | 0 | 15 % |

If the digester is healthy, half the feed costs about half the gas of these 30 days. Afterwards it is back to normal.

### 5.4 The sensor check

- **Stuck, jumping or old value:** the sensor is marked as wrong and no longer counts as good news. This part is not tested yet.
- **Gas check:** the gas of the last two days is compared with what the digestion equation expects from the feed. Below 70 % of the
  usual relation somebody must take a sample by hand, and then every day until all is normal.
  [real] At Hainan, which kept running, this would have called about 7 times a year.
- **Weekly hand sample:** finds slow changes, which the gas check sees too late.
- **Acid values are laboratory values at most farm plants,** so this plan does not need an online acid sensor. Today a value older than
  48 hours blocks every increase of the feed ([settings.py:64](../src/biogas/settings.py#L64)). With one sample a week, a healthy plant was blocked on 20 of 28
  days in the test. So the time between samples becomes a setting of the plant.
- **Stop below pH 6.8:** the last line when the acid value is wrong. [real] In Muscatine, a plant that never failed, pH was below
  6.8 on about 4 days a year. With a limit of 7.0 it would be 21 to 29 days, and
  with 6.5 most simulated digesters die. So 6.8 is the middle. The right limit differs from plant to plant.

[simulated] Dead digesters of 16. The bacteria are slowed to 20 %:

| Acid and pH sensors | At once | Over 30 days |
|---|---|---|
| all true | 0 | 0 |
| only the acid sensor stuck, rules of today | 16 | 16 |
| only the acid sensor stuck, with a stop below pH 6.8 | 0 | 0 or 1 |
| both stuck, rules of today | 16 | 16 |
| both stuck, with gas check | 0 | 1 or 2 |
| both stuck, with a hand sample every 2 or 3 days | 0 | 0 |
| both stuck, with a hand sample every week | 2 | 0 |
| **both stuck, with gas check and weekly hand sample** | **0** | **0** |

Two numbers mean that the simple rule and the controller with the model gave different results. When a hand sample differs clearly from the sensor, the
test uses the true values from the next day on, because the sensor is repaired or somebody takes a sample every day. The last row made as much gas
as a plant with true sensors.

## 6. The model

**Its job:** forecast, what-if questions, weekly planning and the gas check. Not the control itself. In the closed-loop test the simple
rule was closer to the gas target in most situations, and it works from the first day without training.

### 6.1 The first year at another plant

This is the most useful result for the model. It is about a plant that already runs normally and gets this system. Starting an empty
digester is the most dangerous time, it was not tested, and it needs a plan from a biogas engineer.

Error in % on about 500 days, trained only on the days just before them [real]:

| Days of own data | 7 days ahead: equation alone | 7 days ahead: hybrid | 28 days ahead: equation alone | 28 days ahead: hybrid |
|---|---|---|---|---|
| 75 | **16.9** | 37.2 | **32.3** | 79.0 |
| 90 | **16.8** | 35.8 | **33.2** | 42.9 |
| 120 | **14.4** | 32.3 | **26.7** | 37.7 |
| 150 | **17.7** | 23.1 | **32.9** | 53.4 |
| 180 | 14.7 | 15.6 | 24.7 | 26.2 |
| 240 | 14.5 | 14.6 | 24.1 | 23.6 |
| 300 | 13.8 | 13.8 | 19.4 | **17.5** |
| 365 | 11.6 | 11.9 | 16.7 | **15.6** |
| "stays the same" | 26.5 | 26.5 | 48.5 | 48.5 |

**With little data the final model is the wrong choice.** The digestion equation alone is far better in the first five months. More data does not help in
every step (see 150 days), so each plant must be tested again and again. For the next day nothing is
clearly better than "stays the same" (20.1 %) before about six months.

| Months with this system | Control | Forecast | Samples by hand |
|---|---|---|---|
| 0 to 3 | simple rule and safety rules | none, data is collected | Monday, Wednesday and Friday, as the German plant did, because the gas check cannot work yet |
| 3 to 10 | the same, with gas check | equation alone | once a week, and when the gas check calls |
| from 10 to 12 | the same | hybrid, when it passes the gate below. It is clearly better only for 28 days ahead | the same |

**A short cut:** ask for the old logbook first. Daily gas and feed of one year are enough to start with the full model at once.

### 6.2 What to change

| What | Now | Then |
|---|---|---|
| File | pickle, can run foreign code | JSON with coefficients, equation, data period, code version and scores |
| Service | loads PyTorch although the final model does not use it | without it: 185 instead of 348 MB of memory, about half the time to start, 481 MB less to install |
| Training | once, only Hainan | every month by itself, for any plant, from the database |
| Watching | a list of errors | an alarm when the error of the last 30 days is much higher than in the test, or not better than "stays the same" |

**The gate for a new version.** It is tested on the last 60 days, which it has not seen. It must not be worse than the version in use, must beat
"stays the same", must give no impossible what-if answer, and its 80 % range must hold at least 70 % of the values. An engineer approves it. The old version stays
ready for a way back.

**How often to train** [real], error in %, first training after one year:

| | 1 day | 7 days | 14 days | 28 days |
|---|---|---|---|---|
| never again | 18.7 | 16.9 | 22.9 | 20.6 |
| every 60 days | 16.1 | 11.7 | 16.5 | 15.9 |
| every 30 days | 15.8 | 12.7 | 15.8 | 15.9 |
| every 7 days | 15.0 | 11.5 | 14.0 | 15.1 |

The longer it runs, the bigger the gap. More than a year after the training, "never again" has 20.0 % at 7 days, and "every 60 days" has 10.1 %.
"Stays the same" has 20.3 %, so a model that nobody trains again is then about as bad as no model.

**The feed plan may be rough, but it must be honest** [real]. If every day is 20 % off at random, the 7-day error rises only from 10.5 to 11.1 %.
If the plant always feeds 20 % less than it planned, it rises to 16.9 %. Without a plan it is 20.0 %.

### 6.3 Research, only after the safe system works

1. **An estimator for what nobody measures.** It joins hourly gas with late laboratory values and estimates the state of the bacteria. There is
   [a design for farm digesters](https://arxiv.org/html/2512.20354v1), but its authors have only tested it in simulation.
2. **Optimising control (MPC)**, only if it beats the simple rule on new simulated digesters, and later on a real one.

Before both, the test digester must get better. It survives 12.5 kg of digestible solids per m³ and day. Published laboratory digesters failed at
[3.4](https://pmc.ncbi.nlm.nih.gov/articles/PMC6498497) and [about 4](https://pmc.ncbi.nlm.nih.gov/articles/PMC4176306/) kg of organic solids. It also knows
no ammonia, which is [an important reason for digesters to fail](https://pmc.ncbi.nlm.nih.gov/articles/PMC6284035) when the feed is rich in nitrogen.
Until this is done, no test can prove protection against overfeeding. This is why it belongs to phase 1.

## 7. Where to build it

| Place | Work | Phase |
|---|---|---|
| **new** `tests/safety/` | the programs of [audit/](audit/) as automatic tests. They fail at first, then we repair | 1 |
| **new** `plant_controller/` | section 5.3. `Tank.take` and `Tank.feed_on` move here from [replay_sensors.py](../scripts/replay_sensors.py). Later the same rules go into the PLC, with the same tests | 1 |
| **new** `src/biogas/health.py` | section 5.4 | 1 |
| [control.py](../src/biogas/control.py) | stop for low pH. Limits from the plant file, and a warning when a value leaves the plant's own normal level | 1, 2 |
| **new** `src/biogas/simple_rule.py` | `SimpleRule` moves here from [closed_loop.py:180](../src/biogas/closed_loop.py#L180) and becomes the standard controller. The hybrid becomes a choice | 1 |
| [live/plant.py](../src/biogas/live/plant.py) | real time next to plant time, only small clock jumps, an operator can correct the clock, units and intervals | 1, 2 |
| [backend/src/control.js](../backend/src/control.js) | life of an order: created, sent, accepted, fed, expired. Sent again until the plant answers, then an alarm. New table `orders` | 1 |
| [digester.py](../src/biogas/digester.py) | ammonia, slower bacteria, fails at realistic loads | 1 |
| **new** `plants/hainan.json` | feeds, tank, limits, time zone, sensors, contacts. JSON, because Python and Node read it without a new package | 2 |
| [live/messages.py](../src/biogas/live/messages.py) | UTC, unit, kind (rate, amount or counter), quality, plant. Gas in normal m³ | 2 |
| [live/store.py](../src/biogas/live/store.py), [schema.sql](../backend/src/schema.sql) | one PostgreSQL, plant id in every table. Only one program judges messages, today two do it with different rules | 2 |
| [data.py](../src/biogas/data.py) | import of any old logbook with a report of what looks wrong | 2 |
| [broker/](../broker/broker.js) | login per device, encryption, and rights: a sensor writes only its own topic, only the backend writes orders | 3 |
| **new** `backend/src/users.js`, `alarms.js` | login and four roles (viewer, operator, engineer, administrator), history of every action. Alarms with priority, confirmation and a message to the phone | 3 |
| [bundles.py](../src/biogas/bundles.py) | section 6.2: JSON files, register of versions, gate, way back | 4 |
| [dashboard/](../dashboard/js/app.js) | hand sample form and state of every order (1), login and alarm list (3), model versions (4) | 1, 3, 4 |
| **new** `gateway/` | driver for OPC UA or Modbus. The simulator is one more driver | 5 |
| **new** `deploy/` | install, start after power-on, update and way back, backup and restore, log files | 5 |

## 8. Phases

The weeks are rough guesses for one developer. A phase is finished when its check is passed, not when the time is over.

| Phase | Problems solved | Finished when | Weeks |
|---|---|---|---|
| **0 Ground** | 18 | one command installs the project on an empty computer and all tests pass there. A change that breaks a test is stopped | 1 |
| **1 Fail safe** | 1 to 6, 19 | every fault of this audit is an automatic test. On 30 new simulated digesters that break at realistic loads, none dies from these faults. On the real Hainan days, trained on a full year, the gas check calls at most 8 times a year | 4 to 5 |
| **2 Any plant** | 7 to 11 | Hebei runs next to Hainan with its own file and no change in the code. Hourly, minute and counter data give the same daily total | 2 to 3 |
| **3 People and protection** | 12, 13 | a message without the right login is refused. Every decision shows a person. An alarm reaches a phone and repeats until somebody confirms it | 3 |
| **4 Model care** | 15, 16, 20 | the system trains itself month by month through two years of old data, refuses a bad model that we give it on purpose, and can go back. The package for a new plant contains no Hainan data | 2 to 3 |
| **5 Ready to install** | 14, 17 | 30 days in real time without a stop against a simulated PLC, while programs are killed, the network is cut and the disk fills. The backup is restored on another computer. A person who does not know the project installs it with the manual | 4 |
| **6 Pilot plant** | proof | see section 9 | a year or more |

## 9. The pilot plant, and what we cannot do alone

This starts only after phase 5, so the decision to use no hardware before the system is complete stays valid.

| Step | The system may | Next step when |
|---|---|---|
| A. Watch | only read. Its alarms and forecasts are compared with what the operators do | 3 months, and every sensor was checked against the laboratory |
| B. Advise | show advice, people feed | the forecast beats "stays the same" at this plant, and the engineer has set the limits |
| C. Control with a person | send an order after a click, within narrow limits | 3 months without an unsafe order |
| D. Automatic | send orders by itself, within the limits of the plant controller | always with a person on call |

**People we need then:** a biogas engineer for the limits, an automation engineer for the PLC and the cabinet, a safety engineer for the risk
analysis and the certified devices, and an independent security test.

**Our software must never be a safety device.** Gas pressure, level, explosion protection and emergency stop need certified devices with their own
wiring. The British safety authority HSE says that such systems
[should be independent of the control system](https://www.hse.gov.uk/comah/sragtech/techmeascontsyst.htm). It also asks to watch for stuck
signals and to go to the safe state when a signal or the power is lost. These are rules 2 and 3 of section 5.1.

**Rules to check with experts in the country of use:** functional safety (IEC 61511), security of control systems (IEC 62443), alarms
(IEC 62682), biogas systems (ISO 24252) and explosion protection. In the EU also the machinery and the cyber resilience regulations. I have not read these
standards in full, so this is a list of questions, not of answers.

## 10. What I would not do

- **No rewrite and no new framework.** It would cost months and make no digester safer.
- **No control from the cloud.** The plant must run without internet. The cloud may only get copies.
- **No bigger neural network.** The hybrid with the LSTM was not clearly better than the one with ridge regression, and one plant gives only 365 days of data a year.
- **No new features before phase 1.** A new chart does not help a dead digester.
- **No claims of accuracy from simulated gas.** Only the replay of real days may be quoted.

## 11. What is still unknown

- All results about dying digesters are simulated, with faults that I made up.
- **The new limits may still move.** Stop at pH 6.8, gas check at 70 % and half the feed were chosen on 16 digesters of a simulator that forgives too
  much. They are sensitive: with a stop at pH 6.5 instead of 6.8 most digesters died. Phase 1 must choose and check them again on the better test digester, and
  each real plant needs its own values.
- The forecasts are tested on one farm plant. On the second dataset (Hebei) nothing was better than "stays the same", because the feed there
  does not explain the gas.
- The system changes only the amount of feed. The mix, the gas storage and the price of electricity are not part of it. A plant may ask for them.

## 12. Sources

- Automatic feeding with a regression model at full scale: [Dittmer et al. 2022](https://pmc.ncbi.nlm.nih.gov/articles/PMC9024721/)
- Acid ratio of farm plants: [Wilches et al. 2019](https://www.mdpi.com/1996-1073/12/6/1179/htm)
- Overload: [Wu et al. 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6498497), [Babaee et al. 2013](https://pmc.ncbi.nlm.nih.gov/articles/PMC4176306/)
- Ammonia in general, a laboratory study without manure: [Bonk et al. 2018](https://pmc.ncbi.nlm.nih.gov/articles/PMC6284035)
- Estimator for farm digesters: [Hellmann et al. 2025](https://arxiv.org/html/2512.20354v1)
- Order check: [NAMUR NE 178](https://www.valveworldexpo.com/en/Media_News/News/Business_News_Archive/Newly_published_NE178_NAMUR_Open_Architecture_Verification_of_Request),
  [explained by Yokogawa](https://www.yokogawa.com/eu/blog/chemical-pharma/en/verification-of-request/)
- Independent safety functions: [HSE, Control systems](https://www.hse.gov.uk/comah/sragtech/techmeascontsyst.htm)
- Known security holes: [OSV database](https://osv.dev), asked on 14 December 2026 for 150 installed packages
