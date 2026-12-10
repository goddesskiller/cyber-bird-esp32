#!/usr/bin/env python3
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np

import detail_lyrebird

FAILURES = []


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run(name, check):
    try:
        check()
        print(f"PASS: {name}")
    except Exception as error:
        FAILURES.append(f"{name}: {error}")


def expect_error(action, fragment):
    try:
        action()
    except Exception as error:
        require(fragment in str(error), f"expected {fragment!r} in {error!r}")
        return
    raise AssertionError("expected an exception")


class Observation:
    def __init__(self, ident="a", dur=0.1, snr=20.0, cosine=1.0,
                 f0=1000.0, measured_f0=None, samples=None, start=0.0):
        self.id = ident
        self.dur = dur
        self.snr = snr
        self.start = start
        self.gap_before = 0.05
        self.contour = [[0.0, f0], [1.0, f0]]
        self.descriptor = np.array([1.0, 0.0], dtype=np.float64)
        self.render_descriptor = np.array([cosine, np.sqrt(max(0.0, 1.0 - cosine * cosine))])
        self.measured_f0 = f0 if measured_f0 is None else measured_f0
        self.samples = np.full(480, 0.2, dtype=np.float32) if samples is None else samples

    def to_dict(self):
        return {"id": self.id, "dur": self.dur, "contour": self.contour}


class FakePipeline:
    def __init__(self, observations):
        self.observations = observations
        self.learn = SimpleNamespace(
            extract_syllables=self.extract,
            build_learned_inventory=self.build,
        )
        self.syrinx = SimpleNamespace(
            render_syllable=self.render,
            measure_f0_robust=self.measure_f0,
            f0_reference=lambda contour: float(contour[0][1]),
        )
        self.features = SimpleNamespace(descriptor=self.descriptor)
        self.calibration = object()
        self.current = None

    def extract(self, mono, sample_rate, species_id, recording_id):
        return self.observations

    def build(self, observations, inventory, calibration, **kwargs):
        learned = []
        for observation in observations:
            entry = observation.to_dict()
            entry["learned"] = {
                "resynthesisCosine": float(observation.render_descriptor[0]),
                "f0ErrorPercent": 100.0 * (observation.measured_f0 - observation.contour[0][1]) / observation.contour[0][1],
            }
            learned.append(entry)
        return {"species": [{"syllables": learned}]}

    def render(self, params, sample_rate, calibration):
        self.current = params
        return params["samples"]

    def descriptor(self, samples, sample_rate):
        return self.current["descriptor"]

    def measure_f0(self, samples, requested):
        return self.current["measuredF0"]


def pipeline_for(observations):
    pipeline = FakePipeline(observations)
    for observation in observations:
        observation.params = {
            "samples": observation.samples,
            "descriptor": observation.render_descriptor,
            "measuredF0": observation.measured_f0,
        }
    original_to_dict = Observation.to_dict

    def with_render_fields(self):
        result = original_to_dict(self)
        result.update(self.params)
        return result

    for observation in observations:
        observation.to_dict = with_render_fields.__get__(observation, Observation)
    return pipeline


class SmallSampleFakePipeline(FakePipeline):
    def __init__(self, observations):
        super().__init__(observations)
        for observation in observations:
            observation.params = {
                "samples": observation.samples,
                "descriptor": observation.render_descriptor,
                "measuredF0": observation.measured_f0,
            }
        self.learn.MIN_OBSERVATIONS = 24
        self.learn.fit_types = self.fit_types
        self.learn.population_frame = lambda rows: None
        self.learn.invert_gestures = lambda *args, **kwargs: (0.0, 1.0)
        self.learn.render_and_measure = self.render_and_measure

    def build(self, observations, inventory, calibration, **kwargs):
        return {"species": []}

    def fit_types(self, observations, k, seed=0):
        fitted = []
        for observation in observations[:k]:
            entry = observation.to_dict()
            entry.update(observation.params)
            entry["learned"] = {
                "resynthesisCosine": float(observation.render_descriptor[0]),
                "f0ErrorPercent": 0.0,
            }
            fitted.append(SimpleNamespace(
                syllable=entry, members=[observation],
                resynthesis_cosine=0.0, f0_error_percent=0.0))
        return fitted

    def render_and_measure(self, fitted, calibration, frame):
        fitted.resynthesis_cosine = fitted.syllable["learned"]["resynthesisCosine"]
        fitted.f0_error_percent = 0.0
        return np.asarray(fitted.syllable["descriptor"], dtype=np.float64)


def pcm():
    return np.zeros(48000, dtype=np.int16).tobytes()


def synthesize(observations):
    pipeline = pipeline_for(observations)
    return detail_lyrebird.resynthesize_recording(
        pcm(), "Test_bird", lyrebird_dir=Path("/fake"), _pipeline=pipeline)


def test_short_syllable_rejected():
    result = synthesize([Observation("short", dur=0.039), Observation("valid", dur=0.1)])
    require(result.syllable_count == 1, result.syllable_count)
    require(result.parameters[0]["id"] == "valid", result.parameters)


def test_selection_limit_and_order():
    observations = [
        Observation("low", dur=0.2, snr=2),
        Observation("best", dur=0.1, snr=30),
        Observation("middle", dur=0.1, snr=20),
        Observation("last", dur=0.1, snr=10),
    ]
    result = synthesize(observations)
    require(result.syllable_count == 3, result.syllable_count)
    require([p["id"] for p in result.parameters] == ["best", "middle", "last"], result.parameters)
    require(result.samples.dtype == np.float32, result.samples.dtype)
    require(result.sample_rate == 48000, result.sample_rate)
    require(48000 <= len(result.samples) <= 4 * 48000, len(result.samples))
    require(result.median_cosine == 1.0, result.median_cosine)
    require(result.median_f0_error_percent == 0.0, result.median_f0_error_percent)


def test_small_training_set_uses_direct_fit():
    observations = [Observation(f"call-{index}", dur=0.1) for index in range(11)]
    pipeline = SmallSampleFakePipeline(observations)
    result = detail_lyrebird.resynthesize_recording(
        pcm(), "Test_bird", lyrebird_dir=Path("/fake"), _pipeline=pipeline)
    require(result.syllable_count == 3, result.syllable_count)
    require(result.median_cosine == 1.0, result.median_cosine)


def test_no_valid_syllable():
    expect_error(lambda: synthesize([Observation(dur=0.01, snr=-5)]), "40")


def test_cosine_gate():
    expect_error(lambda: synthesize([Observation(cosine=0.44)]), "0.45")


def test_f0_gate():
    expect_error(lambda: synthesize([Observation(f0=1000, measured_f0=1210)]), "20")


def test_zero_gate():
    expect_error(lambda: synthesize([Observation(samples=np.zeros(480, dtype=np.float32))]), "silent")


def test_nan_gate():
    samples = np.full(480, 0.2, dtype=np.float32)
    samples[3] = np.nan
    expect_error(lambda: synthesize([Observation(samples=samples)]), "finite")


def test_clipping_gate():
    expect_error(lambda: synthesize([Observation(samples=np.full(480, 2.0, dtype=np.float32))]), "clipping")


def test_real_cuckoo_smoke():
    from bird_detail_pack import _read_recording
    wav = Path(os.environ["PERCH_CUCKOO_WAV"])
    worker = Path(os.environ["PERCH_LYREBIRD_DIR"])
    result = detail_lyrebird.resynthesize_recording(
        _read_recording(wav), "Cuculus_canorus", lyrebird_dir=worker)
    require(result.syllable_count >= 1, "real cuckoo produced no syllables")
    require(result.median_cosine >= 0.45, result.median_cosine)
    require(result.median_f0_error_percent <= 20.0, result.median_f0_error_percent)
    require(48000 <= len(result.samples) <= 4 * result.sample_rate, len(result.samples))
    print(f"real cuckoo: classes={result.syllable_count} cosine={result.median_cosine:.6f} "
          f"f0Error={result.median_f0_error_percent:.2f}%")


def main():
    run("short syllables are excluded", test_short_syllable_rejected)
    run("representative selection and valid result", test_selection_limit_and_order)
    run("small training set uses direct fit", test_small_training_set_uses_direct_fit)
    run("no valid syllable", test_no_valid_syllable)
    run("cosine quality gate", test_cosine_gate)
    run("F0 quality gate", test_f0_gate)
    run("silent output gate", test_zero_gate)
    run("non-finite output gate", test_nan_gate)
    run("severe clipping gate", test_clipping_gate)
    if os.environ.get("PERCH_CUCKOO_WAV"):
        if not os.environ.get("PERCH_LYREBIRD_DIR"):
            FAILURES.append("PERCH_LYREBIRD_DIR is required for the real cuckoo smoke")
        else:
            run("real cuckoo resynthesis", test_real_cuckoo_smoke)
    else:
        print("SKIP: real cuckoo smoke (PERCH_CUCKOO_WAV is not set)")
    if FAILURES:
        for failure in FAILURES:
            print(f"FAIL: {failure}")
        raise SystemExit(1)
    print("detail Lyrebird fake-pipeline checks passed")


if __name__ == "__main__":
    main()
