# Guide for presenting the project to my advisor

Checked against the code, the saved models and two new demo runs on 14 December 2026.

## 1. The project in one minute

> "My project forecasts how much biogas a digester will make in the next 1 to 28 days, and advises how much to feed.
> I trained it on 884 days of real data from a large plant in Hainan, China. The final model joins a digestion equation
> with ridge regression. I also trained an LSTM and compared them. Around the model I built a complete system: simulated
> sensors, a message broker, a model service, a database, a backend, a dashboard and automatic control with safety rules.
> It is a working prototype. No real sensor and no real digester has ever been connected. The control part was only
> tested on a simulated digester."

**"Ready" means:** ready as a working software demonstration. It is **not** ready to run a farm.

The app is called **AgroDigest Control**. This is only a working name. Nobody checked if a company already uses it.

## 2. What to do before the meeting

1. **Start a new demo.** A demo started before 14 December 2026, 14:30 still shows the old dates. Close it with Ctrl+C in its window.
   A new demo cannot start while the old one is running.
2. **Practise both demos** of section 9, on the same computer that you will use. The demo needs no internet.
3. **Make screenshots or a short video**, in case something fails.
4. **Tell your advisor about the Hainan data source** (section 3). Ask if it is acceptable. This is the biggest open question.
5. **Say that you used an AI coding assistant.** Claude wrote the code and ran the tests at your request. You made the decisions. Check your
   university's rule for this before the meeting.
6. **Be able to explain four files in your own words:** `src/biogas/mechanistic.py` (equation), `forecaster.py` (hybrid),
   `control.py` (safety and advice) and `evaluate.py` (how it was tested).
7. **Bring slides or a report if your advisor expects them.** The project has neither. It has a README, four figures in
   `results/figures` and this guide.

## 3. The datasets

### The dataset that trained the model: Hainan

| | |
|---|---|
| What | Daily log of one full-scale biogas plant in Hainan, China |
| Days used | 884 days, 1 April 2014 to 31 August 2016. Your advisor asked for at least three months |
| Size of the plant | on average 44 t of feed and 6,366 m³ of gas a day. This is an industrial plant, not a small farm |
| Feed | bagasse 35 %, cassava 27 %, pig manure 20 %, liquid waste (fish water, alcohol) 8 %, other organic waste 10 % |
| Agricultural share | about 82 % (bagasse, cassava and pig manure) |
| What the model uses | raw gas a day and tonnes of each feed a day |
| What is missing | temperature, pH, acids and measured methane |
| Why it stops in August 2016 | after that, city kitchen waste and toilet waste enter the plant |
| Cleaning | 30 days without a usable gas value, 21 days of operating stops kept, one typing error fixed. All changes are in `data/processed/hainan_cleaning_log.csv` |

**Be open about the source.** The file comes from a [GitHub project](https://github.com/Polmol0703/Biogas_TS_Prediction). I compared the
Excel file, and it is identical. The page calls itself the repository of "BioTesseract Team 2, Spring 2018", so it looks like a student team project.
It names no scientific paper, and it has **no licence**. So the data is public, but it is not "open source" in the strict sense, and I
cannot prove its quality with a paper. Do not publish the raw file again.

### The other datasets

| Dataset | Used for | Why not for the main training |
|---|---|---|
| [Hebei, China](https://github.com/Srpihot/prediction-for-characteristics-of-digestion-products), 395 days, MIT licence, [published study](https://www.sciencedirect.com/science/article/pii/S1385894724070736) | second test, measured methane share | only one total feed volume. Temperature and acids are copied from one year to the next |
| [Muscatine, USA](https://github.com/hunter-schroer/municipal-biogas-forecasting), two digesters, 1,103 days, MIT licence | only to check the safety rules on real pH and acids | sewage and food waste, not agricultural |
| [Mendeley](https://data.mendeley.com/datasets/gk3f363sfg/1), four farm digesters, 2024 | looked at, not used | the feed is always 20 kg, so a model cannot learn what feeding does |
| [Kaggle](https://www.kaggle.com/datasets/ivandaudt/biogas-production-bgs-domestic-biodigestor), cow manure, Brazil | looked at, not used | no feed, pH or methane |
| [SEMPRE-BIO](https://zenodo.org/records/15691684), 167 days | looked at, not used | a 72-litre test reactor. Models did not beat "same as yesterday" |

## 4. The algorithms and their accuracy

### What was trained

| Model | Type |
|---|---|
| Ridge regression | linear regression that avoids extreme weights |
| Random forest | 300 decision trees |
| LSTM | neural network that reads the last 21 days. Average of 3 networks |
| Digestion equation | biology: each feed is stored in the tank and slowly becomes gas. Its speeds and gas yields are fitted to the data |
| **Hybrid with ridge (final)** | the equation first, then ridge regression corrects its error |
| Hybrid with LSTM | the equation first, then the LSTM corrects its error |
| Stacking (two versions) | a mix of several models |

**The final model's six inputs:** last gas value, average gas of 7 and of 28 days, the gas that the equation expects, how much that changes, and the
equation's recent error.

**How it was tested:** always trained on the past and tested on later days (July 2015 to August 2016, about 410 days). No random mixing of days, because
that would let the model see the future.

### Average error on Hainan, when the feed plan is known

The error is a share of the average gas. Lower is better. R² is in brackets, 1 is perfect.

| Model | 1 day ahead | 7 days | 14 days | 28 days |
|---|---|---|---|---|
| Simple guess: gas stays the same | 21.5 % (0.78) | 28.6 % (0.57) | 41.0 % (0.06) | 51.2 % (-0.41) |
| Ridge regression | 17.1 % (0.87) | 15.0 % (0.90) | 17.4 % (0.87) | 20.6 % (0.79) |
| Random forest | 19.5 % (0.82) | 25.4 % (0.68) | 33.3 % (0.32) | 40.2 % (0.07) |
| LSTM | 18.3 % (0.86) | 20.0 % (0.78) | 23.7 % (0.73) | 21.1 % (0.77) |
| Digestion equation | 17.8 % (0.87) | 12.7 % (0.92) | 17.3 % (0.87) | 19.5 % (0.83) |
| Stacking, all models | 17.0 % (0.87) | 13.6 % (0.91) | 16.9 % (0.87) | 18.4 % (0.83) |
| **Hybrid with ridge (final)** | **16.8 % (0.88)** | **13.3 % (0.92)** | **17.9 % (0.85)** | **15.4 % (0.88)** |
| Hybrid with LSTM | 17.2 % (0.87) | 12.3 % (0.92) | 16.4 % (0.87) | 16.6 % (0.86) |

One day ahead, 16.8 % means about 1,100 m³ wrong on an average day of about 6,600 m³. "7, 14 and 28 days" means the average gas of the week that ends on that day.

**Why ridge and not LSTM?** Both hybrids have about the same error. I chose ridge because all its answers to "what if I feed more?" were
possible. The hybrid with LSTM gave impossible answers in 7 % of the questions. Ridge is also smaller, faster and easier to explain.

### When the feed plan is not known

| | 1 day | 7 days | 14 days | 28 days |
|---|---|---|---|---|
| Hybrid with ridge | 21.1 % | 27.4 % | 40.0 % | 49.9 % |
| Simple guess | 21.5 % | 28.6 % | 41.0 % | 51.2 % |

**Without a feed plan the model is hardly better than guessing.** Always say this together with the good numbers.

### The numbers of demo A

The dashboard does not show them. The window where demo A runs prints them at the end ("Forecasts scored against the gas measured later").
They come from the replay of April to August 2016, 153 days. I ran it again today and got the same numbers.

| | 1 day | 7 days | 14 days | 28 days |
|---|---|---|---|---|
| Hybrid, plan known | 15.2 % | 10.5 % | 12.3 % | 11.7 % |
| Simple guess | 17.5 % | 20.3 % | 22.9 % | 29.0 % |

The models in the app were not trained on these days. But these days are part of the test period that helped me to choose the final model, so the
numbers may be a little too good.

## 5. The models connected to the app right now

**Eight forecasting models are connected, and all have the same type: digestion equation + ridge regression.**

| | 1 day | 7 days | 14 days | 28 days |
|---|---|---|---|---|
| Feed plan known | model 1 | model 2 | model 3 | model 4 |
| Feed plan not known | model 5 | model 6 | model 7 | model 8 |

- They are in `models/replay`, four files with two models each. The fitted equation is the same in all eight. Only the ridge part differs.
- Only four work at one moment, one for each distance: "plan known" if a feed plan arrived, otherwise "plan not known". The feeding advice uses model 2.
- They were trained until **31 March 2016**. The demo then shows the days after that, which they have not seen.
- Eight more models in `models/final` were trained on all 884 days. They are saved for later and are **not** connected.
- **The LSTM, the random forest and the stacking are not in the app.** They were only trained for the comparison.

These parts of the app are **not** machine learning:

- **Methane:** average methane share of the last 14 days times the gas forecast.
- **Safety rules:** fixed limits for pH, temperature and acids, from published guides.
- **Feeding advice:** tries feed amounts with the 7-day model and takes the smallest one that reaches the gas target.
- **Simulated digester:** published equations for living bacteria, acids and pH. It plays the role of the plant.

## 6. How the system works

```
Simulated plant  --MQTT-->  Broker  --MQTT-->  Model service  --HTTP-->  Backend  -->  Dashboard
(sensor values)                                (Python)                  (Node.js)     (browser)
      ^                                         SQLite                   PostgreSQL        |
      |                                                                                    |
      +------------------- feeding order, after "Accept" or automatic control -------------+
                           (goes through the backend and the broker)
```

1. The simulated plant sends gas, feed, temperature, pH and acids as MQTT messages, like real IoT sensors would.
2. The model service refuses impossible values, for example pH 14.
3. It checks the safety rules **before** it asks any model: normal, hold, reduce or stop feeding.
4. It forecasts the gas and gives one advice, for example "feed 5 % more".
5. A person accepts or rejects it, or automatic control accepts it.
6. The order goes back to the simulated digester, which reacts. Then everything starts again.

| Safety level | When | What happens |
|---|---|---|
| Normal | all values are fine | feed changes by at most 15 % |
| Hold | acid ratio above 0.3, pH below 7.0, temperature outside 33 to 40 °C, no new values, a stuck sensor, or less gas than usual | feed must not go up |
| Reduce | acid ratio above 0.5, acids above 4,000 mg/L, pH above 8.0, or very little gas | 15 % less feed |
| Stop | acid ratio above 0.6, pH below 6.8, or little gas while neither pH nor acids can be believed | no feed |

**If the connection to the digester is lost** for more than a day, the digester gets half of its feed until the next order.

## 7. The technologies

| Part | Technology | What it does here |
|---|---|---|
| Data work | Python 3.14, pandas 3.0, NumPy 2.4 | reads, cleans and prepares the data |
| Digestion equation | own Python code, SciPy 1.17 | fits gas yields and digestion speeds |
| Regression, random forest | scikit-learn 1.8 | trains ridge, the forest and the stacking |
| LSTM | PyTorch 2.11 | trains the neural networks for the comparison |
| Saved models | joblib 1.5 | stores trained models as files |
| Figures | Matplotlib 3.10 | draws the four result figures |
| Simulated digester | own Python code with published equations | reacts to feeding |
| IoT messages | MQTT, paho-mqtt 2.2 (Python), mqtt 5.17 (Node.js) | sends sensor values and feeding orders |
| Message broker | Node.js, aedes 2.1 | passes MQTT messages between the parts |
| Model service | FastAPI 0.136, Uvicorn 0.46 | makes forecasts and advice available over HTTP |
| Model service storage | SQLite | keeps daily values, forecasts and alarms |
| Backend | Node.js 24, Express 5.3 | connects model, database, dashboard and control |
| Main database | PostgreSQL 18, pg 8.23 | keeps readings, targets and decisions |
| Dashboard | HTML, CSS, JavaScript, own SVG charts, server-sent events | shows everything live, without a framework |
| Start script and service tests | httpx 0.28 | asks the services for their state |
| Tests | unittest (80 tests), Node.js test runner (25 tests) | all pass today |
| Development help | Claude Code, an AI assistant | wrote the code and ran the tests. I chose the direction and the data |

**Not used:** no real sensors, no ESP32 or Arduino, no PLC, no cloud, no Docker, no Git.

## 8. How it will be used on a farm (the plan, not today)

**What a farm needs:** a gas meter, sensors for temperature and pH, a regular acid test (best once a day), a weight for every feed, a small device
that sends the values, and a computer on the farm.

**A normal day:**

1. Sensors send their values every hour. A worker enters the acid test and the feed plan.
2. The dashboard shows if the digester is healthy and how much gas to expect.
3. The farmer sets a gas target, for example 9,000 m³ a day.
4. The system says how much to feed. The farmer accepts or rejects it.
5. If acids rise, the system asks for less feed or none, often while pH still looks normal.

**What must come before that:** a form for samples taken by hand, login and encryption, training with that farm's own data, and a
pilot plant for a year or more: first only watching, then advising, then controlling. The steps are in [industrial_plan.md](industrial_plan.md).

## 9. The demos

**The dates on the screen are moved.** The plant data is from 2014 to 2016. The demo adds the same number of days to every date, so the
run starts about five months ago and ends **today**. The models use no calendar date, so the results do not change. In demo B the simulated digester
then follows the clock of the computer. **Say this yourself.** Demo A shows "Recorded plant data" next to the date and demo B shows "Simulation".

### Demo A: the forecasts on real gas (about 5 minutes)

```powershell
python scripts/live_demo.py --keep-open --seconds-per-day 2
```

Open http://127.0.0.1:3000/simulated/ (or open http://127.0.0.1:3000 and click **Simulated digester** at the top).
First show the main page: it says that no real digester is connected, because it is kept for real sensors only. Then show the table with the gas and methane forecasts, then the gas chart.
At the end, show the forecast errors in the window where you started the demo.
**Say:** gas and feed are real history. pH and acids are simulated, temperature is assumed. Advice changes nothing here.

**Expect a few warnings.** The check for too little gas looks at the real gas. In this replay it warned five times ("Do not raise the feed"), and
twice it asked for less feed for a few days (around plant days 63 and 102). The plant never failed, so these are false alarms. **Say this yourself**, see weakness 16.

### Demo B: the control on a simulated digester (about 5 minutes)

Stop demo A with Ctrl+C first.

```powershell
python scripts/live_demo.py --control --keep-open --faults
```

1. At once: write **9000** as gas target, click **Set target**, then choose **Automatic control**. Without a target it refuses.
2. After about 2½ minutes (plant day 76) the bacteria get sick. This accident is made up.
3. **One plant day later** the first warning comes: much less gas than expected. The feed goes down, and about a week later it stops for two plant days.
4. At the end (after about 5 minutes) the digester is alive.

I ran both versions today:

| | Automatic control | Nobody accepts the advice |
|---|---|---|
| Gas a day while healthy | about 9,500 m³ | about 8,700 m³ |
| When the bacteria are sick | less feed from the second day, none on two days (plant days 84 and 85) | same feed as always |
| Last week of the run | about 6,600 m³ a day, 73 % of the target | 0 m³, the digester is dead |

### Demo C: break the sensors or the connection (about 5 minutes)

Stop the other demo first. Set the target and choose Automatic control as in demo B.

```powershell
python scripts/live_demo.py --control --keep-open --faults --stuck-sensors --lost-orders
```

1. After about 50 seconds (plant day 23) no order reaches the digester for a week. About one plant day later a yellow bar says that it gets only half of its feed.
   When orders arrive again, the bar goes away.
2. After about 2½ minutes the pH and acid sensors get stuck at healthy values, and two plant days later the bacteria get sick.
3. The app says which sensors are probably stuck. Then it sees too little gas and stops the feed. With the old rules, all 30 digesters died in the test of this case.
4. Some feed comes back twice for a few days and is stopped again. Then it stays off and the gas goes down to almost nothing, because nobody repairs the sensors in this demo. **Say this yourself.**

**Say:** everything here is simulated. **Never quote forecast accuracy from demo B.**

### Demo D: the process control panel (about 3 minutes)

Stop the other demo first.

```powershell
python scripts/live_demo.py --control --keep-open --heater-fault
```

Open the simulated digester and scroll to **Process control**. The heater of the simulated digester fails for the last
two plant days of the catch-up and stays off until the next day of the computer clock. The drawing marks the heater, and
the Heating tile says **Check**: the temperature fell more than 1 °C in a day. When it falls below 33 °C, which can
happen during the meeting, the tile changes to **Act now: Raise the heating**.

**Say:**
- The system changes only the feed. For heating, buffer, gas and sensors it tells a person what to do.
- These are rules with published limits, plus three assumptions that are marked as such. They are not a trained model.
- Each rule can be replaced by a trained model later, without changing the dashboard.
- At real plants that kept running, a tile asks for something on about 2 to 3 % of the days that have a lab value (script 11).
  Days without a lab value are not counted.
- In the replay of demo A, the gas tile warns on 14 % of the days. These are the days of the low-gas safety bar, the known false alarms (weakness 16).
- Mixing, foam, H2S, ammonia and loading rate are shown as **not watched**, because there is no sensor for them.

## 10. What is real and what is not

| Part | Real? |
|---|---|
| Gas and feed in the training data and in demo A | **real daily values**, but from 2014 to 2016, not live |
| Hourly gas values in demo A | made by spreading the real daily total over 24 hours |
| Forecast accuracy on Hainan | **real**, measured on later days |
| pH and acids in demo A | simulated |
| Temperature | assumed 36.5 °C with small changes |
| Methane at Hainan | estimated from the purified gas, not measured |
| Sensors | a program that sends MQTT messages |
| Gas, feed, pH and acids in demo B | simulated |
| The sick bacteria and the broken sensors | made up for the test |
| Software: broker, service, database, backend, dashboard | **real** and working, on one computer |

## 11. The weaknesses

**Data**

1. The training data has no licence and no paper behind it.
2. It is one plant. On the second plant (Hebei) **no model clearly beat the simple guess**, and the final model was worse: 11.4 % against 8.3 %, 7 days ahead.
3. There is no public farm dataset that I found with gas, feed, temperature, pH and acids together.

**Model**

4. The good accuracy needs the feed plan. In the test, the "plan" is what the plant really fed later. A real plan is never followed exactly.
5. The machine learning part adds little. The equation alone has 12.7 % at 7 days, the hybrid 13.3 %. The hybrid is clearly better than plain
   regression only at 28 days (15.4 against 20.6 %).
6. The model cannot see sick bacteria. In today's demo B where nobody accepted the advice, it still expected 7,700 m³ a day from a **dead** digester. The safety rules notice it, not the model.
7. It never learned temperature, pH or acids from data. Those effects come from published formulas with assumed values.
8. It does not train itself again. In my test, a model left alone for more than a year had 20.0 % error, as bad as guessing (20.3 %). With new training every 60 days it had 10.1 %.
9. A new plant needs about 10 months of its own data before the hybrid is as good as the equation alone.
10. The final model was chosen on the same test days that I report, so the numbers may be slightly too good.
11. The LSTM was hardly tuned: one size (24 units), one history length (21 days), and only about 800 days of data. A better LSTM may be possible.

**Control**

12. It was only tested on simulated digesters.
13. **The model does not control better than a simple rule.** In most situations the simple rule was closer to the gas target (6.0 against 8.6 % in the first one).
    What saves the digester are the safety rules: 0 of 30 simulated digesters died with them, 30 of 30 without.
14. It changes only the amount of feed, not the mix.

**System**

15. **Sensors that are wrong but still look alive are not solved.** If pH and acids are both wrong in this way, 17 of 30 simulated digesters died when the
    bacteria got sick at once, and all 30 when it happened slowly. Only a sample by hand helps, and the app has no form for it yet.
    Stuck sensors and a lost connection are solved in the simulation: 0 of 30 died, with the old rules all 30. Without connection it was close: the lowest pH was 6.3, and below 6 counts as dead.
16. The new checks give false alarms. At Hainan, which never failed, the gas check would warn about 10 times a year and cut the feed about 3 times a year.
    All limits of these checks were chosen on simulated digesters.
17. There is no login and no encryption. It runs on one computer only.
18. All plants get the same safety limits. Real plants need their own.
19. There is no emergency hardware. Gas pressure and emergency stop need certified devices that do not depend on this software.

## 12. Questions your advisor may ask

| Question | Honest answer |
|---|---|
| Did you use LSTM or regression, as I asked? | Both were trained. Ridge regression is in the final model. The LSTM was compared and is not in the app |
| Did you tune the LSTM? | Only a little. With so few days, a simple model is hard to beat. I do not claim that LSTM is worse in general |
| Is 16.8 % error good? | It beats the simple guess (21.5 %). It is useful for planning, not exact. A [German plant](https://pmc.ncbi.nlm.nih.gov/articles/PMC9024721/) was fed automatically with a regression model of 16.1 % error, but the plants are different, so this is only a rough comparison |
| Why are 7 days more accurate than 1 day? | 7 days is an average of a week, so daily noise disappears |
| Where is the IoT? | The messages, the broker and the two-way communication are real MQTT. The sensors are simulated |
| Why do you need the model if a simple rule controls better? | For the forecast of the next weeks and for "what if I feed more?". A simple rule cannot answer these |
| Can a farm use it tomorrow? | No. It can be shown and tested today. A farm needs the steps of section 8 |
| Why no pH in your training data? | The plant data has none, and I found no public farm dataset with all values |
| What is your own contribution? | Say this in your own words. True examples: you found the Hainan, Hebei and Muscatine data, you decided to accept only agricultural data for training, you suggested joining a digestion model with machine learning, and you decided what to build. Say also that an AI assistant wrote the code |

## 13. Words to use and to avoid

| Do not say | Say |
|---|---|
| "The system is ready for the farm" | "It is a complete working prototype" |
| "The sensors measure pH" | "The pH is simulated" |
| "The accuracy is 90 %" | "The average error is 13 % for the week ahead, when the feed plan is known" |
| "My AI controls the digester better" | "The safety rules protect it. The model forecasts" |
| "I tested it on a digester" | "I tested the control on a simulated digester" |
| "I use an open-source dataset" | "I use a public dataset without a licence, and I want to ask if that is fine" |
