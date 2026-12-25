# Relay

Relay is a local coding assistant. It can review or edit up to 20 existing files together. For trusted projects it can build a temporary copy, run tests and use failures to repair a draft. You approve the initial patch. Optionally, you can let Relay correct a changed line if a post-launch check or project verification command fails. Three LangGraph agents share a read-only MCP server and a searchable document library. The command-line server defaults to [127.0.0.1:8765](http://127.0.0.1:8765/). No frontend build or cloud account is required.

## Video tutorial

Watch Relay fix a JavaScript bug that slipped past the original test. The walkthrough covers macOS setup, automatic repairs, reviewing the diff and verifying an Android app on an emulator.

https://github.com/user-attachments/assets/229ee5b4-b535-4ee3-b26d-aa84c5e85536

[Download the video](https://github.com/muhammadfirdous/relay/raw/refs/heads/main/docs/tutorial/Relay-Tutorial.mp4) · 2 min 48 sec · 1080p · English narration and captions

<details>
<summary>Follow along with the JavaScript example</summary>

Create a folder named `names` next to the `relay` folder. Add these four files to `names`. The original function trims the ends but leaves repeated spaces between words.

**`package.json`**

```json
{"type":"module"}
```

**`logic.js`**

```js
export function cleanName(name) {
  return name.trim();
}
```

**`test.js`**

```js
import {cleanName} from './logic.js';
if (cleanName('  Alex ') !== 'Alex') throw new Error('Expected Alex');
```

**`verify.js`**

```js
import {cleanName} from './logic.js';
if (cleanName(' Kim   Li ') !== 'Kim Li') throw new Error('Expected Kim Li');
```

Install Node.js and [set up a local model](#local-model). From the Relay folder with your virtual environment active, run `python -m relay --repo ../names --open`.

1. In **Settings → Configure commands**, enter `node test.js` for the original and draft, and `node verify.js` for verification after Apply. Only enable commands for code you trust.
2. Choose **Edit files → AI edit**, select `logic.js` and ask “Update cleanName to replace any run of whitespace inside the name with a single space. Keep trimming both ends.”
3. Choose **Preview changes**. Inspect **Checks** and **Changes**, then select **Apply & verify** if the diff looks right. Generated cases and repair attempts can vary. The final result should be `Kim Li` with one space.

</details>

## Quick start

[Set up Relay](#installation) with Python 3.12. Start the guided examples with `python -m relay --open`. For AI edits, [install a local model](#local-model) or [configure an endpoint](#optional-chat-endpoint). No model weights, credentials or task history are included.

On macOS, double-click **Start Relay.command** after setup to open the [example workspace](http://127.0.0.1:8775/). Open **Settings → Coding model** to check the active model.

## Try the example project

1. Open **Retry failed webhooks**. Click **Delivery guidelines.pdf** to see page 1, then **Checks** to inspect the four unit tests and two Python syntax checks. The example changes a disposable copy of the Dispatch API.
2. Choose **New task** or press **⌘ K**. For a model-generated change, try “In dispatch/events.py, raise TypeError when the event name is not a string. Keep the current return value.” You can choose a file or let the planner decide.
3. Inspect the diff. Click an agent's name to inspect the MCP calls. A follow-up can revise a proposal or target another file using the paperclip.
4. Choose **Export patch** for a unified diff, or **Apply changes** to write the displayed proposal. **Undo changes** restores the saved originals if the files still match. A newer edit on disk blocks both operations.
5. Open **Knowledge base** to add a trusted PDF with a text layer, Markdown document or UTF-8 text file. Search for a distinctive phrase before relying on it in a request.

The three guided examples use fixed edits and actual tests. AI tasks use a model. For an exact replacement across files, you can work without a model. A generated patch can still be wrong even when the model approves it. Inspect the diff and run the affected project's tests before committing.

## Edit multiple files

1. Choose **Edit files** in the toolbar or sidebar. To carry a review selection into an edit, choose **Edit selected files** in the report. Relay reads the current files from disk.
2. Search for and select 1–20 existing files. Include any tests that need to change. The limits are 80,000 bytes per file and 120,000 bytes total. **AI edit** also limits each input to 10,000 characters and must fit the configured model's context window.
3. Choose **AI edit** for coordinated code changes or **Replace text** for a literal, case-sensitive replacement. Replace text works locally without a model. It changes every matching occurrence, including comments and strings, and skips files with no matches.
4. Choose **Preview changes**. Inspect each file in **Changes** and read **Checks**. You can export the combined patch or choose **Edit request** to start a new proposal from disk. An unapplied preview is kept in history.
5. Choose **Apply changes** and confirm the file list to write all proposed changes together. **Undo changes** restores the batch. If a selected file changed on disk, Relay blocks the operation to protect that work. If a write fails after earlier files were replaced, Relay attempts to restore those files.

In **AI edit**, give one instruction that applies to every selected file, or put each file's instructions on a separate line. Start the line with its filename or exact project-relative path followed by a colon. Use full relative paths if names repeat. For example, with the RectangleApp calculator and its unit test selected, try the following request.

```text
RectangleCalculator.java: Add a public double semiPerimeter() method that returns width + height.
RectangleCalculatorTest.java: In decimalsForBothDimensions, assert that r.semiPerimeter() is 5.1 with tolerance 1e-12. Keep the existing assertions.
```

Relay reads the selection over MCP. The model processes one file at a time with the shared instructions, matching document excerpts and a limited excerpt of earlier changes. It must produce a valid edit for every selected target before Relay offers a patch. For a rename such as `calculateButton` to `computeButton`, use **Replace text** and select the layout, activity and UI test together.

Both modes run static checks across the selection. AI edit also asks the model to review the proposed diff. Failed checks block approval. With **Project tests** enabled, both modes must also pass the configured build and tests before you can apply the proposal.

## Automatic tests and repair

Open **Settings → Project tests** to see the detected test suite. Enable it only for a trusted project on your computer. Relay remembers the setting for that project. You can turn it off in the same place. It is off by default for new repositories. The guided examples have their own fixed test runner.

**What to expect**

1. Submit an AI request from **New task** or **Edit files**. Open **Checks** to watch the run. Relay first tests an unchanged copy. A failing original build, missing tests or missing dependencies stops approval. Check the failure details before starting a new preview.
2. Relay runs the draft in another temporary directory. The working tree stays unchanged. The original unit tests also run against the proposed application code when the draft edits test files. Skipping or removing previously discovered unit tests blocks approval.
3. For a failed AI draft, the developer receives the diagnostics and the relevant edited lines. It can try two targeted corrections, one replacement at a time, in selected application files. The repair step cannot edit the tests or choose a command. Relay repeats static checks and project tests, then reviews the repaired patch. A repeated draft or persistent failure blocks Apply. **Replace text** preserves your exact replacement and reports failures without asking the model to rewrite it.
4. **Checks** shows the baseline, each attempt, diagnostics and the automatic corrections. **Changes** compares the final draft with your actual files. Approving the diff writes the proposed files and starts any post-Apply checks you configured. Automatic repair can save a further correction after those checks pass. Relay verifies the tested source, test inputs and proposed changes again before writing. If they differ, create a fresh preview. **Undo changes** restores the previous versions when the edited files still match. Projects with testing enabled require a fresh tested preview for proposals made before enabling it.

**Supported suites**

| Project | What Relay runs | Requirements |
| --- | --- | --- |
| Android with an `app` module | `:app:testDebugUnitTest`, `:app:assembleDebug` and `:app:assembleDebugAndroidTest` | Build the trusted project once locally to populate the Gradle wrapper and dependency caches. On this Mac Relay uses the Android Studio JDK and SDK by default. Elsewhere set `JAVA_HOME` and `ANDROID_HOME`. |
| Python with `tests/` or top-level `test*.py` files | Standard library `unittest` discovery in `tests/` if present, otherwise the project root | Self-contained Python sources and tests that work without third-party packages or data fixtures. |

The Gradle runner uses offline dependency resolution and a private copy of the local Gradle cache. Allow enough free space for that cache. It uses the source sets in `app/src`, standard Gradle files, the version catalog and wrapper properties. Custom build layouts or extra modules may require a different setup. Python uses isolated mode with site packages disabled. Testable inputs are limited to 3,000 files and 40 MB. Each Gradle run has a 180-second timeout and each Python run has 30 seconds.

### Generated edge cases

Enable **Python unittest** or **Project commands** in a trusted workspace, then make an AI edit. Describe the behavior for boundary inputs in your request. For example, ask Relay to clamp negative values to zero and preserve all other numbers. No extra model or account is needed.

Open **Checks → Generated edge cases** under a draft or repair. Expand a run to see each input, expected return value, actual result or error. Failed cases expand automatically. **Download cases** saves JSON with the function names, arguments, expected values and any input preservation checks. Relay also keeps these cases in task history. It does not add test files to your repository.

Relay asks the configured model for up to five examples per eligible edited function. It uses the request and original source. It then asks the same model to predict results from the signature, request and inputs alone. Conflicting or malformed examples are excluded. These two predictions can agree and still be wrong. Check the expected values before approving. If generation yields no usable examples, Relay reports this and relies on your project tests. It never replaces project tests with generated cases.

A fixed local Python or Node.js driver calls the function using JSON data in a temporary folder. A mismatch may trigger a replacement of the selected small function. Relay runs your project tests and the same generated cases again. Unresolved failures block approval. The cases are part of the tested preview and also run against any automatic correction after Apply.

This feature targets small, self-contained modules with one synchronous Python function or one JavaScript ES module function declared with `export function`. Use one to six positional parameters, JSON scalars or short flat arrays, and no external dependencies or side effects. Python tuples are compared as arrays. The driver can check for input mutation and reuse of an input list when your request specifies those constraints. It has a five-second limit per function. JavaScript requires Node.js. The detection is heuristic and the temporary folder is not a sandbox. Only enable tests for code you trust. Exact replacements, reviews, Android emulator flows and unsupported modules keep their existing checks.

### Run Android tests on an emulator

1. Create a test virtual device in Android Studio’s **Device Manager** if you need one. Keep personal data off this device. Relay lists installed Android virtual devices and running local emulators. It ignores physical phones.
2. In Relay’s **Settings**, enable Android **Project tests**. Choose **Set up emulator** or **Configure emulator**. Select a virtual device and either the full instrumentation suite or one test class. Enable **Start automatically if stopped** and choose **Save**. Relay remembers the choice per project. Existing manual configurations keep their previous behavior until you enable automatic startup.
3. Preview an edit. Relay reuses a running device, waits for a boot in progress or starts the selected device with the Android SDK emulator. It waits up to three minutes for Android to finish booting and the package manager to respond. **Checks** shows the startup outcome and the emulator serial number. Opening Settings, saving preferences and reviewing files never starts a device.
4. Once each build and its unit tests pass, Relay installs temporary copies of the app and its test APK, runs AndroidJUnitRunner, and removes both packages. It repeats these steps for the original project, the draft and each repair on the same device. Keep the emulator available during testing. Relay leaves it open for later previews, even if you cancel a task.
5. Expand **Emulator** in **Checks** to see the test names. A failed assertion can trigger a targeted AI repair. A failed boot, missing or incomplete tests, a disconnected device or cleanup errors block approval. If a draft changes instrumentation tests, Relay also runs the original tests against the proposed application code. Start a fresh preview after changing the selected device or suite.

Automatic startup requires the Android SDK Emulator package and a local graphical session with hardware acceleration. If startup fails, check the device in Android Studio and retry. When multiple copies of the same virtual device are running, keep one open. Relay never wipes a device, switches to a different profile or unlocks a screen. To use an externally managed emulator, start it first and turn off **Start automatically if stopped**.

Relay requires the SDK platform tools, Build Tools with `aapt`, a standard single debug APK and test APK from `:app`, and `androidx.test.runner.AndroidJUnitRunner`. Instrumentation has a separate 180-second timeout. A unique application ID keeps the temporary app separate from an existing install and its data. Tests that assert a fixed package name may fail under this ID. For RectangleApp, choose `RectangleActivityTest` to exercise the three calculator UI tests. The template `ExampleInstrumentedTest` checks only the original package name.

### Install and launch the approved app

1. Under **Settings → Configure emulator**, select **Install and launch after Apply** and save. This preference is per project and starts off. It works with or without automatic startup.
2. Preview the change. Relay still runs the tests with temporary package names. If an older preview lacks the tested app ID, choose **New preview** to run it again.
3. Review the diff and choose **Apply & launch**. Check the normal debug application ID, virtual device and files in the confirmation. Relay verifies the tested inputs, writes the approved files, then builds `:app:assembleDebug` in a fresh temporary folder. It checks the inputs again before installation.
4. **Checks** shows build, installation and launch progress. Relay uses the selected emulator only and confirms that Android reports the app in the foreground. The normal app stays installed after success.

The app needs a single, launchable, debuggable APK and a local debug signing key. Build once in Android Studio if `~/.android/debug.keystore` is missing. The installer uses the existing key in `ANDROID_USER_HOME` when set. A compatible update preserves the app's data. Relay refuses to replace a non-debuggable app and never uninstalls an existing app to resolve a signing conflict.

If deployment fails, the source changes remain applied. Resolve the issue and choose **Retry deployment** under **Checks** to rebuild and launch again. An enabled repair can still run if verification finds an incorrect result. If the source, tests, emulator or test suite changed, create a fresh preview. **Undo changes** restores files only. It leaves the emulator and its installed app as they are.

### Verify the app after launch

In **Settings → Configure emulator**, enable **Install and launch after Apply** and **Verify after launch**. Enter one ordered sequence for this project. Review the test data and actions before saving. Relay shows them again in the approval dialog.

Use **Add step** for up to 16 actions. Supply an Android resource ID such as `computeButton`, without the package or `:id/` prefix. Finish with **Check text** or **Check visibility**.

| Action | What Relay checks |
| --- | --- |
| Enter text | Taps an empty, enabled Android EditText, checks focus, types up to 64 simple characters and verifies the field value. Use ASCII letters, digits, spaces and `.,+:_/-`. |
| Tap | Taps the center of a unique, enabled, clickable view in the app. |
| Check text | Compares the exact text, including line breaks. Leave the value blank to expect an empty view. For a plain, unlocalized label use `@string/name` from the applied `app/src/main/res/values/strings.xml`. |
| Check visibility | Looks for the view in Android's active UI hierarchy with visible bounds. This checks presence, not pixel rendering. |

**Example for RectangleApp**

1. Check text on `computeButton` against `@string/calculate`. This follows the approved label when the string changes.
2. Enter `4.5` in `widthInput` and `6` in `heightInput` as two steps.
3. Check that `resultText` is empty before tapping `computeButton`.
4. Check `resultText` against the four lines below, then check visibility of `diagram`.

```text
Area: 27
Perimeter: 21
Semiperimeter: 10.5
Diagonal: 7.5
```

After **Apply & launch**, the approved debug build opens on the selected emulator. Relay checks the package and runs the saved steps automatically. **Checks** shows progress and the first failing step. To rerun the current approved build, choose **Rebuild & verify** on its applied task. After a failed check, correct the issue and choose **Retry deployment**. Both actions validate the project fingerprint again. Only a task approved with automatic repair enabled can save a new correction. Changes to source or tests require a new preview.

**Scope and limits.** Use a trusted, dedicated emulator and non-sensitive test data. These actions run against the installed debug app and can affect real data or services connected to it. Keep the emulator available and avoid tapping during the check. Relay saves configured values and step results in local project history. It discards the raw UI hierarchy. It uses ID-based Android UI Automator queries, checks window focus, refuses password fields and stops on ambiguous controls or lost focus. A lookup may try up to three times. Relay sends each tap once per run. The sequence has a two-minute time limit. The check covers the configured behavior only. Adjust expected values when behavior changes. Custom surfaces without accessible Android view IDs need separate instrumentation coverage.

### Automatically repair failed verification

For Android, open **Settings → Configure emulator**, set up the post-launch steps above and select **Automatically repair failed verification**. Save before making a new AI edit. The approval dialog shows the automatic repair setting. **Replace text** preserves the exact replacement even when verification fails.

When the app displays the wrong text or a visibility check fails, Relay sends the failed step, configured inputs, expected result and relevant source lines to the coding model. It can try twice. Each candidate can replace one line that the AI edit changed in an application file. Relay keeps the saved expectations fixed. A lost connection, a locked screen or a change to the tested files stops the run.

Relay reviews the proposed correction, reruns the Gradle and emulator suites on copies, installs the candidate and replays the same checks. It saves a correction to the source only after all checks pass and the project still matches. **Checks** shows the failure, repair attempts and diff. **Undo changes** restores the pre-edit sources if they still match. If neither attempt passes, the initially approved source stays in place. If a rejected Android candidate was installed, Relay attempts to reinstall the initially approved build and reports a failed restore. An app reinstall does not undo side effects of UI actions.

### Use project commands for other languages

Open a trusted repository and choose **Settings → Configure commands**. Supply two commands, turn on **Automatically repair failed verification** if desired, then choose **Enable commands**. This replaces the active test plan for this repository. Use **Apply & verify** on a new AI edit.

| Example project | Test the original project and draft | Verify after Apply |
| --- | --- | --- |
| Python library | `python3 test.py` | `python3 verify.py` |
| JavaScript module | `node test.js` | `node verify.js` |
| Compiled library with Make targets | `make test` | `make verify` |

Use commands that exist in your project. The first command checks the baseline and draft. The second should exercise a behavior that matters to you, such as a fractional input or a boundary condition. Return exit code 0 for success and a nonzero exit with a clear message for failure. Relay counts command outcomes. It cannot infer how many individual tests ran inside a script. If a repair is needed, both commands must pass on the candidate before Relay saves it.

Each invocation runs from a fresh temporary copy with a minimal environment, a temporary home and a 120-second limit. Include any build steps in each relevant command. Use an installed executable on PATH and arguments. Put multi-step operations in a trusted project script or Make target. Shell pipelines and inline evaluation are unsupported. Install the toolchain and dependencies yourself before enabling the plan. Dependency directories such as `node_modules`, hidden paths, build outputs and files outside the supported source and manifest list are omitted. Projects that require these in the copy need a self-contained test setup. Keep checks in conventional test files or name their scripts directly in the commands so Relay can identify and exclude them from repairs.

**Trust and privacy**

Temporary directories keep ordinary test outputs out of your working tree. They do not provide a security sandbox. Project scripts, tests and generated code execute with your local account's permissions and may access other files or the network. Use only trusted repositories and models. Relay supplies a minimal subprocess environment and uses the built-in suites or the commands you specified. Review tasks never run the project. Failure excerpts and repair diffs are saved in local history. If you configure an external model, failure details and selected source excerpts may be shared with it for repair. Passing tests only cover behavior exercised by those tests. Review the diff before approving.

## Review multiple files

1. Choose **Review files** in the sidebar. In a narrow window, open the sidebar from the upper left. You can also reach it from **New task**.
2. Search by folder, filename or extension and check the files to include. **Select matches** adds the visible matches and keeps earlier selections. Use **Clear** to start over. You can review 1–20 files with at most 80,000 bytes per file and 120,000 bytes combined.
3. Optionally describe a focus, such as “Compare field IDs and error messages between the activity and its layout.” Choose **Run review**. Only the files you select and matching knowledge base excerpts supply review context.
4. Read the report. Click a file or a finding to inspect the saved version. Expand **Model coverage** to see each group. **Dismiss** records your reason alongside the original finding. **Reopen** returns it to the list of open findings. **Export report** downloads Markdown. **Review again** starts a new selection using the current versions on disk.

Relay reads each selected file through MCP. It sends the entire selection in one model call when it fits. Larger selections are reviewed in groups, splitting large files into consecutive sections. A final pass compares excerpts ranked by shared identifiers across all files when several groups were needed. The local model processes the passes sequentially. Each pass can return up to two model findings. Relay requires the quoted text to identify a unique line in the selected source. Check each suggestion yourself. A source match does not prove a defect. Incomplete passes and discarded citations are shown in the report.

Separate checks look for merge markers, validate Python syntax, compare simple positional calls with directly imported Python functions, and parse XML without DTDs. For Android, select the activity, its layout and default string resources together. Relay compares direct view lookups against a simple layout selected by `setContentView` and checks string references within the same source set. Dynamic views, included layouts, resource variants and dependencies may need manual inspection.

Reviews are read-only and store source snapshots in the local task history. They do not generate patches, run project code, build the app or execute its tests. If you configure an external model, the selected source, focus and matching document excerpts are shared with that endpoint.

## Work on a different repository

Run the launcher from this directory with an absolute path. A separate port lets you keep the sample open.

```sh
./"Start Relay.command" --repo "/absolute/path/to/my-project" --port 8767
```

Use a trusted, version-controlled working copy. **Apply changes** edits it directly. Relay never pushes commits. Only enable project execution if you trust the code. Data is isolated per repository path. The sample project and its documents are only seeded in the default workspace.

## Installation

Use Python 3.12 with SQLite FTS5. From the repository root on macOS or Linux, create a virtual environment.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m relay --open
```

This starts the guided examples. Stop the process with Control-C before changing model settings. Choose either inference option below to enable AI requests. Replace text is available without a model.

### Local model

The optional native package may require a C++ compiler and CMake. The download command fetches the pinned [Qwen2.5 Coder 7B Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct-GGUF/blob/13fb94bfda8c8cf22497dc57b78f391a9acb426a/qwen2.5-coder-7b-instruct-q4_k_m.gguf) from Qwen and verifies its SHA-256 digest before installation. Allow 4.69 GB for this model plus space for the Python environment. Rerun the download command to resume an interrupted transfer.

```sh
python -m pip install -r requirements-local.txt
python -m relay.download
python -m relay --open
```

Relay loads the model on the first AI task. It uses CPU inference, a 6,144-token context and Qwen ChatML. Model selection happens at server startup. Restart the server after installing new weights.

- Relay searches `$RELAY_MODELS`, which defaults to the `models` folder under `$RELAY_DATA` or `.relay`. Relay prefers 7B and falls back to [1.5B](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF) if only the smaller model is installed.
- For a smaller download, use `python -m relay.download --model 1.5b`. This keeps the two files separate. An explicit `RELAY_GGUF` path overrides local discovery. With the default model directory, run the following to start the smaller model on a separate port.

```sh
RELAY_GGUF="$PWD/.relay/models/qwen.gguf" python -m relay --open --port 8780
```

Keep the model directory private. Local weights are large and are excluded from the source archive.

### Optional chat endpoint

You can instead point Relay at an OpenAI-compatible endpoint that accepts JSON mode. The endpoint takes precedence over local inference. For example, if a local server already serves a suitable model on port 8080, run the following after replacing the model name.

```sh
export RELAY_BASE_URL="http://127.0.0.1:8080/v1"
export RELAY_MODEL="your-served-model-name"
python -m relay --open
```

If required, supply `RELAY_API_KEY` through the process environment. Relay sends the request, relevant paths and snippets, selected source text, proposed changes and retrieved passages to the configured endpoint. Only use a provider authorized to process that material. Keep private keys and real company information out of the source archive.

## Architecture

```text
Browser → FastAPI → LangGraph
                    Planner → Developer → Reviewer → optional project tests → human decision
                                  ↑                           │
                                  └──── up to two repairs ────┘

Agents → MCP client → stdio → FastMCP → project files + SQLite FTS5
Apply or undo → compare saved version → replace selected files
After Apply → Android launch and UI checks or project verification command
Failed verification with repair enabled → review → rerun tests and checks → save passing correction
```

| Component | Responsibility |
| --- | --- |
| `relay/agents.py` | Ranks context, selects a target, requests an edit and routes one failed review back to the developer. |
| `relay/project_tests.py` | Detects supported suites, copies inputs, runs bounded local commands and verifies the tested file versions. |
| `relay/emulator.py` | Discovers Android emulators, validates temporary APKs, runs instrumentation, collects assertions and removes the test installation. |
| `relay/interaction.py` | Validates configured actions, reads Android view IDs, checks focus, enters data, taps and verifies results. |
| `relay/deployment.py` | Rebuilds approved inputs, validates the APK, installs the app and verifies foreground launch. |
| `relay/startup.py` | Lists installed Android virtual devices, starts the selected emulator when needed and waits for Android readiness. |
| `relay/commands.py` | Validates user-selected commands and prepares the local execution environment. |
| `relay/recovery.py` | Reviews, retests and saves post-Apply corrections and restores rejected Android installations. |
| `relay/verification.py` | Checks the baseline, reads failure details, restricts repairs and retests the final patch. |
| `relay/edits.py` | Prepares coordinated model edits or exact replacements and checks the combined proposal. |
| `relay/reviews.py` and `relay/review_checks.py` | Group selected sources, compare them across files, check references, verify citations and export review reports. |
| `relay/model.py` | Shares one local model across three role prompts, or calls an explicitly configured chat endpoint. |
| `relay/mcp_server.py` and `relay/client.py` | Expose and call `list_files`, `search_code`, `read_file`, `search_docs` and `check_python` over stdio. |
| `relay/workspace.py` | Scopes reads, indexes documents, records tasks and checks file versions before writing. |
| `relay/recipes.py` and `relay/checks.py` | Prepare the guided patches. The guided example runner accepts only digest-verified example files. |
| `relay/app.py` and `relay/static/` | Serve the loopback UI, progress, history, citations, checks and patch controls. |

**Retrieval.** The index stores overlapping passages of up to 200 words, with a 35-word overlap, within each page. SQLite FTS5 ranks matching words using BM25. Up to three passages go to the custom workflow, subject to prompt limits. This is lexical retrieval. Short queries with product-specific terms work best. Scans need OCR first. Uploads are limited to 8 MB and PDFs to 150 pages.

**Single-file AI review.** For a single-file request in New task, the reviewer compiles Python in memory without executing it. For other supported languages it checks for merge conflict markers. The model also reviews the diff. Failed reviews get one revision attempt. A remaining failure blocks Apply. The model can misinterpret requirements or omit code, and the same model fills all three roles.

**Editing scope.** The single-file workflow in **New task** accepts one existing file of up to 4,800 characters per request. Its follow-ups can carry forward uncommitted changes. **Edit files** uses the multi-file limits above. Source discovery lists up to 500 supported files of up to 80 KB each. Hidden paths, symlinks, common build directories and common secret filenames are excluded. This filter cannot identify every secret. Choose a narrow repository and inspect its contents first.

**Local data.** The service binds to loopback for one trusted user. It has no multi-user authentication. The default `.relay/` directory contains local SQLite databases with task requests, source snapshots, document text and citations. Set `RELAY_DATA` to change the storage root. Removing a document from search leaves earlier task citations in history. The original upload is not retained by Relay. Keep the data directory private.

## Run the checks

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The tests cover real MCP communication, document retrieval, graph repair and rejection, the example unit tests, patch export, coordinated AI edits, exact replacement across 20 files, cancellation, stale files, rollback after a failed write, batch undo, local request guards, real unittest subprocesses, bounded repairs, test preservation, cancellation and checks for stale test results. To include the optional live inference test after installing the model, run the following.

```sh
RELAY_GGUF="$PWD/.relay/models/qwen2.5-coder-7b-instruct-q4_k_m.gguf" python -m pytest -q
```

For an exported patch, run `git apply --check path/to/file.patch` from the original working tree before applying it.

## Contributors

- [Muhammad Firdous](https://github.com/muhammadfirdous) · [@muhammadfirdous](https://github.com/muhammadfirdous)

## Credits

The bundled interface uses [Inter](https://rsms.me/inter/), [Lucide](https://lucide.dev/) and the [Python logo](https://www.python.org/community/logos/). Font and icon licenses and logo attribution are under `relay/static/`. The sample service, tasks and policy are fictional.
