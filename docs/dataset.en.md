# Export training data from camera runs

[简体中文](dataset.md) · [Training and evaluation](training.en.md) · [Hardware and receipts](hardware.md)

Use local Community runs you are authorized to process. The exporter reads the archive without opening a port, camera or service. To test the training workflow without a device, use the [synthetic example](../examples/make_training_data.py).

## Choose runs

- Select completed hardware runs with grouped waveforms, synchronized camera capture and a verified receipt. Keep the project snapshot, packets, timing, serial log, capture report, frame index and original images. The regular run ZIP excludes frames.
- Supported inputs use PLL 07, two units per scan and rectangular DW1 groups. Single-group, parallel, serial and forward/reverse runs are supported. Each batch starts from a fresh white preparation. Still images, movies and multitrack runs are excluded.
- Calibrate the four corners for the actual 1920 × 1080 camera view. Keep position and lighting stable. A change of phone, frame rate or zoom can change the crop. Save the new settings, inspect a fresh frame and recalibrate the corners and white reference. A configured same-position white image must remain in the original results directory under `assets`.
- Without a configured reference, start every group with at least three consecutive HOLD scans. The last common HOLD is excluded from baseline estimation. At least two earlier frames must be usable. Allow a longer lead-in if possible. The operator must confirm that the panel actually started white.

## Export

In the desktop app, open **训练模型 → 从运行记录** (Train model → From runs), select captures, then choose **提取记录** (Extract). Check the distinct trajectory and valid sample counts. Use **保存 CSV** to keep the exact training file. If fewer than two distinct paths are available, add runs before training. Existing labeled files can be loaded through **导入 CSV**.

Run these commands from the Community directory. Substitute your folders and run IDs. In a portable Windows build, use `.\Engine\python\python.exe` in place of `python`. Omit `--results` if no white asset was configured. Repeat `--run` for up to 64 distinct runs.

```powershell
python tools/dataset.py --archive "D:\Lab\Archive" --results "D:\Lab\Results" --run "first-run-id" --run "second-run-id" --output observations.csv --report export.json
python tools/train.py fit observations.csv --name MyPanel --output MyPanel.hlmodel --report metrics.json
```

Use the locations in Settings. The archive is the directory containing `runs`. The CLI checks Community workspace markers and creates new files only. Write outside the archive and asset folders.

For MCP use `epd_training_dataset` with `{"runIds":["first-run-id","second-run-id"]}`. The response contains standard Base64 CSV bytes in `data` and quality counts, baseline sources and a checksum in `summary`. Training requires a separate request. The CSV contains actual drive sequences and measurements, so treat it as experiment data.

## Interpret the CSV

The header is `episode,scan,slot,dL,da,db,valid,area,x,y,source`. Each run, batch and region gets a distinct episode identified by a run-ID digest, batch number and region code. Scan numbers start at one. All cycles, dwell and padding HOLDs stay in the history. Area is the region's pixel count divided by 57,600. Coordinates are its integer center.

The exporter expands the ordered electrical pair from the delivered packet for each scan. It maps each pair to the public action table. Hardware bank and slot assignments can change. Unsupported pairs reject the export.

| Slot | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| Pair | K·K | S·SK | W·W | 0·0 | SK·SK | SW·SW | WK·WK | S·S |

**Timing.** The median difference between camera PTS and host receipt times gives the clock offset. The target is the host time of the powered message plus the board's scan end and the stored camera latency. Select the nearest frame, favoring the earlier one on ties. Maximum alignment error and arrival jitter are the minimum of ¾ of the measured median frame interval, ¾ of the nominal interval and 75 ms. One frame can label at most one scan. Keep the closest match. This estimates exposure alignment and cannot determine pigment response time.

**Color.** Apply the stored perspective transform, inset each region and use median RGB as in the optical measurement tool. For the HOLD baseline, use the per-channel median at each location over up to five early usable frames. Each white region must be within 12 ΔE76 of the witness and each baseline frame within 5 ΔE76 of the baseline. Normalize each frame against the undriven witness in linear light. Labels are the differences between the observed camera-relative Lab and the initial white Lab for that region. These quality filters do not establish absolute color accuracy.

**Invalid observations.** Missing or unreadable frames, timing errors, reused frames, witness gains differing from 1 by more than 12%, clipping, uneven patches and tiny samples keep their action with `valid=0` and empty color fields. No interpolation is applied. Incomplete receipts, writer errors, queue drops, missing calibration, an unreliable baseline or a whole batch without usable labels reject the export.

**Before training.** Check `validSamples`, `invalidReasons` and `trajectories`. The `trainable` flag only confirms that at least two distinct full slot sequences have valid observations. Use comparable setups and keep independently captured runs for validation. If preparing a CSV manually, declare its actual source as `user`, `synthetic` or `camera`. Archive checks cannot authenticate footage or rule out camera movement and reflections.
