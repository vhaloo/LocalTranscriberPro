# Changelog

## 4.1.0

- Detect the spoken language after pauses in Whisper files and imported videos. Keep each passage's confidence, word times, speaker and translation direction. A single language can still be selected or detected per file.
- Decode long audio with bounded buffers, show the latest recognition preview and weight batch progress by source duration. Keep later timestamps separate even if writing an earlier export fails.
- Navigate a review timeline by language and speaker. Jump to matching speech, export one text column or a filtered spreadsheet and optionally replace speaker labels with numbers.
- Seek directly to a saved passage when possible. Re-run the loaded recognizer offline, compare its suggestion before saving and correct individual translations, including the third line.
- Keep existing preferences, history and models. Add tests for mixed recordings, boundaries, playback, translation edits and selective export.

## 4.0.1

- Kept MADLAD 3B on compatible GPUs when the CPU memory budget is tight. Measure free VRAM after loading speech recognition and avoid an unsafe CPU retry if GPU initialization fails.
- Added a searchable command menu, transcript review, bookmarks, speaker-wide renaming per input, history text search and printable offline HTML for a whole session or filtered results.
- Made the source, active model, color key, level meter, reading position and progress easier to see. Added English and French guidance and ten new screenshots.
- Reduced work when live turns arrive in paragraphs or bilingual sessions. Kept speech mappings, earlier selections, pending translations and bookmarks through updates.
- Added an optional known speaker count and bounded speaker scoring. Protected per-file exports during combined review and corrected the timeline for appended links.
- Added mixed-precision CUDA admission for capable GPUs with limited free memory, bounded idle retries and CPU paging for translation alongside a manually selected speech model in automatic or CPU mode.
- Added desktop regression tests and a reproducible rendering benchmark. Windows x64 and CPU installers, macOS Apple Silicon and Linux x86-64 packages use the same release source.

## 3.7.2

- Use one clear starting action per workspace. The transcript toolbar keeps Find, Copy and Export beside a More menu for vocabulary and clearing.
- Append new lines in live translation and the audience display while preserving the position of readers who have scrolled back. Apply the same approach to line-based transcripts.
- Keep file discovery and history indexing off the UI thread. Show older history in pages, and save recovery text only after changes.
- Keep one writer for live recording checkpoints. Preserve text edits during speaker labeling and avoid writing the same final exports twice.
- Preload the cached recognizer on eligible NVIDIA GPUs. Identify speakers by default in conferences, files and video links, with separate preferences for each workspace.

## 3.7.1 — 2026-11-07

- Keep current tuning when a selected workspace or profile is clicked again.
- Show translation destinations on demand and summarize the selected microphone, model and languages in two columns.
- Put exact language codes first, support Enter and Escape in the picker, and restore the setup dialog after closing it.
- Refresh eight English screenshots and validate the gallery and all five download links in CI.

## 3.7.0 — 2026-11-06

- Add a cancellable four-step setup wizard with reviewed application, existing-setting preservation and an explicit microphone level-only test. No capture files, inference or downloads during setup.
- Simplify the task-first sidebar, add direct accuracy/speed/coverage selection and spoken-language controls, and make session tools contextual and expandable.
- Reorganize all preferences into four purpose-based pages with inline explanations, visible help buttons and hover/focus/F1 help; keep fine processor/tuning controls available.
- Follow system display language for new profiles, with French/English support, explicit English fallback and remembered manual choice. Preserve existing explicit preferences and active transcript/audience state when changing UI language.
- Keep manual models, languages and decoding settings across presentation changes and same-task selection. Persist slow reading/voice preferences and allow translation preferences to be saved without a download.
- Cancel widget-owned pending callbacks when rebuilding or closing dialogs, preserving callbacks owned by surviving windows. Strengthen model-deletion reparse guards on older Windows Python runtimes.
- Move native/source/container macOS workflows to macOS 15 after the hosted macOS 14 runner retirement.
- Add pure policy tests, real Tk wizard/settings regressions and Linux virtual-display coverage; refresh bilingual guides and seven genuine Windows screenshots. Retain all prior conversation, voice, media, privacy, model and signed-update functions.

## 3.6.0 — 2026-11-05

- Preview one hardware-selected checkpoint at startup; download/load only on first use or explicit preparation. Task/model navigation no longer launches queued downloads.
- Retain full Whisper large-v3 for default accuracy on small 64-bit computers using isolated int8 CPU paging when physical RAM is insufficient. Keep the lighter Speed profile and explicit CPU/processor choices.
- Share the selected model and paging route between admission, catalogue, summaries and loading. Preserve disk/runtime/language guards and surface OS allocation failures.
- Add per-model cache-only Download, cancellable owned download processes, installed/missing state and scoped Delete actions. Preserve shared components and user transcripts; handle read-only Windows cache attributes without changing ACLs.
- Retry the same Whisper checkpoint on CPU after automatic GPU failure; prevent cascades into other model downloads. Reject cancelled queued work before download and keep explicit offline snapshot preparation network-free.
- Prepare MLX weights before capture and use a local directory for inference; compatibility OpenAI-format fallback never downloads a second format.
- Allow Windows installation below the former 3.5 GB physical-RAM floor, with a clear paging explanation. Retain existing conversation, speech, display, media, privacy, export and signed-update functions.
- Refresh bilingual in-app help, README, hardware/translation guides, screenshots and native release packages.
- Pin the validated translation tokenizer runtime, collect Windows sidecar DLLs and exercise native tokenizer loading in every packaged/installed platform check.

## 3.5.0 — 2026-11-01

- Explicit CPU virtual-memory mode bypasses physical-RAM admission only; requested checkpoints are retained, with runtime/language/disk/integrity checks.
- Cancellable, owned CPU ASR/MT subprocesses use authenticated local JSON/audio pipes without transcript/audio temp files; Windows launcher descendants and parent-exit cleanup are covered.
- Quiet startup update checks, visible version/progress/readiness badge, signed background downloads and opt-out idle Windows installation/relaunch. Offline/current checks have no error or popup; active work, visible dialogs and private text defer automatic installation.
- Installer reuse requires actual-byte hash verification; final bytes and installation/temp free space are checked again before closing the app. Custom installation folder and CPU-only flavor are preserved.
- Bilingual help, settings migration, current screenshots/documentation and native worker checks for all desktop packages. All 3.4 functions retained; macOS/Linux remain experimental.

## 3.4.0 — 2026-10-30

- Replace the stacked dashboard with task-first navigation, compact source controls, a larger transcript, separate settings tabs and contextual empty-state guidance.
- Prioritize full local OpenAI Whisper large-v3 in the default accuracy profile when admitted; keep speed, maximum coverage and all manual model choices. Migrate the old live default once without overriding explicit checkpoint choices.
- Add bounded literal transcript search, logical Arabic fallback and keyboard navigation. Preserve current search position across refreshes and keep all hints out of exports.
- Keep microphone monitoring exclusive to microphone tasks; show loaded engine/model status accurately; preserve conversation and audience state when rebuilding the interface language.
- Avoid entering an unused PyTorch MPS allocator during CPU/MLX model cleanup, fixing a native macOS startup crash found by cross-platform validation.
- Retain per-line speech, all conversation/revision/privacy/media/export functions, bundled French/English voices and signed updates.
- Add real Tk workspace regression coverage on compact screens and Linux CI; retry transient macOS disk-image creation failures before rejecting the build.
- Refresh guides, full language inventory, screenshots and native release evidence for all five distribution assets.

## 3.3.1 — 2026-10-21

- Add a synchronized **Click a line to speak** checkbox in the main transcript and independent audience display, available in every task and on by default for Universal live translation. Live and other-task preferences persist independently.
- Read each clicked original, translation or third-language utterance using its logical Unicode and actual language. Prepared local voices take priority; existing system fallback, optional missing-voice prompts, slow reading and stop remain available.
- Keep drag/word/paragraph selection and scrolling silent; ignore confidence/decorative rows and clicks below the last line. Read soft-wrapped and multiline utterances correctly. A new click replaces pending playback while retaining ownership of a paused microphone.
- Keep ordinary transcript editing available when the checkbox is off. Preserve the full replacement text after editing a timestamped line, retain languages in paragraph layouts and persist recognition language on imported segments.
- Refresh French/English help, public screenshots, documentation, native packages and installation verification. All previous functions remain available.
- Fix installer hardware-summary formatting on Inno Setup 6.7, exercise the real initialization before packaging, and install/test both Windows packages in native CI before delivery.

## 3.3.0

- Add final-priority provisional live recognition and a measured captured-audio backlog.
- Apply language changes between turns; expose detection candidates and preserve prior routing.
- Add logical-Unicode paired edits, per-turn source replay, selective retranslation and revision history.
- Add a movable, language-filtered audience window and typed translated/spoken replies.
- Add explicit offline preparation and private sessions with password-encrypted transcript files.
- Add optional pinned MADLAD 7B translation, opt-in context and a destination-specific glossary.
- Preserve corrections across worker snapshots; reject stale asynchronous retranslations.
- Separate recording orchestration, add one bounded engine restart and account for Windows commit headroom.
- Keep transcript visible while settings scroll; load Qwen word alignment only when needed.
- Add independent Ed25519 update-manifest verification and a lighter Windows CPU package.
- Expand reproducible held-out language diagnostics; refresh documentation and real screenshots.

## 3.2.0 — 2026-10-17

- Added visible installation budgets, a storage/folders panel with actual selectable paths, background file sizes/free space and copy/open actions. Documented minimum, universal and full-catalogue budgets, recording growth and every per-OS storage location. The Windows installer shows the budgets and checks 12 GB free on the chosen installation drive.
- Reworked online media import for supported sites/direct HTTP(S), isolated cancellable workers, bounded download sizes, retry/fallback formats, real audio decoding validation, compressed intermediate media and owned-job cleanup. Kept the previous YouTube entry point compatible.
- Updated bundled yt-dlp/EJS and added optional independent official nightly engine updates with strict repository/size/SHA-256 checks and fallback to the included engine. Added explicit Netscape-cookie exports via temporary copies, actionable errors, local-file fallback and technical diagnostics that exclude URLs, cookies and conversations.
- Fixed absent/invalid console streams in windowed packages before model imports, preventing checkpoint progress bars from forcing Qwen into a weaker fallback. Added a regression using the actual progress-bar library.
- Expanded French/English hover/keyboard help for conversation languages, reading, confidence, overlapping speech, recordings, updates, video import and storage. Made the header responsive and option panels resizable/scrollable; tooltips close with hidden/destroyed controls.
- Retained existing models, languages, offline inference, voices, universal conversation, exports, history/recovery, microphone tools and application updates. Updated current screenshots and version-aware documentation gates; retained historical language measurements without inventing new reliability scores.
- Added real-worker HTTP/cancellation/cleanup tests, engine-integrity tests and bounded storage tests. Native package validation now exercises isolated media import and offline recognition together.

## 3.1.0 — 2026-10-08

- Source maintenance, 2026-10-13: removed unused 0.x/1.x implementation copies, obsolete installer/build helpers and the old preview; retained current native packaging, the launcher and Git archive history. Documented local build artifact retention. Installed application code is unchanged.
- Published experimental Apple Silicon macOS DMG and Linux x86-64 AppImage/portable archive, with native CPU/voice checks, checksums and explicit installation/GPU limitations. Windows remains the validated stable package.
- Embedded complete language lists in README: 1,672 Omnilingual language/script/variety entries, Whisper/Qwen/Parakeet coverage, 452 translation tokens and 47 local voices. Added sourced aggregate CER percentages for 35 small diagnostic groups; unmeasured semantic reliability remains explicit. CI/builds reject stale generated inventories.
- Added offline Universal live translation with searchable destinations, automatic two-language reversal, manual pairs and an optional third language.
- Added Omnilingual CTC 1B v2 (1,600+ recognition languages) and pinned GlotLID v3 text language identification; universal Auto selects it on compatible hardware, with Whisper fallback. General quality Auto and every previous recognizer remain available.
- Added pinned MADLAD-400 3B int8 translation with 452 language tokens/variants, GPU admission after recognition allocation and local CPU fallback.
- Added original/translated/third-language colours, logical RTL preservation, large reading view on one monitor, adjustable font, actual capture/processing/queue indicators and silence-aware turn segmentation.
- Added local speech playback for selected lines, slow voice, stop/replay, installed system voice selection, 47 on-demand voice choices and bundled French/English voices. MMS download prompts identify their noncommercial licence.
- Added optional uncalibrated confidence indices and explicit unavailable/uncertain states; annotations are kept out of editable/exported transcript text.
- Added optional experimental two-source separation; retained ordinary conference speaker labels and bounded long-session clustering.
- Preserved file/video batches, online videos, dictation, vocabulary, history, recovery, progressive recording checkpoints, cancellation and TXT/SRT/VTT/CSV/JSON exports. Bilingual exports retain original and translations.
- Kept startup update proposals and verified Windows download/install/relaunch; added version/documentation/screenshot release gates so public instructions must follow each update.
- Rewrote README and multilingual help, added real demonstration screenshots, documented Canadian language priorities and published small held-out diagnostics with weaknesses rather than blanket language guarantees.

## 3.0.0 — 2026-10-07

- Added pinned Qwen3-ASR 1.7B/0.6B with local forced alignment and Parakeet TDT 0.6B v3 int8 ONNX; retained all Whisper engines and translation.
- Added Accuracy/Speed profiles, feature-aware fallback, free-memory guards and real PyTorch CUDA probing.
- Ranked models by estimated multilingual accuracy, with separate relative accuracy/speed scores and explicit English-only coverage.
- Added startup/manual official release checks, opt-in installation, HTTPS host validation, exact size/SHA-256 verification, cancellation and Windows relaunch.
- Made Windows upgrades wait for the retiring process to exit before checking the app mutex or replacing files.
- Serialized inference/model replacement and routed worker events through the main UI queue.
- Bounded file decoding and speaker extraction; replaced unlimited recording buffers with a progressively flushed WAV spool.
- Preserved captured backlog on failure, added safe cancellation/closing and continued batches after individual corrupt files.
- Made editor corrections propagate to every export, added vocabulary/context and keyboard shortcuts, and preserved session history/settings migration.
- Added atomic settings/export/checkpoint writes, CSV formula escaping, contiguous subtitle indexes and rotating logs.
- Updated packaging for all local engines and maintained per-user Windows upgrade identity.

## 2.2.0

- Added conservative model admission based on total/free RAM, total/free VRAM, disk space, architecture and proven CPU/GPU runtimes.
- Added a complete model-requirements selector: unsafe choices remain visible but are greyed out, disabled and explained.
- Added a second runtime guard that rechecks resources and safely falls back before allocating a model.
- Added a responsive bilingual splash screen with real startup stages and duplicate-launch protection.
- Added explicit status messages for first downloads, cached preparation, engine startup and safe retry.
- Bundled a platform-specific FFmpeg binary so online-video extraction works on a clean computer.
- Added a bilingual Windows installer preflight showing detected RAM, storage and bundled prerequisites.
- Added startup and model-change preloading so the selected engine is normally armed before Record is pressed.
- Added a persistent History view that indexes earlier exports and keeps every completed session reviewable.
- Added progressive recording saves plus a human-readable history log inside the user's Transcriptions folder.
- Added readable block/line layouts with optional start times and per-block durations.
- Made Simple mode apply the highest stable model, beam search and task-specific settings automatically.
- Added a full-window initialization state as a safety fallback when a model is not already armed.
- Enlarged the transcript editor and made the active Stop Recording button unmistakable.

## 2.1.0

- Reimagined Simple mode as a playful two-step home screen with four large, rounded task choices.
- Added approachable Best, Faster and Small PC quality profiles without hiding the full model catalogue in Advanced mode.
- Added a permanent tape-recorder-style microphone display with live waveform, level bar, analog VU needle and peak dB reading.
- Added explicit confirmation when the operating-system microphone is selected automatically, plus a level-only privacy notice.
- Added contextual hover explanations throughout Simple and Advanced modes.
- Kept every 2.0 workflow and professional setting available in the compact Advanced view.

## 2.0.0

- Rebuilt the interface around Simple and Advanced modes.
- Added guided File, Conference, Endless Dictation and Online Video workflows.
- Added operating-system language detection and complete French/English UI switching.
- Replaced the legacy OpenAI Whisper-only engine with adaptive faster-whisper/CTranslate2, MLX and PyTorch fallback backends.
- Added every official Whisper checkpoint, with `large-v3` as the maximum-accuracy default and `large-v3-turbo` as the fast large option.
- Added truthful hardware diagnostics and safe largest-model selection down to 4 GB CPU machines.
- Added learned time-to-completion estimates.
- Preserved recording, batch, drag-and-drop, YouTube, translation, cleanup, speaker labels, model management, subtitles, autosave and recovery.
- Added VTT export alongside TXT, SRT, JSON and CSV.
- Removed global TLS-verification bypass and constrained model deletion and online URLs.
- Added Windows, macOS and Linux package workflows with release checksums.

## 1.1

The original application is preserved at `archive-v1.1-before-v2.0`.
