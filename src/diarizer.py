"""Local speaker labels for completed transcripts."""

from __future__ import annotations

import importlib.util
import logging
import math
from collections import defaultdict
from pathlib import Path

import numpy as np
from platformdirs import user_cache_dir

from src.jobs import JobCancelled, check_cancelled
from src.media import SAMPLE_RATE, iter_audio_chunks

HAS_DEPS = all(importlib.util.find_spec(name) is not None for name in ("torch", "torchaudio", "sklearn", "speechbrain"))
MODEL = "speechbrain/spkrec-ecapa-voxceleb"
MIN_CROP = int(0.8 * SAMPLE_RATE)
ANCHOR_CROP = int(1.8 * SAMPLE_RATE)
MAX_CROP = 4 * SAMPLE_RATE
MAX_ANCHORS = 1000


class Diarizer:
    def __init__(self):
        self.classifier = None
        self.enabled = HAS_DEPS
        self.last_warning = ""

    def load_model(self, *, allow_download=True):
        if self.classifier is not None:
            return True
        if not self.enabled:
            return False
        try:
            # Small voice crops lose throughput when a busy desktop runs a
            # full pool on every core. Respect any smaller user limit.
            import torch
            torch.set_num_threads(min(torch.get_num_threads(), 4))
            # Keeping SpeechBrain lazy avoids early imports of torch distributed.
            from speechbrain.inference.speaker import EncoderClassifier
            from speechbrain.utils.fetching import FetchConfig, LocalStrategy

            cache = Path(user_cache_dir("LocalTranscriberPro", "Vhaloo")) / "speechbrain"
            self.classifier = EncoderClassifier.from_hparams(
                source=MODEL, savedir=str(cache), run_opts={"device": "cpu"},
                local_strategy=LocalStrategy.COPY,
                fetch_config=FetchConfig(allow_network=allow_download),
            )
            return True
        except Exception:
            logging.exception("Speaker model unavailable")
            return False

    def _embedding(self, audio):
        import torch

        with torch.inference_mode():
            vector = self.classifier.encode_batch(torch.from_numpy(audio.copy()).unsqueeze(0)).reshape(-1).numpy()
        norm = float(np.linalg.norm(vector))
        return vector / norm if np.isfinite(norm) and norm > 0 else None

    def _extract(self, source, segments, cancel_event):
        crops = []
        for index, segment in enumerate(segments):
            if segment.get("speaker"):
                continue
            start, end = float(segment["start"]), float(segment["end"])
            if not (math.isfinite(start) and math.isfinite(end) and end > max(0.0, start)):
                continue
            left, right = round(max(start, 0.0) * SAMPLE_RATE), round(end * SAMPLE_RATE)
            span = right - left
            if span < MIN_CROP:
                continue
            width = min(MAX_CROP, span)
            if span >= 2 * MAX_CROP:
                edge = min(SAMPLE_RATE // 4, (span - 2 * MAX_CROP) // 2)
                crops.extend(((left + edge + width, left + edge, index), (right - edge, right - edge - width, index)))
            else:
                begin = left + (span - width) // 2
                crops.append((begin + width, begin, index))
        if not crops:
            return []
        crops.sort()

        samples = []
        cursor = 0
        tail = np.empty(0, dtype=np.float32)
        end = 0

        def collect(last=False):
            nonlocal cursor
            while cursor < len(crops) and (last or crops[cursor][0] <= end):
                check_cancelled(cancel_event)
                right, left, index = crops[cursor]
                cursor += 1
                window = audio[max(0, left - origin):max(0, right - origin)]
                if len(window) < MIN_CROP or not np.isfinite(window).all():
                    continue
                # Near-silence is not evidence of an additional person.
                if float(np.mean(window ** 2)) < 0.0015 ** 2:
                    continue
                vector = self._embedding(window)
                if vector is not None:
                    samples.append((index, len(window), vector))

        for offset, chunk in iter_audio_chunks(source):
            check_cancelled(cancel_event)
            offset = round(offset * SAMPLE_RATE)
            if offset != end:
                tail = tail[:0]
            origin = offset - len(tail)
            audio = np.concatenate((tail, chunk)) if len(tail) else chunk
            end = offset + len(chunk)
            collect()
            if cursor == len(crops):
                return samples
            tail = audio[-MAX_CROP:]
        if end:
            collect(last=True)
        return samples

    @staticmethod
    def _group(samples, num_speakers, cancel_event):
        from sklearn.cluster import AgglomerativeClustering

        if not samples:
            return {}
        anchors = [sample for sample in samples if sample[1] >= ANCHOR_CROP]
        if not anchors:
            return {}
        if len(anchors) > MAX_ANCHORS:
            anchors = [anchors[i] for i in np.linspace(0, len(anchors) - 1, MAX_ANCHORS, dtype=int)]
        if len(anchors) == 1:
            labels = [0]
        else:
            count = max(1, min(int(num_speakers), len(anchors))) if num_speakers else None
            labels = AgglomerativeClustering(
                n_clusters=count, metric="cosine", linkage="average",
                distance_threshold=None if count else 0.60,
            ).fit_predict(np.stack([sample[2] for sample in anchors]))
        check_cancelled(cancel_event)

        groups = defaultdict(list)
        for label, sample in zip(labels, anchors, strict=True):
            groups[int(label)].append(sample)
        centroids = {}
        for label, members in groups.items():
            turns = len({index for index, _, _ in members})
            # Repeat evidence admits a voice in a long session. A clearly
            # voiced single turn can still establish a speaker in a short clip.
            if not (num_speakers or turns >= 2 or len(groups) == 1
                    or (len(anchors) <= 12 and max(length for _, length, _ in members) >= 2.5 * SAMPLE_RATE)):
                continue
            mean = np.mean([vector for _, _, vector in members], axis=0)
            norm = np.linalg.norm(mean)
            if norm > 0:
                centroids[label] = mean / norm
        if not centroids:
            return {}

        names = list(centroids)
        reference = np.stack(list(centroids.values()))
        votes = defaultdict(set)
        # Bound the score matrix for long meetings and avoid allocating a
        # second score array for every speaker comparison.
        for offset in range(0, len(samples), 128):
            check_cancelled(cancel_event)
            batch = samples[offset:offset + 128]
            scores = np.stack([vector for _, _, vector in batch]) @ reference.T
            winners = scores.argmax(axis=1)
            positions = np.arange(len(batch))
            highest = scores[positions, winners]
            scores[positions, winners] = -2
            second = scores.max(axis=1)
            for row, (index, length, _) in enumerate(batch):
                cutoff = 0.53 if length < ANCHOR_CROP else 0.46
                if highest[row] >= cutoff and highest[row] - second[row] >= 0.10:
                    votes[index].add(names[int(winners[row])])
        return {index: next(iter(labels)) for index, labels in votes.items() if len(labels) == 1}

    def process(self, audio_path, segments, num_speakers=None, callback=None, cancel_event=None, *, allow_download=True):
        """Add speaker metadata while preserving transcript text and existing labels."""
        result = [dict(item) for item in segments]
        self.last_warning = ""
        pending = [item for item in result if not item.get("speaker")]
        if not pending:
            return result
        check_cancelled(cancel_event)
        if not self.load_model(allow_download=allow_download):
            check_cancelled(cancel_event)
            self.last_warning = "diarization_unavailable"
            return result
        try:
            samples = self._extract(str(audio_path), result, cancel_event)
            assignments = self._group(samples, num_speakers, cancel_event)
        except JobCancelled:
            raise
        except Exception:
            logging.exception("Speaker grouping failed")
            self.last_warning = "diarization_unavailable"
            return result
        labels = {}
        used = {item.get("speaker") for item in result if item.get("speaker")}
        next_label = 1
        for index in sorted(assignments, key=lambda index: float(result[index]["start"])):
            cluster = assignments[index]
            if cluster not in labels:
                while f"Speaker {next_label}" in used:
                    next_label += 1
                labels[cluster] = f"Speaker {next_label}"
                next_label += 1
            result[index]["speaker"] = labels[cluster]
            result[index].pop("speaker_warning", None)
        if len(assignments) < len(pending):
            self.last_warning = "diarization_partial" if assignments else "diarization_uncertain"
            for item in pending:
                if not item.get("speaker"):
                    item["speaker_warning"] = self.last_warning
        if callback:
            callback(f"Speaker grouping: {len(assignments)}/{len(pending)} passages labeled, {len(labels)} voices")
        return result
