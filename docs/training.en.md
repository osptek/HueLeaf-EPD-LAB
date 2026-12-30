# Train a per-scan colour model

[中文](training.md) · [Implementation](../Engine/trainer.py) · [CLI](../tools/train.py) · [Tests](../tests/test_trainer.py)

`temporal-v1` predicts one region's ΔL*, Δa* and Δb* relative to its initial white reference. Its inputs are action slots, driven area and sampling position. Training runs locally on a CPU. No display, camera or USB connection is required. Model import and export never start a display operation.

## Try the desktop workflow

The labels below match the Chinese Windows UI under **模型** (Models).

1. Open **训练模型** (Train model). Click **生成示例** (Generate example) to load the synthetic data directly. Alternatively use **导入 CSV** (Import CSV) or **从运行记录** (From a run) to load your own data. Use **保存 CSV** to save the current input. Enter a model name such as `Demo`.
2. Click **开始训练** (Start training). The app saves and activates the fitted model. Check the held-out trajectory count, valid sample count, mean error and P95. Save files with **导出模型** (Export model) and **导出报告** (Export report).
3. Choose **复测 CSV** (Evaluate CSV) to evaluate the original file or independent data. To test another installed temporal model, activate it in **模型管理** (Model management), then click **使用当前模型** (Use active model) on the training page. You can also move the exported `.hlmodel` to another workspace using **模型管理 → 导入模型**.
4. Open **显色预测** (Colour prediction), enter `33330124567333` and click **预测** (Predict). The defaults are an area fraction of 1 and sample centre `118,118`. Change the first four slots while keeping the suffix unchanged to compare the predictions after different histories.

The example generator uses a fixed random seed to create actions and fictional observations on demand with `source=synthetic`. Use these actions and the sequences in this guide for offline checks only. Do not send them to a physical display. **The resulting scores check the software only. They give no estimate of accuracy on a physical panel.**

![Training view before loading data](images/training.png)

## Train and evaluate from a terminal

Run these commands at the source root using Python 3.12 and the NumPy version in [requirements.txt](../requirements.txt). The CLI refuses to overwrite files. Choose new output paths for subsequent runs.

```powershell
python examples/make_training_data.py --output demo.csv
python tools/train.py fit demo.csv --name Demo --output Demo.hlmodel --report metrics.json
python tools/train.py evaluate demo.csv --model Demo.hlmodel
python tools/train.py predict --model Demo.hlmodel --slots 33330124567333 --area 1 --point 118 118
```

The defaults are `--seed 2026 --ridge 0.01`. The example contains 96 episodes, 48 distinct trajectories and 6,912 scans, including 6,612 labelled samples. The fit uses 38 groups. The remaining 10 contain 1,379 valid test samples. Running `evaluate` again should reproduce the mean and P95 from the training report. Minor numerical differences between math libraries are possible.

- To reproduce the holdout, pass the original, byte-for-byte identical CSV to `evaluate`. Even changing line endings changes the file digest.
- A different CSV triggers external evaluation. If any full slot string matches a training trajectory, the operation fails. Inspect the `evaluation` field for `holdout` or `external`.
- The desktop app imports the same `.hlmodel` files the CLI writes. Use 1–72 printable characters for a model name. Leading and trailing whitespace and `\ / : * ? " < > |` are invalid. The evaluation command requires a `temporal-v1` model with training trajectory digests.

## Prepare a UTF-8 CSV

The rows below illustrate the format. Episode a has no image for scan 2. Its action still influences the prediction for scan 3.

```csv
episode,scan,slot,dL,da,db,valid,area,x,y,source
a,1,3,0,0,0,1,0.015625,118,118,synthetic
a,2,0,,,,0,0.015625,118,118,synthetic
a,3,3,-4.1,0.3,-1.5,1,0.015625,118,118,synthetic
b,1,3,0,0,0,1,0.015625,118,118,synthetic
b,2,2,0.2,-0.1,0.4,1,0.015625,118,118,synthetic
b,3,3,0.1,-0.1,0.3,1,0.015625,118,118,synthetic
```

| Column | Meaning |
|---|---|
| `episode` | One region in one continuous run, starting from a known reference. The alternative header `sequence` is accepted. Choose one of the two. Give retakes different IDs. |
| `scan` | Consecutive positive integers starting at 1 within each episode. Keep every drive and dwell step, even when an image is missing. |
| `slot` | One applied action slot from 0 to 7. Slot 3 occupies a full HOLD scan. Still-image colour indices use different semantics. |
| `dL,da,db` | Subtract the region's initial white Lab from the aligned observation, component by component. Each signed value must be between −512 and 512. |
| `valid` | Optional, default 1. Use 0 for missing, misaligned or poorly exposed images. Leave the three label cells empty. Zeros with a valid flag of 1 are treated as observations. |
| `area` | Optional, default 1. Constant driven fraction in (0, 1]. A 30 × 30 region on a 240 × 240 display has area fraction 0.015625. |
| `x,y` | Optional sample centre, default 118,118. Integer coordinates from 0 to 239. Keep area and position fixed within each episode. |
| `source` | Optional author-supplied provenance, one of `camera`, `synthetic`, `user` or `unspecified`. Defaults to `unspecified`. Multiple sources produce `mixed` in the report. |

Use only the columns listed above. Limits per CSV are 16 MiB, 200,000 rows, 16,384 episodes, 4,096 distinct trajectories and 65,536 scans per episode. Desktop and CLI prediction each accept up to 4,096 slots per request.

**从运行记录** (From a run) lists completed group runs with recorded images. Select up to 64, then choose **提取记录** (Extract records) and review the trajectory count and any warnings. A single trajectory can be saved as CSV, but training needs at least two distinct trajectories.

**Check action and observation conventions before fitting.** Use one slot mapping, clock, display specification and optical readout convention per model. Multi-track programs can change banks between frames. Map actual, compiled level pairs to one consistent slot table before exporting the data. Use a different model for incompatible encodings. Keep history across packet boundaries. Start a new episode after preparing a new white reference. Align camera samples to the board clock and region geometry. Retain references and mark invalid frames. Project JSON, a run summary or just the formation and exit observations do not provide the required per-scan CSV.

## Interpret the fit

- Every episode starts with zero history. Eight action slots feed four exponential traces with time scales of 2, 8, 32 and 128 scans. Interactions between the current slot and prior state, driven area and position give 137 features in total. Ridge regression maps these to three colour coordinates. No future input is used. The time scales are algorithm parameters and have no calibrated physical velocity interpretation.
- The split groups **identical full slot strings** together across retakes, row order, area and position. A fixed seed orders the groups. About 20% are held out, with at least one group on each side. Fully unlabelled episodes are counted as skipped. Each distinct training trajectory receives the same total weight.
- `meanDE` averages the Euclidean distance between predicted and observed relative Lab at each valid test point. For synthetic data it compares against the supplied synthetic label. `medianDE`, `p95DE` and `maxDE` are the median, 95th percentile and maximum. `perTrajectoryMeanDE` averages the group means with equal weights. Lower error means closer predictions. To assess actual display quality, evaluate the physical result separately against the intended target colour.
- Grouping exact duplicates cannot rule out shared prefixes, neighbouring regions in one video, or lighting correlations. After tuning parameters or reviewing holdout scores repeatedly, use new input trajectories in independently captured sessions for final evaluation. The report does not establish transfer to a different panel, temperature or camera setup.
- A model includes fitted coefficients, seed, regularization strength, a CSV digest and digests of training slot strings. It contains no raw pictures, full CSV or executable plug-ins. Anyone with a candidate slot string can test for a matching training digest. Consider that before sharing. A package checksum detects changes but does not identify the author.
