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

<a id="mixed70"></a>
## One recording with 70 alternating clips

**Whisper large-v3 produced text in all 70 clip windows. It assigned the expected language code to 55 of them.** All 16 Arabic samples received the Arabic code. The experiment does not test whether the model can name an Arabic dialect. Both Cantonese clips received zh, even though the recognized characters were close to the references. Conversely, both Amharic labels were correct but the words were unreliable.

When the language is known, select it explicitly. If the automatic result looks wrong, listen to the source, choose the language and try **Listen again with AI**. For a language outside the selected model's coverage, choose a compatible model first.

The test combined two examples from each of 35 sets in the existing [test collection](../scripts/prepare_language_tests.py) into one 811.5-second mono file at 16 kHz. Each clip started after 2.5 seconds of silence. The table follows the first pass through the collection. The second pass used the other clip from each set in the same order. With network access blocked for inference, the Windows source build used automatic language selection, per-turn detection, beam size 5 and CUDA FP16. The recognizer found 88 speech turns, since some clips also had internal pauses.

A segment belongs to the clip containing its midpoint, allowing 0.5 seconds of padding on either side. A clip counts as covered if at least one nonempty segment is present. Its label is the language with the most recognized speech time. We joined the recognized text within each clip and compared it with the reference using character edits. The comparison follows the [evaluation normalization](../scripts/evaluate_languages.py), omitting spaces, punctuation, annotations and combining marks. Counts include insertions, deletions and substitutions. They can exceed the reference length.

Across the full sample there were 1,360 edits for 4,807 reference characters. Each row has only two clips. These observations apply only to this recording. A general reliability rating or ranking would require a larger, representative sample. No translation accuracy was measured here.

| Sample set | Expected code | First clip | Second clip | Character edits | Reference characters |
|---|---|---|---|---:|---:|
| French | fr | fr | fr | 2 | 229 |
| Arabic · Algeria | ar | ar | ar | 15 | 84 |
| Mandarin | zh | zh | zh | 0 | 44 |
| English | en | en | en | 4 | 169 |
| Arabic · Morocco | ar | ar | ar | 47 | 181 |
| Hindi | hi | hi | **ur** | 154 | 152 |
| Spanish | es | es | es | 1 | 233 |
| Arabic · Egypt | ar | ar | ar | 37 | 82 |
| Urdu | ur | ur | **hi** | 86 | 221 |
| Persian | fa | fa | fa | 6 | 157 |
| Arabic · Jordan | ar | ar | ar | 28 | 102 |
| Tamil | ta | ta | **kn** | 31 | 101 |
| Punjabi | pa | pa | pa | 38 | 107 |
| Arabic · Mauritania | ar | ar | ar | 35 | 68 |
| Bengali | bn | bn | bn | 13 | 101 |
| Lingala | ln | **fr** | **ht** | 42 | 107 |
| Arabic · Palestine | ar | ar | ar | 24 | 168 |
| Pashto | ps | ps | **pa** | 94 | 126 |
| Yoruba | yo | yo | **en** | 59 | 134 |
| Arabic · United Arab Emirates | ar | ar | ar | 33 | 133 |
| Thai | th | th | th | 14 | 163 |
| Somali | so | **ar** | **ar** | 209 | 209 |
| Arabic · Yemen | ar | ar | ar | 36 | 121 |
| Cantonese | yue | **zh** | **zh** | 2 | 76 |
| Hausa | ha | **yo** | **sw** | 31 | 131 |
| Vietnamese | vi | vi | vi | 8 | 126 |
| Igbo | ig | **sw** | **si** | 109 | 168 |
| Japanese | ja | ja | ja | 10 | 116 |
| Amharic | am | am | am | 144 | 146 |
| Korean | ko | ko | ko | 5 | 94 |
| Swahili | sw | sw | sw | 9 | 169 |
| Indonesian | id | id | id | 0 | 152 |
| Turkish | tr | tr | tr | 2 | 167 |
| Gujarati | gu | gu | gu | 18 | 130 |
| Haitian Creole | ht | ht | ht | 14 | 140 |

### Voices speaking at the same time

A separate [offline check](../scripts/evaluate_overlap.py) mixed two level-matched sources for six seconds. The experimental separator improved average SI-SDR by 7.06 dB on English with French and 0.71 dB on Moroccan Arabic with French. This measures signal separation only. Use ordinary speaker labels for people who take turns. Review both tracks carefully if you enable separation for overlapping speech.

## Replay and review

The offline second-reading action returned a nonempty suggestion for each of five excerpts in French, Arabic, Bengali, Japanese and Korean. The original session data remained unchanged in all five cases. A second pass does not guarantee a better transcription. Compare the result against the audio before applying it.

Five runs on one Windows machine compared a three-second excerpt starting 810.2 seconds into a generated mono 16 kHz WAV. Direct seeking took a median 31 ms. Sequential decoding with the same decoder took 1,203 ms. Each pair returned identical samples. The measurement excludes playback, model inference and user interface time. Some media require the sequential fallback.

Unit tests exercise timeline offsets, cancellation, the CPU worker payload, language selection, speech spanning a decoding window, bidirectional translation, editing and privacy in filtered exports. Run the suite with Python 3.12 and the development dependencies.

The desktop checks run on an isolated display with generated examples and simulated hardware. They exercise the main workspaces, model preparation, setup wizard, search, retained reading position, the audience display, language and speaker filters, multilingual corrections and exports. The gallery uses English and contains no personal sessions.

## Distribution checks

The 4.1.0 application passed 367 tests on the local Windows machine. The [expanded suite with release tooling](https://github.com/vhaloo/LocalTranscriberPro/actions/runs/51880891631) passed 386 tests on Windows and 384 on both macOS and Linux. Two tests use Windows-specific attributes or process flags.

All 48 diagnostic reports passed across four native builds and four package checks. The installed or extracted executables matched 73 source modules and five catalogues. The [Windows CUDA installer](https://github.com/vhaloo/LocalTranscriberPro/actions/runs/51879728039) was built separately from the same application revision after a temporary license download failure. The [CPU installer](https://github.com/vhaloo/LocalTranscriberPro/actions/runs/51878958977/job/160393544935) and [macOS and Linux package checks](https://github.com/vhaloo/LocalTranscriberPro/actions/runs/51880373988) passed.

The [build workflow](../.github/workflows/desktop-build.yml) checks the Windows installers and the packaged applications. A [second workflow](../.github/workflows/experimental-package-check.yml) mounts the macOS DMG, checks the ad-hoc signature, extracts both Linux formats and compares the executables. Each native diagnostic suite exercises CPU transcription, paging, the local translation runtime, a local HTTP media import and both bundled voices.

The [release](https://github.com/vhaloo/LocalTranscriberPro/releases/tag/v4.1.0) supplies a signed manifest and checksums. See [experimental platforms](EXPERIMENTAL_DESKTOP_4.1.md) for limitations. Native runner checks cannot validate physical microphones or every GPU and driver.
