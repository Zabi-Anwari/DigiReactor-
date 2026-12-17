# DigiReactor: biogas forecasting and feeding control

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

Then one command start the app: 
```powershell
python scripts/live_demo.py --keep-open --seconds-per-day 2
```

Open http://127.0.0.1:3000/simulated/ as soon as it says so: the demo runs as the **simulated digester**.
The main page http://127.0.0.1:3000 is kept for a real digester and says that none is connected yet.
The two buttons at the top switch between the pages. Ctrl+C stops everything. Add `--faults` to
see sensor problems and alarms, or `--no-plan` to hide the feed plan. Every address of the model
service can be tried at http://127.0.0.1:8000/docs.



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
