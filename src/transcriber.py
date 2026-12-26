"""Adaptive local transcription engine.

Qwen3-ASR provides GPU transcription, Parakeet provides fast CPU transcription,
and the complete Whisper catalogue preserves translation and language coverage.
Apple Silicon uses MLX/MPS when installed. Model loading and inference share a
lock so background replacement cannot invalidate an active job.
"""

from __future__ import annotations

import gc
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from platformdirs import user_cache_dir

from src.confidence import annotate_recognition
from src.hardware import HardwareProfile, ModelCompatibility, detect_hardware
from src.jobs import check_cancelled
from src.model_cache import complete_modern_ids, local_whisper_path
from src.models import (
    AUTO_FAST_MODEL_ID,
    AUTO_MODEL_ID,
    AUTO_MULTILINGUAL_MODEL_ID,
    MODEL_CATALOG,
    get_model,
)
from src.overlap import OverlapSeparator
from src.translation import TranslationEngine, TranslationResourceError
from src.translation_languages import normalize_language, whisper_language

ProgressCallback = Callable[[float], None]
LoadStatusCallback = Callable[[str, str, str], None]


@dataclass
class TranscriptionOptions:
    task: str = "transcribe"
    language: str | None = None
    beam_size: int = 5
    vad_filter: bool = True
    word_timestamps: bool = True
    initial_prompt: str | None = None
    cancel_event: threading.Event | None = None
    target_language: str | None = None
    conversation: bool = False
    partner_language: str | None = None
    third_language: str | None = None
    offline: bool = False
    overlap_separation: bool = False
    activity_callback: Callable[[str], None] | None = None
    original_callback: Callable[[dict[str, Any]], None] | None = None
    translation_model: str = "madlad400-3b"
    translation_cache: str | None = None
    translation_context: bool = False
    glossary: str = ""
    recover_model_errors: bool = False
    file_language_by_turn: bool = True
    file_preview: Callable[[str, str, float], None] | None = None


@dataclass
class EngineStatus:
    model_id: str
    requested_device: str
    device: str
    backend: str
    compute_type: str
    requested_model_id: str = ""
    fallback_reason: str = ""
    memory_mode: str = "standard"
    worker_pid: int | None = None


class TranscriberEngine:
    def __init__(self, hardware: HardwareProfile | None = None, *, isolated_cpu: bool = True):
        self.hardware = hardware or detect_hardware()
        self.model: Any = None
        self.model_name: str | None = None
        self.device = "cpu"
        self.backend = "none"
        self.compute_type = "int8"
        self.current_status: EngineStatus | None = None
        self._load_lock = threading.RLock()
        self._isolated_cpu = isolated_cpu
        self._cpu_worker = None
        self.translator = TranslationEngine()
        self.separator = OverlapSeparator()
        self.language_identifier = None
        self.model_cache = Path(user_cache_dir("LocalTranscriberPro", "Vhaloo")) / "models"
        self.model_cache.mkdir(parents=True, exist_ok=True)

        # Compatibility attributes used by the v1 interface and external users.
        self.has_nvidia_gpu = self.hardware.nvidia_detected
        self.torch_cuda_available = self.hardware.torch_cuda
        self.cuda_missing = self.has_nvidia_gpu and not (
            self.hardware.ctranslate_cuda or self.hardware.torch_cuda
        )
        self.mps_available = self.hardware.mlx_available or self.hardware.torch_mps

    def check_hardware(self) -> HardwareProfile:
        self.hardware = detect_hardware()
        return self.hardware

    def recommend_model(self) -> str:
        return self.hardware.recommended_model(cached_model_ids=self.cached_model_ids())

    @staticmethod
    def _normalize_device(device_mode: str) -> str:
        return HardwareProfile.normalize_device(device_mode)

    def _resolve_device(self, requested: str) -> str:
        requested = self._normalize_device(requested)
        if requested == "auto":
            return self.hardware.best_device
        if requested == "cuda" and not (self.hardware.ctranslate_cuda or self.hardware.torch_cuda):
            raise RuntimeError(
                "NVIDIA GPU was requested, but no compatible CUDA AI runtime is available. "
                "Use Automatic or CPU, or repair the NVIDIA runtime."
            )
        if requested == "metal" and not (self.hardware.mlx_available or self.hardware.torch_mps):
            raise RuntimeError("Apple GPU was requested, but MLX/MPS is not available. Use Automatic or CPU.")
        return requested

    def load_model(
        self,
        model_id: str,
        device_mode: str = "auto",
        status_callback: LoadStatusCallback | None = None,
        options: TranscriptionOptions | None = None,
    ) -> EngineStatus:
        with self._load_lock:
            if options and options.target_language:
                options = replace(options, task="transcribe")
            if (self.current_status is None or self.current_status.requested_model_id != model_id
                    or self.current_status.requested_device != self._normalize_device(device_mode)):
                self.translator.unload()
            status = self._load_model_unlocked(model_id, device_mode, status_callback, options)
            if options and options.target_language:
                self.translator.configure(options.translation_model, options.translation_cache,
                                          options.translation_context, options.glossary)
                if status_callback:
                    status_callback("translation_prepare", "MADLAD-400", status.device)
                try:
                    extra = {"allow_cpu_virtual_memory": True} if status.memory_mode == "virtual" else {}
                    self.translator.load(self.hardware, allow_download=not options.offline, cancel_event=options.cancel_event, **extra)
                except TranslationResourceError:
                    if self._normalize_device(device_mode) not in {"auto", "cpu"} or status.memory_mode == "virtual":
                        raise
                    # Keep the selected speech checkpoint. Paging the same
                    # translator avoids downloading a second ASR after MT
                    # reserves resources that the recognizer also needs.
                    if status_callback:
                        status_callback("cpu_virtual", "MADLAD-400", "cpu")
                    self.translator.load(self.hardware, allow_download=not options.offline,
                                         cancel_event=options.cancel_event, allow_cpu_virtual_memory=True)
                    if "translation_cpu_paging" not in status.fallback_reason:
                        status.fallback_reason = ";".join(filter(None, (status.fallback_reason, "translation_cpu_paging")))
            else:
                self.translator.unload()
            if options and options.overlap_separation and getattr(self, "_cpu_worker", None) is None:
                if status_callback:
                    status_callback("separation_prepare", "SepFormer · 2", "cpu")
                self.separator.load(allow_download=not options.offline, cancel_event=options.cancel_event)
            if options and options.conversation and getattr(self, "_cpu_worker", None) is None and self.backend in {"qwen3-asr", "parakeet-onnx"}:
                if self.language_identifier is None:
                    try:
                        from src.omnilingual import TextLanguageIdentifier
                        if status_callback:
                            status_callback("engine_start", "GlotLID", "cpu")
                        self.language_identifier = TextLanguageIdentifier(options.offline, options.cancel_event)
                    except Exception:
                        check_cancelled(options.cancel_event)
                        logging.warning("Local language hints unavailable; confirm the conversation pair manually")
            else:
                self.language_identifier = None
            return status

    def reset_translation_session(self, options: TranscriptionOptions) -> None:
        if options.target_language:
            self.translator.reset_conversation(options.target_language, options.partner_language)

    def preload_cuda(
        self, model_id: str, device_mode: str, options: TranscriptionOptions,
        status_callback: LoadStatusCallback | None = None,
    ) -> EngineStatus | None:
        """Warm only a cached GPU recognizer, without replacing a resident engine."""
        if not self.hardware.can_preload_cuda(device_mode):
            return None
        with self._load_lock:
            check_cancelled(options.cancel_event)
            if self.model is not None:
                return None
            self.hardware.refresh_resources()
            selection = self.hardware.cuda_preload_selection(
                model_id, device_mode, self.cached_model_ids(), options.language, options.task
            )
            if selection is None:
                logging.info("GPU warm-up deferred: %.2f GiB free VRAM, %.2f GiB host headroom",
                             self.hardware.gpu_vram_free_gb or 0, self.hardware.effective_available_ram_gb)
                return None
            try:
                status = self._load_model_unlocked(
                    model_id, device_mode, status_callback, replace(options, offline=True),
                    preload_selection=selection,
                )
                check_cancelled(options.cancel_event)
            except Exception:
                self.unload_model()
                raise
            logging.info("Startup GPU preload ready: model=%s device=%s", status.model_id, status.device)
            return status

    def _load_model_unlocked(
        self,
        model_id: str,
        device_mode: str = "auto",
        status_callback: LoadStatusCallback | None = None,
        options: TranscriptionOptions | None = None,
        *,
        preload_selection: ModelCompatibility | None = None,
    ) -> EngineStatus:
        def report(stage: str, selected_model: str, device: str) -> None:
            if status_callback:
                status_callback(stage, selected_model, device)

        check_cancelled(options.cancel_event if options else None)
        normalized_device = self._normalize_device(device_mode)
        if (
            self.model is not None
            and self.current_status is not None
            and self.current_status.requested_model_id == model_id
            and self.current_status.requested_device == normalized_device
            and (self._cpu_worker is None or self._cpu_worker.alive)
            and (options is None or get_model(self.current_status.model_id).supports(options.language, options.task))
        ):
            report("model_cached", self.current_status.model_id, self.current_status.device)
            return self.current_status

        report("resource_check", model_id, device_mode)
        if preload_selection is None:
            self.unload_model()
            self.hardware.refresh_resources()
            cached = self.cached_model_ids()
            compatibility = self.hardware.selection_compatibility(
                model_id, device_mode, cached,
                options.language if options else None, options.task if options else "transcribe",
            )
        else:
            compatibility = preload_selection
            cached = self.cached_model_ids()
        requested_model = compatibility.model_id
        if not get_model(requested_model).supports(options.language if options else None, options.task if options else "transcribe"):
            raise RuntimeError("No speech model supports the requested language/task with the current resources.")
        requested_device = self._normalize_device(device_mode)
        if not compatibility.supported:
            raise RuntimeError(
                f"No speech model can be started safely ({compatibility.reason_code}: "
                f"{compatibility.detected:.1f}/{compatibility.required:.1f} GB)."
            )
        target_device = compatibility.device
        virtual = compatibility.reason_code == "cpu_virtual"
        check_cancelled(options.cancel_event if options else None)
        if options and options.offline and requested_model not in cached:
            raise RuntimeError(f"The selected model {requested_model} is not prepared for offline use. "
                               "Prepare this model while connected, then retry.")
        if virtual and self._isolated_cpu:
            return self._load_cpu_worker(requested_model, model_id, normalized_device, report, options)
        available_before_load = self.hardware.effective_free_vram_gb
        fallback_reason = "" if model_id in {AUTO_MODEL_ID, AUTO_FAST_MODEL_ID, AUTO_MULTILINGUAL_MODEL_ID, requested_model} else "hardware_or_task_guard"
        report("model_cached" if requested_model in cached else "model_download", requested_model, target_device)

        if get_model(requested_model).family in {"qwen", "parakeet", "omnilingual"}:
            from src.modern_backends import ParakeetBackend, QwenBackend

            report("engine_start", requested_model, target_device)
            try:
                spec = get_model(requested_model)
                if spec.family == "qwen":
                    self.model = QwenBackend(spec, target_device, self.model_cache,
                                            allow_download=not bool(options and options.offline))
                    backend, compute = "qwen3-asr", "float32" if target_device == "cpu" else "float16"
                elif spec.family == "omnilingual":
                    from src.omnilingual import OmnilingualBackend
                    self.model = OmnilingualBackend(self.hardware.cpu_threads,
                        offline=bool(options and options.offline), cancel_event=options.cancel_event if options else None)
                    backend, compute, target_device = "omnilingual-onnx", "float32", "cpu"
                else:
                    self.model = ParakeetBackend(spec, self.model_cache, self.hardware.cpu_threads,
                                                allow_download=not bool(options and options.offline))
                    backend, compute, target_device = "parakeet-onnx", "int8", "cpu"
            except Exception as error:
                check_cancelled(options.cancel_event if options else None)
                logging.exception("Selected ASR model failed; no alternative checkpoint will be downloaded")
                self.unload_model()
                raise RuntimeError(f"The selected model {requested_model} could not load; "
                                   f"no other speech model was downloaded. Retry or choose another model: {error}") from error
        elif target_device == "metal" and self.hardware.mlx_available:
            # MLX loads lazily inside transcribe(); retaining a marker keeps the
            # same lifecycle as the other backends without duplicating memory.
            backend, compute = "mlx", "float16"
            if self.model_name != requested_model or self.backend != backend or self.device != target_device:
                self.unload_model()
                from src.model_cache import prepare_mlx_model
                self._mlx_model_path = local_whisper_path(self.cache_roots(), requested_model, mlx=True)
                if self._mlx_model_path is None:
                    self._mlx_model_path = prepare_mlx_model(self.model_cache, requested_model,
                                                            allow_download=not bool(options and options.offline))
                self.model = True
        else:
            backend = "faster-whisper"
            compute = self.hardware.compute_type(target_device, requested_model)
            if (
                self.model_name != requested_model
                or self.backend != backend
                or self.device != target_device
                or self.compute_type != compute
            ):
                if preload_selection is None:
                    self.unload_model()
                attempts: list[tuple[str, str]] = [(requested_model, target_device)]
                if preload_selection is None and target_device in {"cuda", "metal"} and normalized_device == "auto":
                    cpu_check = self.hardware.model_compatibility(
                        requested_model, "cpu", requested_model in cached
                    )
                    if cpu_check.supported:
                        attempts.append((requested_model, "cpu"))

                errors: list[Exception] = []
                loaded = False
                for attempt_model, attempt_device in attempts:
                    check_cancelled(options.cancel_event if options else None)
                    attempt_compute = self.hardware.compute_type(attempt_device, attempt_model)
                    report("engine_start", attempt_model, attempt_device)
                    try:
                        from faster_whisper import WhisperModel

                        local_path = local_whisper_path(self.cache_roots(), attempt_model)
                        if local_path is None and not bool(options and options.offline):
                            disk_problem = self.hardware._disk_check(get_model(attempt_model), False)
                            if disk_problem:
                                raise OSError(f"The selected model needs {disk_problem.required:.1f} GB free for this backend")
                        self.model = WhisperModel(
                            str(local_path) if local_path else attempt_model,
                            device="cuda" if attempt_device == "cuda" else "cpu",
                            compute_type=attempt_compute,
                            cpu_threads=max(1, min(self.hardware.cpu_threads, 12)),
                            download_root=str(self.model_cache),
                            local_files_only=local_path is not None or bool(options and options.offline),
                        )
                        if (attempt_model, attempt_device) != attempts[0]:
                            fallback_reason = "engine_retry"
                            report("safe_fallback", attempt_model, attempt_device)
                        requested_model = attempt_model
                        target_device = attempt_device
                        compute = attempt_compute
                        loaded = True
                        break
                    except Exception as faster_error:
                        errors.append(faster_error)
                        logging.exception(
                            "faster-whisper load failed for model=%s device=%s",
                            attempt_model,
                            attempt_device,
                        )
                if not loaded and preload_selection is None and target_device in {"cuda", "metal"}:
                    spec = get_model(requested_model)
                    enough_headroom = (
                        target_device == "metal"
                        or self.hardware.effective_free_vram_gb >= spec.vram_gb * 1.5
                    )
                    if enough_headroom:
                        try:
                            self._load_openai_fallback(requested_model, target_device)
                            backend = "openai-whisper"
                            compute = "float16"
                            fallback_reason = "compatibility_engine"
                            loaded = True
                        except Exception as fallback_error:
                            errors.append(fallback_error)
                if not loaded:
                    check_cancelled(options.cancel_event if options else None)
                    # A GPU failure may retry the same checkpoint in an isolated
                    # CPU process. Do not fetch smaller or older checkpoints.
                    if (preload_selection is None and self._isolated_cpu and model_id == AUTO_MODEL_ID
                            and normalized_device in {"auto", "cpu"}
                            and self.hardware.model_compatibility(requested_model, "cpu-virtual", requested_model in cached).supported):
                        return self._load_cpu_worker(requested_model, model_id, normalized_device,
                                                     report, options, "same_model_cpu_retry")
                    detail = errors[-1] if errors else "unknown engine error"
                    raise RuntimeError(
                        f"The selected model {requested_model} could not load. No other speech model "
                        f"was downloaded. Check OS memory/storage or choose another model: {detail}"
                    ) from (errors[-1] if errors else None)

        self.model_name = requested_model
        self.device = target_device
        self.backend = backend
        self.compute_type = compute
        if target_device == "cuda":
            self.hardware.refresh_resources()
            self.hardware.reclaimable_vram_gb = max(0.0, available_before_load - self.hardware.effective_free_vram_gb)
        logging.info(
            "Loaded model=%s backend=%s device=%s compute=%s",
            requested_model,
            backend,
            target_device,
            compute,
        )
        self.current_status = EngineStatus(
            model_id=requested_model,
            requested_device=requested_device,
            device=target_device,
            backend=backend,
            compute_type=compute,
            requested_model_id=model_id,
            fallback_reason=fallback_reason,
            memory_mode="virtual" if virtual else "standard",
        )
        return self.current_status

    def _load_cpu_worker(self, selected, requested, device_mode, report, options, fallback_reason=""):
        from src.cpu_worker import CPUWorkerClient, options_payload

        self.unload_model()
        check_cancelled(options.cancel_event if options else None)
        worker = self._cpu_worker = CPUWorkerClient()
        report("cpu_virtual", selected, "cpu")

        def receive(kind, value):
            if kind == "load_status":
                report(*value)

        try:
            values = worker.call("load_asr", {
                "model": selected, "hardware": self.hardware.as_dict(),
                "options": options_payload(options or TranscriptionOptions()),
            }, cancel_event=options.cancel_event if options else None, event=receive)
            if values["model_id"] != selected or values["device"] != "cpu":
                raise RuntimeError("The CPU worker returned a different model/device")
            values.update(requested_model_id=requested, requested_device=device_mode,
                          memory_mode="virtual", worker_pid=worker.pid, fallback_reason=fallback_reason)
            self.current_status = EngineStatus(**values)
            self.model, self.model_name = worker, selected
            self.device, self.backend, self.compute_type = "cpu", values["backend"], values["compute_type"]
            return self.current_status
        except BaseException:
            worker.close()
            self._cpu_worker = self.model = self.current_status = None
            raise

    def is_ready(self, model_id: str, device_mode: str = "auto") -> bool:
        return bool(
            self.model is not None
            and self.current_status is not None
            and self.current_status.requested_model_id == model_id
            and self.current_status.requested_device == self._normalize_device(device_mode)
            and (self._cpu_worker is None or self._cpu_worker.alive)
        )

    def _load_openai_fallback(self, model_id: str, device: str) -> None:
        import whisper

        torch_device = "mps" if device == "metal" else device
        # This format is a compatibility fallback, never a second download.
        local = next((path for path in (self.model_cache / "openai" / f"{model_id}.pt",
                      Path.home() / ".cache" / "whisper" / f"{model_id}.pt") if path.is_file()), None)
        if local is None:
            raise RuntimeError("No cached OpenAI-format checkpoint; keeping the selected download only")
        self.model = whisper.load_model(
            str(local),
            device=torch_device,
            download_root=str(self.model_cache / "openai"),
        )

    def unload_model(self) -> None:
        with self._load_lock:
            if self._cpu_worker is not None:
                self._cpu_worker.close()
                self._cpu_worker = None
            # Touch MPS's native allocator only after this engine actually used
            # it. Merely exposing torch.mps does not initialize a Metal device;
            # empty_cache can crash a CPU-only macOS process before first load.
            used_mps = (self.model is not None and self.device == "metal"
                        and self.backend in {"qwen3-asr", "openai-whisper"})
            self.model = None
            self.model_name = None
            self.current_status = None
            self.hardware.reclaimable_vram_gb = 0.0
            gc.collect()
        try:
            torch = sys.modules.get("torch")
            if torch is None:
                return

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            if (used_mps and self.hardware.torch_mps
                    and torch.backends.mps.is_available()):
                torch.mps.empty_cache()
        except (ImportError, RuntimeError):
            pass

    def cancel_cpu_worker(self) -> None:
        # No inference lock: cancelling must also interrupt native model loading.
        worker = self._cpu_worker
        if worker is not None:
            worker.close()
        self.translator.cancel_cpu_worker()

    def transcribe_file(
        self,
        filepath: str | os.PathLike[str],
        options: TranscriptionOptions | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        return self._transcribe(str(filepath), options or TranscriptionOptions(), progress_callback)

    def transcribe_audio(
        self,
        audio_data: np.ndarray,
        options: TranscriptionOptions | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        data = np.asarray(audio_data, dtype=np.float32).reshape(-1)
        options = options or TranscriptionOptions()
        try:
            return self._transcribe(data, options, progress_callback)
        except RuntimeError:
            check_cancelled(options.cancel_event)
            if not options.recover_model_errors or not self.current_status:
                raise
            requested, device = self.current_status.model_id, self.current_status.requested_device
            logging.warning("Restarting the local engine once; captured audio remains available")
            with self._load_lock:
                self.translator.unload()
                self.unload_model()
                self.load_model(requested, device, options=replace(options, offline=True))
                result = self._transcribe(data, replace(options, recover_model_errors=False), progress_callback)
                result["engine_restarted"] = True
                for item in result.get("segments", []):
                    item["engine_restarted"] = True
                return result

    def _transcribe(
        self,
        source: str | np.ndarray,
        options: TranscriptionOptions,
        progress_callback: ProgressCallback | None,
    ) -> dict[str, Any]:
        # Prevent model replacement while lazy generators are executing.
        with self._load_lock:
            check_cancelled(options.cancel_event)
            if options.target_language:
                options = replace(options, task="transcribe")
            if self.model_name and not get_model(self.model_name).supports(options.language, options.task):
                mode = self.current_status.requested_device if self.current_status else "auto"
                if mode == "cpu-virtual":
                    raise RuntimeError("The requested model does not support this language/task. Choose another model explicitly.")
                self._load_model_unlocked(AUTO_MODEL_ID, mode, options=options)
            return self._transcribe_locked(source, options, progress_callback)

    def _transcribe_locked(
        self, source: str | np.ndarray, options: TranscriptionOptions,
        progress_callback: ProgressCallback | None,
    ) -> dict[str, Any]:
        if self.model is None or not self.model_name:
            raise RuntimeError("Model not loaded")

        if options.overlap_separation and getattr(self, "_cpu_worker", None) is None:
            return self._transcribe_overlap(source, options, progress_callback)

        duration = self.audio_duration(source)
        started = time.monotonic()
        if options.activity_callback:
            options.activity_callback("transcribing")
        report = progress_callback
        if progress_callback and options.target_language:
            def report(value):
                progress_callback(min(.75, max(0.0, .75 * value)))
        if getattr(self, "_cpu_worker", None) is not None:
            pair = self.translator.router.pair if self.translator.router else ()
            result = self._cpu_worker.transcribe(source, options, report, conversation_pair=pair)
        elif self.backend in {"qwen3-asr", "parakeet-onnx", "omnilingual-onnx"}:
            from src.modern_backends import transcribe_modern

            result = transcribe_modern(self.model, source, options, duration, report)
            if self.backend == "omnilingual-onnx":
                result["language_probability"] = self.model.language_probability
                result["language_candidates"] = self.model.language_candidates
        elif self.backend == "faster-whisper":
            result = self._transcribe_faster(source, options, duration, report)
        elif self.backend in {"mlx", "openai-whisper"}:
            recognize = self._transcribe_mlx if self.backend == "mlx" else self._transcribe_openai
            if self._detect_file_turns(source, options):
                from src.file_speech import recognize_by_turn

                def decode(audio, local, seconds, progress):
                    return recognize(audio, local, progress)

                result = recognize_by_turn(source, options, duration, report, decode)
            else:
                result = recognize(source, options, report)
        else:
            raise RuntimeError(f"Unknown transcription backend: {self.backend}")
        result["duration"] = duration
        result["processing_seconds"] = time.monotonic() - started
        result["model"] = self.model_name
        result["device"] = self.device
        result["backend"] = self.backend
        if getattr(self, "_cpu_worker", None) is None and not result.get("by_turn"):
            self._annotate_text_language(result, options)
            annotate_recognition(result)
        if options.task == "translate":
            for item in result.get("segments", []):
                # Legacy Whisper translation emits English, not the detected source language.
                item["target_language"] = "en"
        if options.target_language:
            if options.original_callback:
                options.original_callback(result)
            if options.activity_callback:
                options.activity_callback("translating")
            if result.get("by_turn"):
                from src.file_speech import translate_turns
                result = translate_turns(self.translator, result, options, progress_callback)
            elif result.get("overlap_experimental"):
                # The remote separator can return a different language for each
                # voice. Do not merge them into the last detected language.
                translated = []
                for item in result.get("segments", []):
                    partial = {"text": item.get("text", ""), "segments": [item],
                               "language": item.get("language", result.get("language")),
                               "language_probability": item.get("language_probability")}
                    value = self.translator.translate_result(partial, options.target_language, options.conversation,
                                                             options.third_language, options.cancel_event)
                    translated.extend(value.get("segments", []))
                result.update(segments=translated, text=" ".join(item["text"] for item in translated),
                              conversation_pair=list(self.translator.router.pair) if self.translator.router else [])
            else:
                result = self.translator.translate_result(result, options.target_language, options.conversation,
                                                          options.third_language, options.cancel_event)
            result["translation_device"] = self.translator.device
            result["processing_seconds"] = time.monotonic() - started
        check_cancelled(options.cancel_event)
        if progress_callback:
            progress_callback(1.0)
        return result

    def _annotate_text_language(self, result, options):
        identifier = getattr(self, "language_identifier", None)
        if identifier is None or not options.conversation or options.language or not result.get("text", "").strip():
            return
        try:
            candidates = identifier.predict(result["text"])
        except Exception:
            check_cancelled(options.cancel_event)
            logging.warning("Local language hints failed; the recognized text remains available")
            return
        source = normalize_language(result.get("language"))
        if not source and candidates and get_model(self.model_name).supports(candidates[0]["language"], "transcribe"):
            source = candidates[0]["language"]
            result["language"] = source
        # This is GlotLID's real text-language score, not a probability
        # fabricated from the recognizer's unscored language label.
        probability = next((item["probability"] for item in candidates if item["language"] == source), 0.0)
        result.update(language_candidates=candidates, language_probability=probability,
                      language_detection="text-glotlid-v3")
        for item in result.get("segments", []):
            item["language_detection"] = "text-glotlid-v3"

    def _transcribe_overlap(self, source, options, progress_callback):
        from src.media import iter_audio_chunks
        from src.segments import shift_segments

        started = time.monotonic()
        duration = self.audio_duration(source)
        blocks = ((offset / 16000, source[offset:offset + 6 * 16000]) for offset in range(0, len(source), 6 * 16000)) \
            if isinstance(source, np.ndarray) else iter_audio_chunks(source, seconds=6)
        segments = []
        language = None
        for offset, audio in blocks:
            if options.activity_callback:
                options.activity_callback("separating")
            sources = self.separator.separate(audio, options.cancel_event)
            for index, separated in enumerate(sources):
                check_cancelled(options.cancel_event)
                if float(np.sqrt(np.mean(separated ** 2))) < 0.001:
                    continue
                result = self._transcribe_locked(separated, replace(options, overlap_separation=False, original_callback=None), None)
                language = result.get("language") or language
                values = shift_segments(result.get("segments", []), offset)
                for item in values:
                    item.update(overlap_experimental=True, separated_source=index + 1,
                                speaker=f"Separated {index + 1} · {offset:.0f}s")
                segments.extend(values)
            if progress_callback and duration:
                progress_callback(min(0.99, (offset + len(audio) / 16000) / duration))
        segments.sort(key=lambda item: item["start"])
        if progress_callback:
            progress_callback(1.0)
        return {"text": " ".join(item["text"] for item in segments), "segments": segments, "language": language,
                "duration": duration, "processing_seconds": time.monotonic() - started, "model": self.model_name,
                "device": self.device, "backend": self.backend, "overlap_experimental": True,
                "translation_device": self.translator.device if options.target_language else None,
                "conversation_pair": list(self.translator.router.pair) if options.conversation and self.translator.router else []}

    def _detect_file_turns(self, source, options):
        return (isinstance(source, str) and options.file_language_by_turn and options.vad_filter
                and whisper_language(options.language) is None and get_model(self.model_name).multilingual)

    def _transcribe_faster(
        self,
        source: str | np.ndarray,
        options: TranscriptionOptions,
        duration: float,
        progress_callback: ProgressCallback | None,
    ) -> dict[str, Any]:
        language = whisper_language(options.language)
        if self._detect_file_turns(source, options):
            from src.file_speech import recognize_by_turn
            return recognize_by_turn(source, options, duration, progress_callback, self._transcribe_faster)
        constrained_probability = None
        pair = self.translator.router.pair if self.translator.router else ()
        if options.conversation and language is None and len(pair) == 2 and isinstance(source, np.ndarray) and hasattr(self.model, "detect_language"):
            detected, probability, candidates = self.model.detect_language(audio=source, vad_filter=bool(options.vad_filter))
            allowed = [item for item in candidates if normalize_language(item[0]) in pair]
            candidate = max(allowed, key=lambda item: item[1], default=None)
            # Keep strong evidence of an unexpected language; do not force all
            # sound into a previously learned pair. Confidence stays absolute.
            if candidate and candidate[1] >= 0.15 and (probability < 0.65 or normalize_language(detected) in pair):
                language, constrained_probability = candidate
        segments_iter, info = self.model.transcribe(
            source,
            task=options.task,
            language=language,
            beam_size=max(1, int(options.beam_size)),
            vad_filter=bool(options.vad_filter),
            vad_parameters={"min_silence_duration_ms": 500},
            word_timestamps=bool(options.word_timestamps),
            initial_prompt=options.initial_prompt or None,
            condition_on_previous_text=True,
        )
        segments: list[dict[str, Any]] = []
        for item in segments_iter:
            check_cancelled(options.cancel_event)
            words = []
            for word in item.words or []:
                words.append(
                    {
                        "start": float(word.start),
                        "end": float(word.end),
                        "word": word.word,
                        "probability": float(word.probability),
                    }
                )
            segment = {
                "start": float(item.start),
                "end": float(item.end),
                "text": item.text.strip(),
                "words": words,
                "avg_logprob": getattr(item, "avg_logprob", None),
                "no_speech_prob": getattr(item, "no_speech_prob", None),
            }
            segments.append(segment)
            if progress_callback and duration > 0:
                progress_callback(min(0.99, segment["end"] / duration))
        return {
            "text": " ".join(item["text"] for item in segments).strip(),
            "segments": segments,
            "language": getattr(info, "language", language),
            "language_probability": constrained_probability if constrained_probability is not None else getattr(info, "language_probability", None),
            "language_candidates": [{"language": code, "probability": float(score)}
                                    for code, score in (getattr(info, "all_language_probs", None) or [])[:3]],
        }

    def _transcribe_mlx(
        self,
        source: str | np.ndarray,
        options: TranscriptionOptions,
        progress_callback: ProgressCallback | None,
    ) -> dict[str, Any]:
        import mlx_whisper

        language = whisper_language(options.language)
        result = mlx_whisper.transcribe(
            source,
            path_or_hf_repo=str(self._mlx_model_path),
            task=options.task,
            language=language,
            word_timestamps=bool(options.word_timestamps),
            initial_prompt=options.initial_prompt or None,
            condition_on_previous_text=True,
            fp16=True,
            verbose=False,
        )
        if progress_callback:
            progress_callback(0.99)
        return self._normalize_result(result)

    def _transcribe_openai(
        self,
        source: str | np.ndarray,
        options: TranscriptionOptions,
        progress_callback: ProgressCallback | None,
    ) -> dict[str, Any]:
        language = whisper_language(options.language)
        result = self.model.transcribe(
            source,
            task=options.task,
            language=language,
            beam_size=max(1, int(options.beam_size)),
            word_timestamps=bool(options.word_timestamps),
            initial_prompt=options.initial_prompt or None,
            fp16=self.device in {"cuda", "metal"},
            verbose=False,
        )
        if progress_callback:
            progress_callback(0.99)
        return self._normalize_result(result)

    @staticmethod
    def _normalize_result(result: dict[str, Any]) -> dict[str, Any]:
        normalized: list[dict[str, Any]] = []
        for item in result.get("segments", []):
            normalized.append(
                {
                    "start": float(item.get("start", 0.0)),
                    "end": float(item.get("end", 0.0)),
                    "text": str(item.get("text", "")).strip(),
                    "words": item.get("words", []),
                    "avg_logprob": item.get("avg_logprob"),
                }
            )
        return {
            "text": str(result.get("text", "")).strip(),
            "segments": normalized,
            "language": result.get("language"),
        }

    @staticmethod
    def audio_duration(source: str | np.ndarray) -> float:
        if isinstance(source, np.ndarray):
            return float(source.size) / 16000.0
        try:
            import av

            with av.open(source) as container:
                stream = next((item for item in container.streams if item.type == "audio"), None)
                if stream and stream.duration is not None and stream.time_base is not None:
                    return float(stream.duration * stream.time_base)
                if container.duration is not None:
                    return float(container.duration) / 1_000_000.0
        except (OSError, StopIteration, ValueError):
            pass
        return 0.0

    @staticmethod
    def cleanup_text(text: str) -> str:
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return ""
        # Ordinary speech such as "thank you" is valid. Silence is handled by
        # acoustic VAD, never by deleting a phrase solely because of its words.
        repeated = re.fullmatch(r"(.{3,80}?)(?:\s+\1){2,}", text, flags=re.IGNORECASE)
        return repeated.group(1).strip() if repeated else text

    def cache_roots(self) -> list[Path]:
        roots = [
            self.model_cache,
            Path.home() / ".cache" / "whisper",
            Path.home() / ".cache" / "huggingface" / "hub",
            Path.home() / "Library" / "Caches" / "huggingface" / "hub",
        ]
        unique: list[Path] = []
        for root in roots:
            resolved = root.expanduser()
            if resolved not in unique:
                unique.append(resolved)
        return unique

    def cached_model_ids(self) -> set[str]:
        """Identify cached checkpoints without recursively measuring their size."""
        found: set[str] = complete_modern_ids(self.model_cache)
        from src.omnilingual import cached_checkpoint
        if cached_checkpoint(getattr(self, "omnilingual_cache_root", None)):
            found.add("omnilingual-1b-v2")
        for spec in sorted(MODEL_CATALOG, key=lambda item: len(item.model_id), reverse=True):
            if spec.family != "whisper":
                continue
            if (local_whisper_path(self.cache_roots(), spec.model_id)
                    or self.hardware.mlx_available and local_whisper_path(self.cache_roots(), spec.model_id, mlx=True)):
                found.add(spec.model_id)
        return found

    @staticmethod
    def _folder_size(path: Path) -> int:
        if path.is_file():
            try:
                return path.stat().st_size
            except OSError:
                return 0
        size = 0
        for root, _, files in os.walk(path):
            for name in files:
                try:
                    size += (Path(root) / name).stat().st_size
                except OSError:
                    pass
        return size

    def get_downloaded_models(self) -> list[dict[str, Any]]:
        from src.model_store import ModelStore
        return sorted(ModelStore.from_engine(self).entries(measure=True), key=lambda item: item["bytes"], reverse=True)

    def delete_model_file(self, path: str | os.PathLike[str]) -> bool:
        try:
            from src.model_store import ModelStore
            return ModelStore.from_engine(self).delete_path(path)
        except OSError:
            logging.exception("Could not delete model cache item: %s", path)
            return False


# Compatibility values for older integrations. The v2 UI uses src.models.
MODEL_SIZES = {spec.model_id: spec.model_id for spec in MODEL_CATALOG}
REVERSE_MODEL_MAP = dict(MODEL_SIZES)
