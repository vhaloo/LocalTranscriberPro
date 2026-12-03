# Validation 3.7.2

The eight English screenshots show the actual desktop UI on an isolated Linux display, using sample conversations and hardware profiles. The low-memory model catalogue uses a simulated 4 GiB profile. Public paths are written with environment variables.

## Workspace and long sessions

- The workspace check exercises all five modes at 1320×990 and 1024×768. It also checks literal search, right-to-left text, reading view, and preservation of a conversation when changing the interface language.
- The live check scrolls back in both the transcript and audience windows, selects text, appends a turn, and verifies that both windows retain their reading positions and the selection remains intact. A correction to an earlier turn still redraws that text.
- In a controlled Windows Tk fixture, applying 32 new turns to an 800-turn conversation took 0.16 seconds, down from 1.86 seconds before this change. This measures updating the transcript widget with fixture data. Recognition and translation inference are outside that timing.
- Recording checkpoints and editor recovery have separate files and writers. The tests cover unchanged recovery text, explicit corrections, local speaker labels, and confidential capture.

## Packages

The [3.7.2 release](https://github.com/vhaloo/LocalTranscriberPro/releases/tag/v3.7.2) lists the exact builds, checksums and verification reports. The desktop workflow builds both Windows variants, macOS Apple Silicon and Linux x86-64 from the same source. Native checks exercise each frozen runtime, install both Windows packages, and verify the mounted macOS image and extracted Linux packages before publication.

Physical macOS and Linux installations, microphone configurations and GPU/display combinations remain experimental. See the [platform guide](EXPERIMENTAL_DESKTOP_3.7.md) and the [previous release validation](https://github.com/vhaloo/LocalTranscriberPro/blob/v3.7.1/docs/VALIDATION_3.7.md).
