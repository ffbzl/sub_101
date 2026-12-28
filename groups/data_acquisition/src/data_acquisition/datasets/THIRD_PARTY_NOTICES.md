# 第三方数据声明 / Third-party dataset notices

本目录中的 `coarse/*.csv.gz` 是对下列公开数据集的**子集、格式统一或派生汇总**，不是本组原创数据。原始数据作者/提供方不为本项目背书。完整来源、版本、归档 SHA-256、选取与修改记录见 [`../../../docs/DATASET_SOURCES.md`](../../../docs/DATASET_SOURCES.md)。

## 1. Batch Distillation Data（Zenodo v1.1.4）

- **Title**: Batch Distillation Data for Developing Machine Learning Anomaly Detection Methods
- **Authors**: Justus Arweiler, Indra Jungjohann, Jennifer Werner, Aparna Muraleedharan, Jochen Schmid, Heike Leitte, Jakob Burger, Kerstin Münnemann, Michael Bortz, Fabian Jirasek, Hans Hasse
- **Version record**: https://zenodo.org/records/25055495 ; DOI 10.5281/zenodo.25055495 ; concept DOI 10.5281/zenodo.17395543
- **License**: Creative Commons Attribution 4.0 International (CC-BY-4.0), https://creativecommons.org/licenses/by/4.0/
- **Modifications**: selected three Operation-phase experiments (ternary butan-1-ol/propan-2-ol/water, operating point 014); added `source_run`/`seq`; renamed time to `timestamp`; mapped anomaly labels `0→0`, `2/3→1`, `1→blank`; wrote a gzip CSV with 18 numeric sensor columns. No original archive is redistributed. The derived snapshot is `coarse/lab_batch_distillation.csv.gz`.
- **Files incorporated**: `op014_train_normal_001`, `op014_train_normal_002`, `op014_test_anormal_001` from `01_Batch_Distillation_Plant_M-202210_Timeseries_Sensors.zip` and `00_Batch_Distillation_Plant_M-202210_Timeseries_Label_Anomaly_Metadata.zip`.

## 2. Skoltech Anomaly Benchmark (SKAB)

- **Title**: Skoltech Anomaly Benchmark (SKAB), data version v0.9
- **Authors**: Iurii D. Katser and Vyacheslav O. Kozitsin
- **Citation**: Iurii D. Katser and Vyacheslav O. Kozitsin, “Skoltech Anomaly Benchmark (SKAB).” Kaggle, 2020, DOI 10.34740/KAGGLE/DSV/1693952
- **Pinned source snapshot**: https://github.com/waico/SKAB/commit/b2c0d46c2971dcbfe71e26087b6d231998bb91c2 (repository README includes the GPL-3.0 badge; archived `LICENSE` is retained as `licenses/SKAB-GPL-3.0.txt`)
- **License**: GNU General Public License v3.0 (GPL-3.0), https://www.gnu.org/licenses/gpl-3.0.html
- **Modifications**: selected `data/anomaly-free/anomaly-free.csv` and `data/valve1/0.csv`; translated semicolon CSV into the common comma CSV frame; renamed `datetime` to `timestamp`; added `source_run`/`seq`; mapped the source `anomaly` column to the binary `label` (the anomaly-free file has no anomaly column and is labelled 0 as normal baseline); removed unused `changepoint`; gzip-compressed and merged. No original archive is redistributed. The derived snapshot `coarse/lab_circulation_loop_skab.csv.gz` is a modified/derived copy of SKAB data and carries the same GPL-3.0 obligations for redistribution.

## 3. Condition monitoring of hydraulic systems (UCI id=447)

- **Title**: Condition monitoring of hydraulic systems
- **Authors**: Nikolai Helwig, Eliseo Pignanelli, Andreas Schütze
- **Citation**: Helwig, N., Pignanelli, E., & Schütze, A. (2015). Condition monitoring of hydraulic systems [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5CW21
- **Source page**: https://archive.ics.uci.edu/dataset/447/condition+monitoring+of+hydraulic+systems
- **License**: Creative Commons Attribution 4.0 International (CC-BY-4.0), https://creativecommons.org/licenses/by/4.0/
- **Modifications**: used the 17 raw sensor matrix files (`PS1..PS6`, `EPS1`, `FS1`, `FS2`, `TS1..TS4`, `VS1`, `CE`, `CP`, `SE`) for all 2205 load cycles; reduced each 60-second cycle to its per-sensor arithmetic mean and population standard deviation (34 numeric columns); added `source_run`/`seq`; blank `timestamp` and `label` because the source cycles have neither. Source `profile.txt` component condition fields were not used to create binary labels. Derived snapshot: `coarse/general_hydraulic_test_rig.csv.gz`. No original archive is redistributed.

## 4. Ultra-Low Temperature Freezer extracts (two physical devices: 806016, 806269)

- **Derived-result title**: Code and results for “Forecast Error and Operating Signals for Fault Detection in Ultra-Low-Temperature Freezers”, v2.3
- **Result authors**: Victor Chimaobi Chukwu, Boniface U. Okonkwo, Rosemary Chinomso Chilaka (2026)
- **Pinned repository snapshot**: https://github.com/online-engineer/ult-freezer-fault-detection/tree/6dbfd3c3004a1669774fa7ddcc459a9342ed1795 (commit `6dbfd3c3004a1669774fa7ddcc459a9342ed1795`; result files `results/day1/dev_806016.parquet` and `results/day1/dev_806269.parquet`)
- **Result-file license**: Creative Commons Attribution 4.0 International (CC-BY-4.0), https://creativecommons.org/licenses/by/4.0/ — per the repository README, the result files derived from the CC0 upstream dataset are shared under CC-BY-4.0; the code is MIT-licensed (not used here).
- **Upstream dataset**: Huang, T.; Nøstvik, S.; Bacher, P.; Jensen, J.K.; Markussen, W.B.; Møller, J.K. “Labelled dataset for Ultra-Low Temperature Freezer to aid dynamic modelling & fault detection and diagnostics.” *Scientific Data* 10, 888 (2023), https://doi.org/10.1038/s41597-023-02808-6 . Files: https://doi.org/10.6084/m9.figshare.24033324.v1 (CC0 1.0, https://creativecommons.org/publicdomain/zero/1.0/). The 9.8 GB upstream archive is not redistributed or downloaded whole here.
- **Modifications**: built two separate profiles from the two physical devices (`806016`, `806269`); selected fixed time slices and reduced approximately one-minute rows to 5-minute blocks using each block's last row for 16 channel values; aggregated all original minutes per block into a derived label (`1` if any `rtd > -60 °C`, `0` if all `fit_ok=True`, otherwise blank); excluded the source helper column `fit_ok` from model channels; split runs on block gaps >30 minutes; added `source_run`/`seq`; gzip-compressed. Derived snapshots: `coarse/lab_ult_freezer_806016.csv.gz` and `coarse/lab_ult_freezer_806269.csv.gz`. Our `label` is a derived observable temperature-excursion / clean-regime marker, not a service-report fault label. See `../../../docs/DATASET_SOURCES.md` for slice dates, counts, and SHA-256.

## 5. License texts and links

- SKAB GPL-3.0 full text is included at `licenses/SKAB-GPL-3.0.txt`.
- The three CC-BY-4.0 sources (Batch Distillation, UCI hydraulic data, and the two ULT-freezer result extracts) are attributed above with title, authors, source URI, license URI, version/DOI and a modification statement, as required for sharing adapted material. The CC-BY-4.0 legal code is available at https://creativecommons.org/licenses/by/4.0/legalcode .
- Nothing in this directory grants rights to trademarks, logos or rights beyond those in the respective source licenses. If the coarse snapshots are redistributed, keep this notice and the license file together with them.
