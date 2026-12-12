"""Paired training-block CV for Bryan's frozen Boston road cohort."""
import argparse
from itertools import permutations, product
import hashlib
import json
from uuid import UUID

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.metrics import average_precision_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import SplineTransformer, StandardScaler
from threadpoolctl import threadpool_limits

import model_review as review
from prepare_inputs import EXPECTED_SHA256

CONFIG = next(c for c in review.candidate_configs() if c["name"] == "separate_lr_raw_C1")
VARIANTS = {"baseline": [], "speed": ["posted_mph"], "lanes": ["travel_lanes"],
            "both": ["posted_mph", "travel_lanes"]}


def guid(value):
    return str(UUID(str(value)))


def enrich(train, roads):
    source = roads[["segment_id", "GlobalID", "Speed_Lim", "Num_Lanes"]].copy()
    source["key"] = source.GlobalID.map(guid)
    if not source.key.equals(source.segment_id.map(guid)):
        raise ValueError("Inventory segment_id differs from GlobalID")
    result = train.assign(key=train.segment_id.map(guid)).merge(
        source.drop(columns=["segment_id", "GlobalID"]), on="key", how="left",
        validate="one_to_one", indicator=True)
    if not result._merge.eq("both").all():
        raise ValueError("Missing inventory record for a training segment")
    for raw, clean in [("Speed_Lim", "posted_mph"), ("Num_Lanes", "travel_lanes")]:
        values = pd.to_numeric(result[raw], errors="raise")
        valid = values.gt(0) & values.mod(1).eq(0)
        if raw == "Speed_Lim":
            valid &= values.ne(99)
        result[clean] = values.where(valid)
    return result


def model_for(name):
    model = review.build_model(CONFIG)
    transforms = model.steps[0][1].transformers
    for i, (key, transform, columns) in enumerate(transforms):
        if key in ("numeric", "missing"):
            columns = columns + VARIANTS.get(name, [])
            if name == "splines" and key == "numeric":
                columns = [c for c in columns if c not in ("log_length_m", "log_aadt_raw")]
            transforms[i] = key, transform, columns
    if name == "splines":
        basis = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True),
                              SplineTransformer(n_knots=4, degree=3, include_bias=False),
                              StandardScaler())
        transforms.append(("splines", basis, ["log_length_m", "log_aadt_raw"]))
    return model


def experiment(cohort, roads, *, smoke=False, splines=False):
    train = cohort.loc[cohort.split.eq("train")].reset_index(drop=True)
    train = enrich(train, roads)
    folds = list(GroupKFold(4).split(train, groups=train.block))
    assignment = train[["segment_id", "block"]].copy()
    assignment["validation_fold"] = -1
    for fold, (fit, valid) in enumerate(folds, 1):
        assert set(train.block.iloc[fit]).isdisjoint(train.block.iloc[valid])
        assert all(train.had_crash.iloc[idx].nunique() == 2 for idx in (fit, valid))
        assignment.loc[valid, "validation_fold"] = fold
    if not smoke:
        frozen = json.loads((review.ROOT / "reports/selection_freeze.json").read_text())
        expected = frozen["fold_assignments_sha256"]

        def digest():
            return hashlib.sha256(assignment.to_csv(index=False, lineterminator="\n").encode()).hexdigest()

        if digest() != expected:
            # GroupKFold's sort can break equal-size ties differently across platforms.
            # Accept only the exact archived row-by-row assignment, before scoring.
            groups = assignment.groupby("block").validation_fold
            mapping = groups.first()
            sizes = groups.size()
            ties = [g.index for _, g in sizes.groupby(sizes) if len(g) > 1]
            alternatives = [set(permutations(mapping.loc[t])) for t in ties]
            for alternative in product(*alternatives):
                for tied, values in zip(ties, alternative):
                    mapping.loc[tied] = values
                assignment["validation_fold"] = assignment.block.map(mapping)
                if digest() == expected:
                    break
            else:
                raise ValueError("Training fold identities differ from PR #7")
            fold_ids = assignment.validation_fold.to_numpy()
            folds = [(np.flatnonzero(fold_ids != i), np.flatnonzero(fold_ids == i))
                     for i in range(1, 5)]
    scores = {}
    for name in [*VARIANTS, *(["splines"] if splines else [])]:
        ap = []
        for fit, valid in folds:
            estimator = model_for(name).fit(train.iloc[fit], train.had_crash.iloc[fit])
            prob = estimator.predict_proba(train.iloc[valid])[:, 1]
            ap.append(average_precision_score(train.had_crash.iloc[valid], prob))
        scores[name] = np.array(ap)
        if name == "baseline" and not smoke:
            archive = pd.read_csv(review.TABLES / "cv_fold_results.csv")
            reference = archive.loc[archive.candidate.eq(CONFIG["name"])].sort_values("fold")
            np.testing.assert_allclose(ap, reference.average_precision, rtol=0, atol=1e-6)
    rows = []
    for name, ap in scores.items():
        delta = ap - scores["baseline"]
        rows.append(dict(model=name, **{f"AP_{i}": x for i, x in enumerate(ap, 1)},
                         mean_AP=ap.mean(), **{f"delta_{i}": x for i, x in enumerate(delta, 1)},
                         mean_delta=delta.mean(), positive_folds=int(sum(delta > 0))))
    table = pd.DataFrame(rows)
    eligible = table.loc[table.model.isin(VARIANTS) & table.mean_delta.ge(.005)
                         & table.positive_folds.ge(3)]
    winner = "baseline" if eligible.empty else eligible.loc[eligible.mean_AP.idxmax(), "model"]
    return table, winner


def fixture():
    n = 96
    rng = np.random.default_rng(506)
    i = np.arange(n)
    ids = [str(UUID(int=int(k+1))) for k in i]
    train = pd.DataFrame(dict(segment_id=ids, block=i//8, split=np.where(i<80,"train","test"),
                              had_crash=i%3==0, road_type=np.where(i%2,"Local","arterial"),
                              sidewalks=np.where(i%2,"both","none"), aadt_available_screened=i%2))
    for c in ["log_length_m","log_aadt_raw","connections","surface_wd_clean","connections_x_arterial"]:
        train[c] = rng.random(n)
    roads = pd.DataFrame(dict(segment_id=ids, GlobalID=ids, Speed_Lim=np.resize([25,99,0,None],n),
                              Num_Lanes=np.resize([1,2,None,0],n)))
    return train, roads.sample(frac=1, random_state=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--splines", action="store_true")
    args = parser.parse_args()
    if args.smoke_test:
        cohort, roads = fixture()
        checked = enrich(cohort, roads)
        assert len(checked) == len(cohort) and checked.posted_mph.notna().sum() == 24
        assert checked.travel_lanes.notna().sum() == 48
        for broken in (pd.concat([roads, roads.iloc[:1]]), roads.iloc[1:]):
            try:
                enrich(cohort, broken)
            except ValueError:
                continue
            raise AssertionError("Expected invalid inventory join to fail")
    else:
        if not (review.RAW / "manifest.json").exists():
            parser.error("Run python scripts/prepare_inputs.py /path/to/bryan_model_files.zip first")
        data = review.load_data()
        if data["manifest"]["archive_sha256"] != EXPECTED_SHA256:
            raise ValueError("Unexpected Bryan archive")
        cohort, roads = data["cohort"], data["roads_initial_clean_attributes"]
    with threadpool_limits(limits=2):
        table, winner = experiment(cohort, roads, smoke=args.smoke_test, splines=args.splines)
    if args.smoke_test:
        assert table.AP_4.between(0,1).all() and len(table) == 4 + int(args.splines)
        print("Fixture passed. No project metrics generated.")
    else:
        table.to_csv(review.TABLES / "road_ablation.csv", index=False)
        print(table.to_string(index=False), "\nSelected:", winner)


if __name__ == "__main__":
    main()
