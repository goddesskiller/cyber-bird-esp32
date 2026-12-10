#!/usr/bin/env python3
from dataclasses import dataclass
import argparse
import importlib
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
import sys
import tempfile

import numpy as np

MIN_SYLLABLE_SECONDS = 0.040
MIN_COSINE = 0.45
MAX_F0_ERROR_PERCENT = 20.0
MAX_PEAK = 1.5


@dataclass
class SynthesisResult:
    samples: np.ndarray
    sample_rate: int
    syllable_count: int
    median_cosine: float
    median_f0_error_percent: float
    parameters: list[dict]


def _load_pipeline(lyrebird_dir: Path):
    root = Path(lyrebird_dir)
    source = root / "pipeline" / "src"
    if not source.is_dir():
        raise ValueError(f"Lyrebird pipeline source is missing: {source}")
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
    learn = importlib.import_module("lyrebird_pipeline.learn")
    syrinx = importlib.import_module("lyrebird_pipeline.syrinx")
    features = importlib.import_module("lyrebird_pipeline.features")
    calibration_path = root / "app" / "static" / "lyrebird" / "syrinx-calibration.json"
    calibration = syrinx.Calibration.from_dict(json.loads(calibration_path.read_text(encoding="utf-8")))
    inventory = json.loads((root / "data" / "inventory.json").read_text(encoding="utf-8"))
    return SimpleNamespace(
        learn=learn, syrinx=syrinx, features=features,
        calibration=calibration, inventory=inventory)


def _finite(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if np.isfinite(number) else default


def _valid_observation(observation):
    if _finite(getattr(observation, "dur", 0.0)) < MIN_SYLLABLE_SECONDS:
        return False
    contour = getattr(observation, "contour", None)
    if not contour:
        return False
    points = np.asarray(contour, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 2 or not np.all(np.isfinite(points)):
        return False
    if np.max(points[:, 1]) <= 0.0:
        return False
    descriptor = getattr(observation, "descriptor", None)
    if descriptor is None:
        return False
    descriptor = np.asarray(descriptor, dtype=np.float64)
    return descriptor.size > 0 and np.all(np.isfinite(descriptor)) and np.linalg.norm(descriptor) > 0.0


def _unit(vector):
    vector = np.asarray(vector, dtype=np.float64)
    norm = float(np.linalg.norm(vector))
    if not np.isfinite(norm) or norm <= 0.0:
        raise ValueError("invalid descriptor for resynthesis comparison")
    return vector / norm


def _public_parameters(syllable):
    parameters = dict(syllable)
    for key in ("samples", "descriptor", "measuredF0", "mel_path", "mel_patch"):
        parameters.pop(key, None)
    return parameters


def _fit_small_sample(candidates, max_types, pipeline):
    frame = pipeline.learn.population_frame(candidates)
    fitted = pipeline.learn.fit_types(candidates, min(max_types, len(candidates)), seed=0)
    learned = []
    for item in fitted:
        rows = [np.asarray(observation.descriptor, dtype=np.float64)
                for observation in item.members if observation.descriptor is not None]
        if not rows:
            continue
        real = np.mean(np.stack(rows), axis=0)
        if frame is not None:
            real = pipeline.features.standardise(real, frame[0], frame[1])
        real = _unit(real)
        pipeline.learn.invert_gestures(item, real, pipeline.calibration, frame)
        descriptor = pipeline.learn.render_and_measure(item, pipeline.calibration, frame)
        if descriptor is None:
            continue
        item.syllable["learned"] = {
            "members": len(item.members),
            "resynthesisCosine": float(descriptor @ real),
            "f0ErrorPercent": float(item.f0_error_percent),
        }
        learned.append(item.syllable)
    return learned


def _resynthesize_with_pipeline(
    pcm: bytes,
    scientific_name: str,
    *,
    sample_rate: int,
    max_types: int,
    pipeline,
) -> SynthesisResult:
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if not pcm or len(pcm) % 2:
        raise ValueError("expected non-empty 16-bit mono PCM")
    if max_types < 1:
        raise ValueError("max_types must be positive")
    mono = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    observations = pipeline.learn.extract_syllables(mono, sample_rate, scientific_name, "current-recording")
    candidates = [observation for observation in observations if _valid_observation(observation)]
    if not candidates:
        raise ValueError("no valid syllable of at least 40 ms with finite F0 and descriptor")
    candidates.sort(key=lambda item: (_finite(getattr(item, "snr", 0.0), -1.0e9),
                                      _finite(getattr(item, "dur", 0.0))), reverse=True)
    document = pipeline.learn.build_learned_inventory(
        candidates,
        getattr(pipeline, "inventory", {"species": []}),
        pipeline.calibration,
        descriptors=None,
        types=max_types,
        seed=0,
        verbose=False,
        inverse_two_start=True,
    )
    species = document.get("species", [])
    learned = species[0].get("syllables", []) if species else []
    if not learned and len(candidates) < getattr(pipeline.learn, "MIN_OBSERVATIONS", 24):
        learned = _fit_small_sample(candidates, max_types, pipeline)
    learned = sorted(
        learned,
        key=lambda syllable: float(syllable.get("learned", {}).get("resynthesisCosine", -1.0)),
        reverse=True,
    )[:max_types]
    if not learned:
        raise ValueError("Lyrebird fitting produced no syllables")

    rendered = []
    parameters = []
    cosines = []
    f0_errors = []
    for syllable in learned:
        metrics = syllable.get("learned", {})
        cosine = float(metrics["resynthesisCosine"])
        f0_error = float(metrics["f0ErrorPercent"])
        raw = pipeline.syrinx.render_syllable(
            syllable, sample_rate=sample_rate, calibration=pipeline.calibration)
        audio = np.asarray(raw, dtype=np.float32)
        if audio.size == 0 or not np.all(np.isfinite(audio)):
            raise ValueError("resynthesis produced non-finite samples")
        peak = float(np.max(np.abs(audio)))
        if peak <= 1.0e-8:
            raise ValueError("resynthesis is silent")
        if peak > MAX_PEAK:
            raise ValueError("resynthesis has severe clipping")
        if peak > 0.9:
            audio = audio * (0.9 / peak)
        cosines.append(cosine)
        f0_errors.append(f0_error)
        parameters.append(_public_parameters(syllable))
        rendered.append((syllable, audio))

    median_cosine = float(np.median(cosines))
    median_f0_error = float(np.median(np.abs(f0_errors)))
    if median_cosine < MIN_COSINE:
        raise ValueError(f"resynthesis cosine below 0.45: {median_cosine:.4f}")
    if median_f0_error > MAX_F0_ERROR_PERCENT:
        raise ValueError(f"F0 absolute error above 20%: {median_f0_error:.4f}")

    pieces = []
    total = 0
    for syllable, audio in rendered:
        gap_seconds = min(max(_finite(syllable.get("gap_before", 0.05), 0.05), 0.02), 0.5)
        gap = np.zeros(int(round(gap_seconds * sample_rate)), dtype=np.float32)
        pieces.extend((gap, audio))
        total += len(gap) + len(audio)
        if total > 4 * sample_rate:
            raise ValueError("resynthesis exceeds 4 seconds")
    samples = np.concatenate(pieces).astype(np.float32)
    if len(samples) < sample_rate:
        samples = np.pad(samples, (0, sample_rate - len(samples)))
    return SynthesisResult(
        samples=samples,
        sample_rate=sample_rate,
        syllable_count=len(learned),
        median_cosine=median_cosine,
        median_f0_error_percent=median_f0_error,
        parameters=parameters,
    )


def resynthesize_recording(
    pcm: bytes,
    scientific_name: str,
    *,
    lyrebird_dir: Path,
    sample_rate: int = 48000,
    max_types: int = 3,
    _pipeline=None,
) -> SynthesisResult:
    if _pipeline is not None:
        return _resynthesize_with_pipeline(
            pcm, scientific_name, sample_rate=sample_rate,
            max_types=max_types, pipeline=_pipeline)
    lyrebird_dir = Path(lyrebird_dir)
    python = Path(os.environ.get(
        "PERCH_LYREBIRD_PYTHON", lyrebird_dir / "pipeline" / ".venv" / "bin" / "python"))
    if not python.is_file():
        raise RuntimeError(
            "Lyrebird Python 3.11/3.12 environment is missing; set PERCH_LYREBIRD_PYTHON")
    with tempfile.TemporaryDirectory(prefix="perch-lyrebird-") as directory:
        directory = Path(directory)
        source = directory / "input.pcm"
        output = directory / "result"
        source.write_bytes(pcm)
        command = [
            str(python), str(Path(__file__).resolve()),
            "--input", str(source), "--output", str(output),
            "--scientific", scientific_name,
            "--lyrebird-dir", str(lyrebird_dir),
            "--sample-rate", str(sample_rate), "--max-types", str(max_types),
        ]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=600)
        if completed.returncode:
            detail = (completed.stderr or completed.stdout).strip()[-3000:]
            raise RuntimeError(f"Lyrebird worker failed: {detail}")
        metadata = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        samples = np.load(output.with_suffix(".npy"), allow_pickle=False)
        return SynthesisResult(samples=samples, **metadata)


def _json_safe(value):
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True, help="raw 16-bit mono PCM")
    parser.add_argument("--output", type=Path, required=True, help="result prefix without suffix")
    parser.add_argument("--scientific", required=True)
    parser.add_argument("--lyrebird-dir", type=Path, required=True)
    parser.add_argument("--sample-rate", type=int, default=48000)
    parser.add_argument("--max-types", type=int, default=3)
    args = parser.parse_args()
    result = _resynthesize_with_pipeline(
        args.input.read_bytes(), args.scientific,
        sample_rate=args.sample_rate, max_types=args.max_types,
        pipeline=_load_pipeline(args.lyrebird_dir))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.save(args.output.with_suffix(".npy"), result.samples, allow_pickle=False)
    metadata = {
        "sample_rate": result.sample_rate,
        "syllable_count": result.syllable_count,
        "median_cosine": result.median_cosine,
        "median_f0_error_percent": result.median_f0_error_percent,
        "parameters": _json_safe(result.parameters),
    }
    args.output.with_suffix(".json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in metadata.items() if key != "parameters"},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
