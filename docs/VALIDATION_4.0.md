# Local Transcriber Pro 4.0.1 validation

## Workspace and recovery

The English screenshots use sample conversations on an isolated Linux display. They show the desktop widgets, with simulated hardware and audio inputs. No real conversation, profile or workstation path is used.

- `scripts/qa_workspace.py` checks all five tasks at 1320 × 990 and 1024 × 768, literal and Arabic search, focus mode, language switching, two independent reading positions and selection during live updates.
- `scripts/qa_studio.py` exercises the review list, filters, bookmarks, accent-insensitive search, filtered print export, editing, quick actions, settings, the wizard, incremental paragraph merging, speaker controls and background history search. Run with `xvfb-run -a -s "-screen 0 1920x1200x24" python scripts/qa_studio.py`.
- The guided setup test checks contextual help and retained controls. The speech test dispatches lines to a test double. It covers all three languages, the audience window, selection and scroll behavior. The conversation check covers manual corrections, language changes during capture and confidential saving rules.
- Unit tests cover translated lines arriving after a bookmark, legacy segment IDs, multiple sources with identical speaker labels, export isolation, escaping untrusted transcript text, canceled searches and GPU admission with less available memory.

## Rendering measurements

On one Linux/Xvfb setup, each run started with 800 synthetic turns and added 32 more one at a time. Three alternating runs compared the previous main branch (`f8e9d84`) and the 4.0 workspace on the same host. The rendering code and screenshots are unchanged since the 4.0.0 candidate. Values below are the median elapsed time to update Tk widgets, including idle drawing callbacks.

| View | 3.7.2 | 4.0 |
|---|---:|---:|
| Paragraphs | 390 ms | 94 ms |
| Original and translation | 718 ms | 93 ms |

For a comparable test, run the 4.0.1 script from either source checkout with `xvfb-run -a python /path/to/benchmark_workspace.py`. Each run validates the final passage and checks the paragraph text against the full formatter. Timing depends on the host and workload. Audio recognition, translation inference and disk writes are outside this measurement.

## Local audio checks

Whisper large-v3 loaded from the local cache on an NVIDIA RTX 5070 using CUDA mixed precision. Short generated French, English, Arabic, Bengali and Chinese clips produced the expected language codes and nonempty output. A 32-second silence fixture produced zero segments. These checks do not establish accuracy for a language or dialect. See the [language tables](../README.md#langues) for the separate measured data.

With network access blocked, an 18.18-second French and Arabic fixture produced three final turns with both translation directions and a third language (English). Whisper large-v3 and MADLAD 3B both used CUDA. The test injected sample audio into the recorder and did not access a microphone. It checks routing and completion, not translation quality or real-time latency.

Three different voice samples repeated in the same order produced the expected three recurring labels on six supplied time intervals. Automatic and specified speaker counts were exercised. This controlled check does not cover speaker identification in noisy rooms or overlapping speech.

## Packages

The [desktop workflow](../.github/workflows/desktop-build.yml) checks the source, freezes each application and exercises both Windows installers. The [experimental checks](../.github/workflows/experimental-package-check.yml) mount the macOS image and extract each Linux distribution. Verify the five checksums against the signed manifest on the [release page](https://github.com/vhaloo/LocalTranscriberPro/releases/tag/v4.0.1).

Physical microphone configurations, graphics drivers and end-user installation on macOS and Linux remain experimental. See the [platform guide](EXPERIMENTAL_DESKTOP_4.0.md) and the [previous release validation](VALIDATION_3.7.md).
