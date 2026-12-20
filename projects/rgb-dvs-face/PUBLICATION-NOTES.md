# Publication checks and remaining work

Prepared 2026-12-21 without opening COM5, SSH, cameras, or a research server. The previous board sessions had already been stopped and synced. Power removal is the user's action.

The public copy differs from the working snapshot in these intentional ways:

1. The PowerShell Python executable default is portable (`python` rather than an account-specific cached interpreter).
2. The calibration GUI imports Tk only when its interactive `run` function is called, allowing its numerical fitter to be checked headlessly.
3. A public synthetic overlay check replaces the need to redistribute private face samples for topology/line-continuity verification.
4. Reviewer/reproduction/dependency guides, model and source hashes, an explicit decoder ABI check, a native helper build script, and exclusion rules were added.
5. Original historical GPU/board-only and calibration notes are retained as dated experiment records. The final choice and current limitations in the top-level guides take precedence over older statements such as 'currently running'.

Eight camera-free Python checks passed in WSL Python 3.14.4: calibration/burst guards, event clusters, regional activity, independent analysis worker, transport, HDMI layout, official WFLW topology, and synthetic multi-depth stereo. Native C ROI boundary checks, native-vs-NumPy exact rendering, two-worker ordered native DVS preparation, and independent RGB subprocess checks also passed on the WSL host. These host-only measurements are not new board performance figures. The actual final inference environment remains the recorded Windows Python 3.12.16 environment.

Prior accuracy/performance records are not rerun or silently relabeled as new results. No personal photo or video is included. Published aggregate metrics keep their scope and caveats. A fresh-board end-to-end reproduction remains blocked by the exact extended DVS decoder source/runtime dependency and matching vendor kernel/runtime preparation; see `DEPENDENCIES.md`.

The source inventory excludes generated native executables/libraries, all private samples, models, caches, encrypted recovery files and credentials. Running the public checks may generate temporary synthetic artifacts inside the project; they are cleaned after each check.
