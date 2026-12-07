# Speed limit and travel lanes on Bryan's frozen cohort

The earlier road-only comparison improved mean training-block AP from 0.343112 to 0.384655 (+0.041543). This follow-up retains separate_lr_raw_C1. Posted speed added 0.000913 mean AP, below the prespecified 0.005 threshold, and lost 0.012746 on fold 4. Lane count and the combined features had negative mean differences. See [fold AP and paired differences](reports/tables/road_ablation.csv).

Run from analysis/statistical_model_review with Python 3.12.

```sh
python -m pip install -r requirements.txt
python scripts/road_ablation.py --smoke-test --splines
python scripts/prepare_inputs.py /path/to/bryan_model_files.zip
python scripts/road_ablation.py --splines
```

The original input archive must have SHA-256 de21dc73d63bbe0f8e08c270281407a3cb94a8828f3c59af8c010466abc549d3. An existing prepared data/raw/bryan directory including its original manifest also works. The real command produces reports/tables/road_ablation.csv. Remove --splines to run only the four primary models. The fixture generates no project metrics.

## Source and cleaning

The [MassDOT 2022 inventory metadata](https://gis.massdot.state.ma.us/arcgis/rest/services/Roads/RoadInventoryYearEndFiles/FeatureServer/8/metadata) defines Speed_Lim as the posted limit and Num_Lanes as travel lanes in both directions on undivided roads and on the given segment only on divided roads. Both domains are positive integers. Use the original inventory attributes preserved in Bryan's roads_initial_clean_attributes.csv. Keep NULL and out-of-domain zero as missing. The metadata does not designate 99 as a speed sentinel. Screen it as a suspected special value following the project's reports/tables/feature_definitions.csv. The regular speed field Speed and opposing lane field Opp_Lanes are separate attributes.

Notebook 01 assigns segment_id from GlobalID. The runner checks that identity with canonical UUIDs, enforces a one-to-one inventory join and requires a match for every training segment. Missing field values retain their segment. All learned preprocessing stays inside the fitted pipeline.

## Decision and interpretation

Baseline runs first. Fold-assignment CSV hash must equal the PR freeze, and each baseline AP must reproduce within absolute tolerance 0.000001. Every variant uses those same four training-block folds. Scores are average precision, averaged without weighting across folds. Delta is the candidate AP minus baseline AP in that fold. Prespecified adoption rule for this extension: at least +0.005 mean AP (the practical threshold used in PR #7) and positive differences on at least three folds. Among eligible variants use the largest mean AP, breaking exact ties in speed, lanes, both order. Otherwise retain baseline. Four paired differences describe geographic stability, without supporting a precise uncertainty interval. Splines form one exploratory sensitivity analysis on baseline only, excluded from selection.

Archived baseline AP by fold: 0.373871, 0.440234, 0.363689, 0.360829. Mean: 0.384655. These are the PR reference scores. All four baseline scores were reproduced using the verified archive and the pinned PR dependencies. Among the three primary additions, speed had the largest mean gain (+0.000913), with a loss of 0.012746 on fold 4. Lanes and both features together had negative mean differences. Retain baseline. The spline sensitivity decreased AP on every fold. Full measured fold scores and paired differences are in reports/tables/road_ablation.csv.

## Matching Chun’s segments

Provide a frozen manifest with one row per eligible inventory segment, segment_id (GlobalID from the same snapshot), original 2 km block, split, and validation_fold for training segments if applicable. For image-level rows, aggregate image predictions to one per segment with a fixed rule and verify that all images from one segment share the same split. Specify the target definition and label window. Cross-check all manifest rows against Bryan's cohort, block and labels; fail on duplicate IDs, unmatched rows, conflicting splits or overlapping spatial blocks. Report unmatched IDs and resolve any differences before scoring. Freeze the primary road configuration from the full training CV. Instantiate model_for(winner), fit on the identical vision training IDs, then score the identical held-out IDs in manifest order using predict_proba(X)[:, 1]. For fold comparisons fit separately using the supplied fold assignments. Record support, positives and paired predictions. No vision manifest or vision result accompanies this bundle.
