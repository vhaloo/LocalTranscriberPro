# Local Transcriber Pro 4.1.0 validation

<a id="mixed"></a>
## Language changes in imported recordings

The same 29.75-second synthetic file used for the [4.0.1 check](VALIDATION_4.0.md#installed-app) contains French, English and Bengali, repeated twice. On a Windows system with CUDA and cached Whisper large-v3, the previous single-language pass returned only three of six interventions.

| Offline source check | Result with per-turn detection |
|---|---|
| Three languages, three voices | All six interventions were present in order. Repeated speaker labels followed 1, 2, 3, 1, 2, 3. Whisper sometimes split a turn into multiple sentences. |
| Three English voices | Six interventions and the same recurring speaker order. |
| 32 seconds of silence | Zero transcript segments. |
| Stereo recording with long gaps | The three spoken passages remained near 0, 30 and 60 seconds on the original clock. |

These are checks of coverage and timing on controlled samples. They cannot establish accuracy for a language, dialect, accent or person. Short replies, competing voices, background noise and changes without a pause remain difficult. Review the source audio before relying on names, amounts or other important details.

## Replay and review

Five runs on one Windows machine compared a three-second excerpt starting 810.2 seconds into a generated mono 16 kHz WAV. Direct seeking took a median 31 ms. Sequential decoding with the same decoder took 1,203 ms. Each pair returned identical samples. The measurement excludes playback, model inference and user interface time. Some media require the sequential fallback.

Unit tests exercise timeline offsets, cancellation, the CPU worker payload, language selection, speech spanning a decoding window, bidirectional translation, editing and privacy in filtered exports. Run the suite with Python 3.12 and the development dependencies.

The desktop checks run on an isolated display with generated examples and simulated hardware. They exercise the main workspaces, model preparation, setup wizard, search, retained reading position, the audience display, language and speaker filters, multilingual corrections and exports. The gallery uses English and contains no personal sessions.

## Distribution checks

The [build workflow](../.github/workflows/desktop-build.yml) checks the Windows installers and the packaged applications. A [second workflow](../.github/workflows/experimental-package-check.yml) mounts the macOS DMG, checks the ad-hoc signature, extracts both Linux formats and compares the executables. Each native diagnostic suite exercises CPU transcription, paging, the local translation runtime, a local HTTP media import and both bundled voices.

The [release](https://github.com/vhaloo/LocalTranscriberPro/releases/tag/v4.1.0) supplies a signed manifest and checksums. See [experimental platforms](EXPERIMENTAL_DESKTOP_4.1.md) for limitations. Native runner checks cannot validate physical microphones or every GPU and driver.
